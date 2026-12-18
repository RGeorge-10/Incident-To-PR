"""Contract for the read-only Git history methods: the same checks on the simulator and on GitHub.

The GitHub run is opt-in because it needs the network and the owner's token:

    CONTRACT_GITHUB_REPOSITORY=owner/fork uv run python scripts/tasks.py test -- tests/test_github_contract.py
"""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

import pytest
from app.integrations.github import GitHubClient

from .conftest import sim_post

PATH = "deploy/online-boutique/frontend.yaml"
REAL = os.environ.get("CONTRACT_GITHUB_REPOSITORY", "")


def run(coroutine):
    return asyncio.run(coroutine)


def contract(repository: str, branch: str, path: str, older_ref: str) -> None:
    """What the policy gate relies on, whichever GitHub answers."""
    github = GitHubClient()
    current = run(github.get_file(repository, branch, path))["content"]
    history = run(github.file_history(repository, branch, path, 20))
    assert history and all(isinstance(content, str) and content for content in history)
    assert history[0] == current, "the newest revision is the file on the branch"
    assert len(history) <= 20 and len(run(github.file_history(repository, branch, path, 1))) == 1
    changes = run(github.recent_changes(repository, branch, path, 2))
    assert changes and {"sha", "date", "author", "message", "patch"} <= set(changes[0])
    assert run(github.get_file(repository, changes[0]["sha"], path))["content"] == current
    differences = run(github.compare(repository, older_ref, branch))
    assert all(set(item) == {"path", "status"} for item in differences)
    assert run(github.compare(repository, branch, branch)) == []
    assert run(github.file_history(repository, branch, "no/such/file.yaml", 20)) == []


def test_contract_on_the_simulator(api, simulator):
    repository = "sim-lab/online-boutique"
    baseline = simulator.branches["main"]["sha"]
    file = run(GitHubClient().get_file(repository, "main", PATH))
    patches = [{"path": PATH, "content": file["content"].replace("replicas: 1", "replicas: 2"), "sha": file["sha"]}]
    pull = run(GitHubClient().create_pull_request(repository, "main", "Scale frontend", "body", patches, "contract01"))
    sim_post(f"/sim/pulls/{pull['number']}/merge")
    contract(repository, simulator.branches["main"]["sha"], PATH, baseline)
    assert {"path": PATH, "status": "modified"} in run(GitHubClient().compare(repository, baseline, simulator.branches["main"]["sha"]))


@pytest.mark.skipif(not REAL, reason="set CONTRACT_GITHUB_REPOSITORY to run against GitHub")
def test_contract_on_github(override):
    env = (Path(__file__).resolve().parents[2] / ".env").read_text(encoding="utf-8")
    token = next(line.split("=", 1)[1].strip() for line in env.splitlines() if line.startswith("GITHUB_TOKEN="))
    override(github_api_url="https://api.github.com", github_token=token)
    contract(REAL, "main", "deploy/online-boutique/currencyservice.yaml", "baseline")
