#!/usr/bin/env python3
"""Reset the real lab to its baseline (docs/PLAN.md, M1 task 2).

    uv run python scripts/tasks.py reset

1. Adds one commit to the fork's base branch whose content equals the `baseline` tag. History is
   kept: nothing is force-pushed.
2. Waits until Argo CD reports that commit Synced and Healthy.
3. Requires every Deployment in the namespace, the load generator included, to stay fully
   available for two minutes.

The repository and token come from `.env`. The token is never printed. Run through `tasks.py`,
which checks the Kubernetes context first.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
PROJECT_CONTEXT = "kind-incident-to-pr"
NAMESPACE, APPLICATION = "online-boutique", "online-boutique"


def env_file() -> dict[str, str]:
    """Settings from the process environment, then `.env`."""
    values = dict(os.environ)
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            values.setdefault(key.strip(), value.strip())
    return values


def restore_baseline(github: httpx.Client, repository: str, branch: str, tag: str) -> str:
    """Make the branch's content equal the tag's with one new commit. Returns the branch head."""
    repo = f"/repos/{repository}"
    head = github.get(f"{repo}/git/ref/heads/{branch}").raise_for_status().json()["object"]["sha"]
    wanted = github.get(f"{repo}/commits/{tag}").raise_for_status().json()["commit"]["tree"]["sha"]
    current = github.get(f"{repo}/commits/{head}").raise_for_status().json()["commit"]["tree"]["sha"]
    if current == wanted:
        return head
    commit = github.post(f"{repo}/git/commits", json={
        "message": f"Reset the lab to the {tag} tag", "tree": wanted, "parents": [head]}).raise_for_status().json()["sha"]
    github.patch(f"{repo}/git/refs/heads/{branch}", json={"sha": commit, "force": False}).raise_for_status()
    return commit


def unhealthy(deployments: list[dict]) -> list[str]:
    """Names of Deployments that want no replicas or have fewer available than wanted."""
    return [item["metadata"]["name"] for item in deployments
            if item["spec"].get("replicas", 1) == 0
            or item["status"].get("availableReplicas", 0) < item["spec"].get("replicas", 1)]


def application_ready(application: dict, revision: str) -> bool:
    """True when Argo CD reports the application Synced to the revision and Healthy."""
    status = application.get("status", {})
    sync = status.get("sync", {})
    return (sync.get("status") == "Synced" and sync.get("revision") == revision
            and status.get("health", {}).get("status") == "Healthy")


def kubectl(*arguments: str) -> str:
    """Run kubectl against the lab cluster only."""
    result = subprocess.run(["kubectl", "--context", PROJECT_CONTEXT, *arguments],
                            capture_output=True, text=True, check=False)
    if result.returncode:
        raise SystemExit(f"kubectl {' '.join(arguments)} failed: {result.stderr.strip()}")
    return result.stdout


def wait_for_argocd(revision: str, timeout: int) -> float:
    """Ask Argo CD to refresh, then wait for the revision to be Synced and Healthy. Returns seconds."""
    started = time.monotonic()
    while time.monotonic() - started < timeout:
        kubectl("-n", "argocd", "annotate", "application", APPLICATION, "argocd.argoproj.io/refresh=normal", "--overwrite")
        time.sleep(10)
        application = json.loads(kubectl("-n", "argocd", "get", "application", APPLICATION, "-o", "json"))
        if application_ready(application, revision):
            return time.monotonic() - started
    raise SystemExit(f"Argo CD did not report {revision[:7]} Synced and Healthy within {timeout} s")


def hold_healthy(seconds: int) -> None:
    """Require every Deployment to stay fully available for the whole period."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        failing = unhealthy(json.loads(kubectl("-n", NAMESPACE, "get", "deployments", "-o", "json"))["items"])
        if failing:
            raise SystemExit(f"Not healthy during the {seconds} s check: {', '.join(failing)}")
        time.sleep(10)


def main() -> int:
    parser = argparse.ArgumentParser(description="Reset the real lab to its baseline.")
    parser.add_argument("--tag", default="baseline")
    parser.add_argument("--timeout", type=int, default=600, help="seconds to wait for Argo CD")
    parser.add_argument("--hold", type=int, default=120, help="seconds every Deployment must stay available")
    options = parser.parse_args()
    settings = env_file()
    repository, branch = settings["GITHUB_GITOPS_REPOSITORY"], settings.get("GITHUB_BASE_BRANCH", "main")
    headers = {"Authorization": f"Bearer {settings['GITHUB_TOKEN']}", "Accept": "application/vnd.github+json"}
    with httpx.Client(base_url="https://api.github.com", headers=headers, timeout=30) as github:
        revision = restore_baseline(github, repository, branch, options.tag)
    print(f"{repository}@{branch} matches {options.tag} at {revision[:7]}", flush=True)
    print(f"Argo CD Synced and Healthy after {wait_for_argocd(revision, options.timeout):.0f} s", flush=True)
    hold_healthy(options.hold)
    print(f"All Deployments, the load generator included, stayed available for {options.hold} s. Reset complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
