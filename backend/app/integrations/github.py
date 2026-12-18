from __future__ import annotations

import base64
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from ..config import settings
from ..database import current_owner
from .github_app import GitHubAppError, github_app_auth, installation_id
from .github_app import is_configured as github_app_configured


class GitHubError(RuntimeError):
    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class GitHubClient:
    def __init__(self) -> None:
        self.headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}

    @staticmethod
    def connected() -> bool:
        if installation_id():
            return github_app_configured()
        return bool(settings.github_token and current_owner() is None)

    async def repositories(self) -> list[dict[str, Any]]:
        if installation_id():
            try:
                return await github_app_auth.repositories()
            except GitHubAppError as exc:
                raise GitHubError(str(exc)) from exc
        if settings.simulation and current_owner() is None:
            return [{"id": 0, "full_name": "sim-lab/online-boutique", "private": False, "default_branch": "main"}]
        response = await self._request("GET", "/user/repos", params={
            "per_page": 100, "sort": "updated", "affiliation": "owner,collaborator,organization_member"})
        return [{"id": repo.get("id"), "full_name": repo.get("full_name"), "private": bool(repo.get("private")),
                 "default_branch": repo.get("default_branch")}
                for repo in response if repo.get("full_name")]

    async def get_repository(self, repository: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GitHubError("Repository must be owner/name")
        item = await self._request("GET", f"/repos/{repository}")
        return {"full_name": item.get("full_name"), "private": bool(item.get("private")),
                "default_branch": item.get("default_branch")}

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        headers = dict(self.headers)
        if installation_id():
            try:
                repository_id = None
                repository_match = re.match(r"^/repos/([^/]+)/([^/]+)(?:/|$)", path)
                if current_owner() and repository_match:
                    repository = f"{repository_match.group(1)}/{repository_match.group(2)}"
                    repository_id = await github_app_auth.assert_user_repository_access(repository, write=True)
                access_token = await github_app_auth.installation_token(
                    write=method.upper() != "GET", repository_id=repository_id)
                headers["Authorization"] = f"Bearer {access_token}"
            except GitHubAppError as exc:
                raise GitHubError(str(exc)) from exc
        elif settings.github_token and current_owner() is None:
            headers["Authorization"] = f"Bearer {settings.github_token}"
        else:
            raise GitHubError("Connect a GitHub App or configure GITHUB_TOKEN before accessing repositories")
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                response = await http.request(method, settings.github_api_url + path, headers=headers, **kwargs)
        except httpx.HTTPError as exc:
            raise GitHubError(f"GitHub API is unreachable ({type(exc).__name__})") from exc
        if response.status_code >= 400:
            raise GitHubError(f"GitHub API returned {response.status_code}: {response.text[:300]}", response.status_code)
        try:
            return response.json() if response.content else {}
        except ValueError as exc:
            raise GitHubError("GitHub API returned a non-JSON response") from exc

    async def recent_changes(self, repository: str, branch: str, path: str, limit: int = 3) -> list[dict[str, str]]:
        """Newest commits on a branch that changed one file, each with that file's patch. Read-only."""
        commits = await self._request("GET", f"/repos/{repository}/commits",
                                      params={"sha": branch, "path": path, "per_page": limit})
        changes = []
        for item in commits[:limit]:
            detail = await self._request("GET", f"/repos/{repository}/commits/{item['sha']}")
            patch = next((f.get("patch") or "" for f in detail.get("files", []) if f.get("filename") == path), "")
            commit = detail.get("commit", {})
            changes.append({"sha": item["sha"], "date": (commit.get("committer") or {}).get("date", ""),
                            "author": (commit.get("author") or {}).get("name", ""),
                            "message": str(commit.get("message", "")).split("\n", 1)[0][:200], "patch": patch[:4000]})
        return changes

    async def file_history(self, repository: str, branch: str, path: str, limit: int = 20) -> list[str]:
        """The file's content at each of the newest commits on a branch that changed it. Read-only."""
        commits = await self._request("GET", f"/repos/{repository}/commits",
                                      params={"sha": branch, "path": path, "per_page": limit})
        contents = []
        for item in commits[:limit]:
            try:
                contents.append((await self.get_file(repository, item["sha"], path))["content"])
            except GitHubError as exc:
                if exc.status != 404:
                    raise
        return contents

    async def commit_changes(self, repository: str, sha: str) -> dict[str, Any]:
        """One commit's date, parents and changed files. Read-only."""
        detail = await self._request("GET", f"/repos/{repository}/commits/{quote(sha, safe='')}")
        committer = (detail.get("commit") or {}).get("committer") or {}
        return {"sha": str(detail.get("sha", "")), "date": str(committer.get("date", "")),
                "message": str((detail.get("commit") or {}).get("message", "")).split("\n", 1)[0][:200],
                "parents": [str(parent.get("sha", "")) for parent in detail.get("parents") or []],
                "files": [{"path": str(item.get("filename", "")), "status": str(item.get("status", ""))}
                          for item in detail.get("files") or []]}

    async def compare(self, repository: str, base: str, head: str) -> list[dict[str, str]]:
        """Files that differ between two refs, each with its status. Read-only."""
        result = await self._request("GET", f"/repos/{repository}/compare/{quote(base, safe='')}...{quote(head, safe='')}")
        return [{"path": str(item.get("filename", "")), "status": str(item.get("status", ""))} for item in result.get("files", [])]

    async def get_file(self, repository: str, branch: str, path: str) -> dict[str, str]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GitHubError("Repository must be owner/name")
        encoded_path = "/".join(quote(segment, safe="") for segment in path.strip("/").split("/"))
        item = await self._request("GET", f"/repos/{repository}/contents/{encoded_path}", params={"ref": branch})
        if not isinstance(item, dict) or item.get("type") != "file" or not item.get("content"):
            raise GitHubError(f"{path} is not a readable text file (directories and files over 1 MB are not supported)")
        try:
            content = base64.b64decode(item["content"]).decode("utf-8")
        except (ValueError, UnicodeDecodeError) as exc:
            raise GitHubError(f"{path} is not UTF-8 text") from exc
        return {"path": path, "sha": item["sha"], "content": content}

    async def _existing_pull_result(self, repository: str, base: str, branch: str,
                                    listed_pull: dict[str, Any], patches: list[dict[str, str]]) -> dict[str, Any]:
        """Only adopt a PR from a retry when its complete diff is still the approved proposal."""
        number = listed_pull.get("number")
        if not isinstance(number, int):
            raise GitHubError("GitHub returned a pull request without a valid number")
        pull = await self._request("GET", f"/repos/{repository}/pulls/{number}")
        head = pull.get("head") if isinstance(pull.get("head"), dict) else {}
        target = pull.get("base") if isinstance(pull.get("base"), dict) else {}
        head_sha = head.get("sha")
        if head.get("ref") != branch or target.get("ref") != base or not isinstance(head_sha, str):
            raise GitHubError("An existing pull request no longer matches this incident branch and target")
        commit = await self._request("GET", f"/repos/{repository}/git/commits/{quote(head_sha, safe='')}")
        parents = commit.get("parents") or []
        if len(parents) != 1 or not isinstance(parents[0], dict) or not parents[0].get("sha"):
            raise GitHubError("The existing pull request branch does not contain the expected single proposal commit")
        parent_sha = str(parents[0]["sha"])
        expected = {patch["path"] for patch in patches}
        for patch in patches:
            original = await self.get_file(repository, parent_sha, patch["path"])
            proposed = await self.get_file(repository, head_sha, patch["path"])
            if original["sha"] != patch.get("sha") or proposed["content"] != patch.get("content"):
                raise GitHubError(f"The existing pull request no longer matches the approved change to {patch['path']}")
        comparison = await self._request("GET", f"/repos/{repository}/compare/{parent_sha}...{head_sha}")
        changed_files = comparison.get("files")
        changed_paths = {item.get("filename") for item in changed_files or [] if isinstance(item, dict)}
        if (not isinstance(changed_files, list) or len(changed_files) != len(expected)
                or changed_paths != expected
                or any(item.get("status") != "modified" for item in changed_files if isinstance(item, dict))):
            raise GitHubError("The existing pull request contains changes outside the approved proposal")
        return {"number": pull["number"], "url": pull["html_url"], "state": pull["state"],
                "merged": bool(pull.get("merged_at")), "merged_at": pull.get("merged_at"),
                "head_branch": branch, "base_branch": base, "repository": repository}

    async def create_pull_request(self, repository: str, base: str, title: str, body: str,
                                  patches: list[dict[str, str]], incident_id: str,
                                  created_at: str | None = None, branch_suffix: str = "") -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GitHubError("Repository must be owner/name")
        if not patches:
            raise GitHubError("No validated patches supplied")
        # A stable incident timestamp makes the commit SHA deterministic. If GitHub accepted a
        # request but the response was lost, a retry can recognize the exact bot-created commit.
        try:
            commit_time = (datetime.fromisoformat(created_at) if created_at
                           else datetime.now(UTC)).astimezone(UTC)
        except (TypeError, ValueError) as exc:
            raise GitHubError("Incident creation time is invalid; refusing to create a repository commit") from exc
        git_date = commit_time.isoformat(timespec="seconds").replace("+00:00", "Z")
        branch = f"incident-to-pr/{incident_id[:8]}{branch_suffix}"
        existing = await self._request("GET", f"/repos/{repository}/pulls",
                                       params={"state": "all", "head": f"{repository.split('/')[0]}:{branch}", "base": base})
        if isinstance(existing, list) and existing:
            return await self._existing_pull_result(repository, base, branch, existing[0], patches)
        ref_path = "/".join(quote(segment, safe="") for segment in f"heads/{base}".split("/"))
        ref = await self._request("GET", f"/repos/{repository}/git/ref/{ref_path}")
        base_sha = ref["object"]["sha"]
        base_commit = await self._request("GET", f"/repos/{repository}/git/commits/{quote(base_sha, safe='')}")
        tree_entries = []
        for patch in sorted(patches, key=lambda item: item["path"]):
            if not patch.get("sha"):
                raise GitHubError(f"{patch['path']} has no pinned source revision; re-run the analysis")
            encoded_path = "/".join(quote(segment, safe="") for segment in patch["path"].split("/"))
            current_file = await self._request("GET", f"/repos/{repository}/contents/{encoded_path}",
                                               params={"ref": base_sha})
            if current_file.get("sha") != patch["sha"]:
                raise GitHubError(f"{patch['path']} changed on {base} after the analysis; re-run the analysis "
                                  "so the proposal is rebuilt on the current revision", 409)
            blob = await self._request("POST", f"/repos/{repository}/git/blobs", json={
                "content": patch["content"], "encoding": "utf-8"})
            tree_entries.append({"path": patch["path"], "mode": "100644", "type": "blob", "sha": blob["sha"]})
        tree = await self._request("POST", f"/repos/{repository}/git/trees", json={
            "base_tree": base_commit["tree"]["sha"], "tree": tree_entries})
        message = f"Incident {incident_id[:8]}: propose remediation"
        identity = {"name": settings.github_bot_name, "email": settings.github_bot_email, "date": git_date}
        commit = await self._request("POST", f"/repos/{repository}/git/commits", json={
            "message": message, "tree": tree["sha"], "parents": [base_sha],
            "author": identity, "committer": identity})
        branch_ref = f"refs/heads/{branch}"
        try:
            await self._request("POST", f"/repos/{repository}/git/refs", json={"ref": branch_ref, "sha": commit["sha"]})
        except GitHubError as exc:
            if exc.status != 422:
                raise
            head_path = "/".join(quote(segment, safe="") for segment in f"heads/{branch}".split("/"))
            head = await self._request("GET", f"/repos/{repository}/git/ref/{head_path}")
            current_sha = head.get("object", {}).get("sha")
            if current_sha == base_sha:
                await self._request("PATCH", f"/repos/{repository}/git/refs/heads/{quote(branch, safe='/')}",
                                    json={"sha": commit["sha"], "force": False})
            elif current_sha != commit.get("sha"):
                raise GitHubError(f"Branch {branch} already exists with a different commit; inspect or delete it before retrying") from exc
        head_path = "/".join(quote(segment, safe="") for segment in f"heads/{branch}".split("/"))
        head = await self._request("GET", f"/repos/{repository}/git/ref/{head_path}")
        if head.get("object", {}).get("sha") != commit.get("sha"):
            raise GitHubError(f"Branch {branch} changed while the proposal was being published; inspect it before retrying")
        try:
            pr = await self._request("POST", f"/repos/{repository}/pulls", json={
                "title": title[:250], "body": body[:6000], "head": branch, "base": base, "draft": False})
        except GitHubError as exc:
            if exc.status != 422:
                raise
            # Another retry may have opened the PR after the initial lookup.
            existing = await self._request("GET", f"/repos/{repository}/pulls",
                                           params={"state": "all", "head": f"{repository.split('/')[0]}:{branch}", "base": base})
            if not isinstance(existing, list) or not existing:
                raise
            return await self._existing_pull_result(repository, base, branch, existing[0], patches)
        created_head = pr.get("head") if isinstance(pr.get("head"), dict) else {}
        created_base = pr.get("base") if isinstance(pr.get("base"), dict) else {}
        if (created_head.get("ref") != branch or created_head.get("sha") != commit.get("sha")
                or created_base.get("ref") != base):
            raise GitHubError("GitHub opened a pull request whose head does not match the approved proposal")
        return {"number": pr["number"], "url": pr["html_url"], "state": pr["state"],
                "merged": bool(pr.get("merged_at")), "merged_at": pr.get("merged_at"),
                "head_branch": branch, "base_branch": base, "repository": repository}

    async def get_pull_request(self, repository: str, number: int) -> dict[str, Any]:
        pr = await self._request("GET", f"/repos/{repository}/pulls/{number}")
        return {"number": pr["number"], "url": pr["html_url"], "state": pr["state"],
                "merged": bool(pr["merged"]), "merged_at": pr.get("merged_at"),
                "head_sha": pr["head"]["sha"], "base_sha": pr["base"]["sha"]}

    async def get_check_runs(self, repository: str, commit_sha: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GitHubError("Repository must be owner/name")
        if not re.fullmatch(r"[A-Fa-f0-9]{7,64}", commit_sha):
            raise GitHubError("Pull request head revision is invalid")
        result = await self._request("GET", f"/repos/{repository}/commits/{commit_sha}/check-runs",
                                     params={"per_page": 100})
        runs = [{"id": run.get("id"), "name": run.get("name", "Check"), "status": run.get("status", "queued"),
                 "conclusion": run.get("conclusion"), "details_url": run.get("html_url") or run.get("details_url"),
                 "started_at": run.get("started_at"), "completed_at": run.get("completed_at")}
                for run in result.get("check_runs", []) if isinstance(run, dict)]
        return {"available": True, "head_sha": commit_sha, "total": result.get("total_count", len(runs)), "runs": runs}

    async def get_commit_status(self, repository: str, commit_sha: str) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
            raise GitHubError("Repository must be owner/name")
        if not re.fullmatch(r"[A-Fa-f0-9]{7,64}", commit_sha):
            raise GitHubError("Pull request head revision is invalid")
        result = await self._request("GET", f"/repos/{repository}/commits/{commit_sha}/status",
                                     params={"per_page": 100})
        statuses = [{"context": item.get("context", "External status"), "state": item.get("state", "pending"),
                     "description": item.get("description"), "target_url": item.get("target_url"),
                     "updated_at": item.get("updated_at")}
                    for item in result.get("statuses", []) if isinstance(item, dict)]
        return {"available": True, "head_sha": commit_sha, "state": result.get("state", "pending"),
                "total": result.get("total_count", len(statuses)), "statuses": statuses}
