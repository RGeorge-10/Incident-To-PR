"""Rollback proposals, the escalation briefing, and the single revert after a failed fix (M7)."""
from __future__ import annotations

import asyncio
import copy
import json
from datetime import UTC, datetime, timedelta

import pytest
from app.integrations.github import GitHubClient
from app.services import policy, workflow
from app.services.policy import validate_revert
from simulator.main import world

from .conftest import age_world, analyze, backdate_merge, inject_fault, sim_post

REPO, PATH = "sim-lab/online-boutique", "deploy/online-boutique/frontend.yaml"
REVIEW = {"decision": "approve_pr", "reviewer": "tester"}
ALLOWED = ("deploy/online-boutique/", "src/frontend/")


def run(coroutine):
    return asyncio.run(coroutine)


def ship_a_change(api) -> tuple[str, str]:
    """Merge a change to the frontend manifest, as an engineer would. Returns (commit, original text)."""
    source = run(GitHubClient().get_file(REPO, "main", PATH))
    patches = [{"path": PATH, "content": source["content"].replace("replicas: 1", "replicas: 2"), "sha": source["sha"]}]
    pull = run(GitHubClient().create_pull_request(REPO, "main", "Scale frontend", "body", patches, "shipped00"))
    sim_post(f"/sim/pulls/{pull['number']}/merge")
    return world.branches["main"]["sha"], source["content"]


def stub(monkeypatch, decision: dict) -> None:
    async def fake(system, user, incident_id, stage):
        payload = json.loads(user)
        if stage == "diagnoser":
            return {"root_cause": "a recent commit broke it", "fault_class": "INFRA", "confidence": 0.9,
                    "evidence_ids": [item["id"] for item in payload["evidence"]],
                    "contradictions": ["Logs show no crash"], "missing_evidence": ["the deploy record"]}
        return {"confidence": 0.9, "evidence_ids": payload["diagnosis"]["evidence_ids"], "rationale": "revert it", **decision}
    monkeypatch.setattr(workflow, "_model_json", fake)


def test_rollback_becomes_a_reviewed_pull_request_that_restores_the_file(api, monkeypatch):
    commit, original = ship_a_change(api)
    stub(monkeypatch, {"action": "ROLLBACK", "revert_commit": commit})
    incident = analyze(api, "frontend")
    assert incident["status"] == "awaiting_review", incident["policy"]
    assert incident["policy"]["reverted_commit"] == commit and incident["policy"]["rule_version"] == "v3"
    assert incident["proposal"]["actions"] == [{"type": "revert_commit", "sha": commit}]
    assert [patch["content"] for patch in incident["proposal"]["patches"]] == [original]
    assert api.post(f"/api/v1/incidents/{incident['id']}/review", json=REVIEW).status_code == 200
    opened = api.post(f"/api/v1/incidents/{incident['id']}/open-pr").json()
    assert opened["status"] == "pr_open"
    sim_post(f"/sim/pulls/{opened['pull_request']['number']}/merge")
    assert world.branches["main"]["files"][PATH] == original


@pytest.mark.parametrize("named", ["0" * 40, None, "main"])
def test_rollback_of_a_commit_the_evidence_never_showed_is_escalated_with_a_briefing(api, monkeypatch, named):
    ship_a_change(api)
    stub(monkeypatch, {"action": "ROLLBACK", "revert_commit": named})
    incident = analyze(api, "frontend", "Storefront is down")
    assert incident["status"] == "escalated" and incident["proposal"] is None
    brief = incident["briefing"]
    assert brief["symptoms"] == "Storefront is down" and brief["likely_cause"] == "a recent commit broke it"
    assert brief["ruled_out"] == ["Logs show no crash"] and brief["next_checks"] == ["Obtain: the deploy record"]
    assert any("did not name a commit" in reason for reason in brief["why_escalated"])


def test_every_escalation_carries_a_briefing(api):
    inject_fault("paymentservice", "ambiguous")
    incident = analyze(api, "paymentservice", "Payments intermittently fail")
    assert incident["status"] == "escalated"
    assert {"symptoms", "likely_cause", "evidence_ids", "ruled_out", "why_escalated", "next_checks"} <= set(incident["briefing"])
    assert incident["briefing"]["next_checks"]


def revert(**changes) -> dict:
    base = {"sha": "c" * 40, "date": datetime.now(UTC).isoformat(), "parents": ["p" * 40],
            "files": [{"path": PATH, "status": "modified", "before": "replicas: 1\n", "after": "replicas: 0\n"}]}
    return {**base, **changes}


def patches(**changes) -> list[dict]:
    return [{"path": PATH, "content": "replicas: 1\n", "base_content": "replicas: 0\n", "sha": "abc", **changes}]


def test_a_clean_revert_is_allowed_and_still_needs_approval():
    result = validate_revert(patches(), revert(), ALLOWED)
    assert result["allowed"] is True and result["requires_approval"] is True and result["patch_files"] == [PATH]


