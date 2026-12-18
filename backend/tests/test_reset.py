"""The lab reset: restore the fork to its baseline by a new commit, then judge workload health."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import httpx

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "reset.py"
spec = importlib.util.spec_from_file_location("lab_reset", SCRIPT)
assert spec and spec.loader
lab_reset = importlib.util.module_from_spec(spec)
spec.loader.exec_module(lab_reset)

REPO = "owner/fork"


def fork(head_tree: str, sent: list[httpx.Request]) -> httpx.Client:
    """A stand-in GitHub whose `main` is at commit `head` and whose `baseline` tree is `tree-base`."""

    def handle(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        path = request.url.path
        if path.endswith("/git/ref/heads/main"):
            return httpx.Response(200, json={"object": {"sha": "head"}})
        if path.endswith("/commits/baseline"):
            return httpx.Response(200, json={"sha": "base", "commit": {"tree": {"sha": "tree-base"}}})
        if path.endswith("/commits/head"):
            return httpx.Response(200, json={"sha": "head", "commit": {"tree": {"sha": head_tree}}})
        if path.endswith("/git/commits"):
            return httpx.Response(201, json={"sha": "restored"})
        return httpx.Response(200, json={})

    return httpx.Client(transport=httpx.MockTransport(handle), base_url="https://api.github.test")


def test_restore_adds_one_commit_with_the_baseline_tree_and_never_forces() -> None:
    sent: list[httpx.Request] = []
    revision = lab_reset.restore_baseline(fork("tree-faulty", sent), REPO, "main", "baseline")
    assert revision == "restored"
    commit, update = (json.loads(request.content) for request in sent[-2:])
    assert commit["tree"] == "tree-base" and commit["parents"] == ["head"]
    assert sent[-1].method == "PATCH" and update == {"sha": "restored", "force": False}


def test_restore_changes_nothing_when_the_branch_already_matches_the_baseline() -> None:
    sent: list[httpx.Request] = []
    revision = lab_reset.restore_baseline(fork("tree-base", sent), REPO, "main", "baseline")
    assert revision == "head"
    assert all(request.method == "GET" for request in sent)


def deployment(name: str, desired: int, available: int) -> dict:
    return {"metadata": {"name": name}, "spec": {"replicas": desired}, "status": {"availableReplicas": available}}


def test_unhealthy_lists_short_and_scaled_to_zero_deployments() -> None:
    items = [deployment("frontend", 1, 1), deployment("currencyservice", 0, 0), deployment("loadgenerator", 1, 0)]
    assert lab_reset.unhealthy(items) == ["currencyservice", "loadgenerator"]


def test_application_is_ready_only_when_synced_to_the_revision_and_healthy() -> None:
    status = {"sync": {"status": "Synced", "revision": "restored"}, "health": {"status": "Healthy"}}
    assert lab_reset.application_ready({"status": status}, "restored")
    assert not lab_reset.application_ready({"status": status}, "other")
    status["health"]["status"] = "Degraded"
    assert not lab_reset.application_ready({"status": status}, "restored")