@pytest.mark.parametrize("name,patch_list,commit", [
    ("older than 24 hours", patches(), revert(date=(datetime.now(UTC) - timedelta(hours=25)).isoformat())),
    ("dated in the future", patches(), revert(date=(datetime.now(UTC) + timedelta(hours=1)).isoformat())),
    ("no readable date", patches(), revert(date="yesterday")),
    ("a merge commit", patches(), revert(parents=["a" * 40, "b" * 40])),
    ("a root commit", patches(), revert(parents=[])),
    ("a file the commit added", patches(), revert(files=[{"path": PATH, "status": "added", "after": "replicas: 0\n"}])),
    ("a file the commit removed", patches(), revert(files=[{"path": PATH, "status": "removed", "before": "replicas: 1\n"}])),
    ("the file changed after the commit", patches(base_content="replicas: 5\n"), revert()),
    ("the patch restores something else", patches(content="replicas: 9\n"), revert()),
    ("the patch has no pinned revision", patches(sha=""), revert()),
    ("the patch misses a file", patches(), revert(files=[*revert()["files"], {"path": "deploy/online-boutique/b.yaml", "status": "modified", "before": "a", "after": "b"}])),
    ("the patch adds a file", [*patches(), {"path": "deploy/online-boutique/b.yaml", "content": "x", "base_content": "y", "sha": "s"}], revert()),
    ("no patch", [], revert()), ("patches that are not objects", ["x"], revert()), ("no commit", patches(), None),
    ("a commit with no files", patches(), revert(files=[])),
    ("too many files", patches(), revert(files=[{"path": f"deploy/online-boutique/{i}.yaml", "status": "modified", "before": "a", "after": "b"} for i in range(9)])),
    ("a path outside the allowlist", patches(path="README.md"), revert(files=[{"path": "README.md", "status": "modified", "before": "replicas: 1\n", "after": "replicas: 0\n"}])),
    ("a workflow file", patches(path=".github/workflows/ci.yaml"), revert(files=[{"path": ".github/workflows/ci.yaml", "status": "modified", "before": "replicas: 1\n", "after": "replicas: 0\n"}])),
    ("a traversal path", patches(path="deploy/online-boutique/../../x"), revert(files=[{"path": "deploy/online-boutique/../../x", "status": "modified", "before": "replicas: 1\n", "after": "replicas: 0\n"}])),
    ("a file entry that is not an object", patches(), revert(files=["x"])),
    ("a restored credential", patches(content="token: ghp_" + "a" * 36 + "\n"), revert(files=[{"path": PATH, "status": "modified", "before": "token: ghp_" + "a" * 36 + "\n", "after": "replicas: 0\n"}])),
])
def test_reverts_the_gate_refuses(name, patch_list, commit):
    result = validate_revert(patch_list, commit, ALLOWED)
    assert result["allowed"] is False and result["reasons"], name


def test_a_disabled_revert_rule_refuses_everything(monkeypatch):
    rules = copy.deepcopy(policy.RULES)
    rules["actions"]["revert_commit"]["enabled"] = False
    monkeypatch.setattr(policy, "RULES", rules)
    assert validate_revert(patches(), revert(), ALLOWED)["allowed"] is False


def test_a_fix_that_fails_verification_gets_exactly_one_revert_then_escalation(api):
    inject_fault("shippingservice", "capacity")
    iid = analyze(api, "shippingservice")["id"]
    with world.lock:
        world.faults["shippingservice"]["kind"] = "code_bug"  # the merged fix will not cure this
    api.post(f"/api/v1/incidents/{iid}/review", json=REVIEW)
    fix = api.post(f"/api/v1/incidents/{iid}/open-pr").json()["pull_request"]
    sim_post(f"/sim/pulls/{fix['number']}/merge")
    api.post(f"/api/v1/incidents/{iid}/refresh")
    age_world(600)
    backdate_merge(iid, 120)
    assert api.post(f"/api/v1/incidents/{iid}/verify").json()["status"] == "merged_waiting_verification"
    backdate_merge(iid, 250)  # past twice the 2-minute window used in tests
    incident = api.post(f"/api/v1/incidents/{iid}/verify").json()
    assert incident["status"] == "awaiting_review" and incident["decision"]["revert_of_failed_fix"] is True, incident["policy"]["reasons"]
    assert incident["failed_fix"]["pull_request"]["number"] == fix["number"]
    original = incident["failed_fix"]["proposal"]["patches"][0]["base_content"]
    assert [patch["content"] for patch in incident["proposal"]["patches"]] == [original]
    assert api.post(f"/api/v1/incidents/{iid}/review", json=REVIEW).status_code == 200
    undo = api.post(f"/api/v1/incidents/{iid}/open-pr").json()["pull_request"]
    assert undo["number"] != fix["number"] and undo["head_branch"].endswith("-revert")
    sim_post(f"/sim/pulls/{undo['number']}/merge")
    final = api.post(f"/api/v1/incidents/{iid}/refresh").json()
    assert final["status"] == "escalated" and final["briefing"]["why_escalated"]
    assert api.post(f"/api/v1/incidents/{iid}/verify").status_code == 409
    events = [event["event_type"] for event in api.get(f"/api/v1/incidents/{iid}").json()["events"]]
    assert events.count("proposal.revert_of_failed_fix") == 1 and "incident.escalated_after_revert" in events
    assert api.post(f"/api/v1/incidents/{iid}/analyze").status_code == 409, "automation has stopped for this incident"
