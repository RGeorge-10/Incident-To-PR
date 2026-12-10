from __future__ import annotations

import base64
import json
import time
from datetime import datetime
from functools import lru_cache
from typing import Any
from urllib.parse import quote

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from ..config import settings
from ..connection_settings import connection_value
from ..database import current_owner, get_app_setting
from ..dashboard_auth import user_access_token


class GitHubAppError(RuntimeError):
    pass


def is_configured() -> bool:
    app_id = connection_value("github_app_id", settings.github_app_id, instance=True)
    slug = connection_value("github_app_slug", settings.github_app_slug, instance=True)
    pem = connection_value("github_app_private_key", "", instance=True)
    return bool(app_id and slug and (pem or settings.github_app_private_key_path.is_file()))


def installation_id() -> str:
    return get_app_setting("github_installation_id", "")


@lru_cache(maxsize=1)
def _private_key() -> Any:
    if not is_configured():
        raise GitHubAppError("GitHub App is not configured. Complete first-run dashboard setup.")
    try:
        pem = connection_value("github_app_private_key", "", instance=True)
        raw = pem.encode("utf-8") if pem else settings.github_app_private_key_path.read_bytes()
        return serialization.load_pem_private_key(raw, password=None)
    except (OSError, ValueError) as exc:
        raise GitHubAppError("Could not load the GitHub App private key file") from exc


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _app_jwt() -> str:
    issued = int(time.time()) - 30
    header = _b64url(json.dumps({"alg": "RS256", "typ": "JWT"}, separators=(",", ":")).encode())
    app_id = connection_value("github_app_id", settings.github_app_id, instance=True)
    payload = _b64url(json.dumps({"iat": issued, "exp": issued + 540, "iss": app_id},
                                 separators=(",", ":")).encode())
    message = f"{header}.{payload}".encode("ascii")
    signature = _private_key().sign(message, padding.PKCS1v15(), hashes.SHA256())
    return f"{header}.{payload}.{_b64url(signature)}"


class GitHubAppAuth:
    """Create short-lived installation tokens scoped to one user's installation."""

    def __init__(self) -> None:
        self._tokens: dict[tuple[str, bool, int | None], tuple[str, float]] = {}

    async def _request(self, method: str, path: str, *, jwt: bool = False,
                       json_body: dict[str, Any] | None = None) -> Any:
        token = _app_jwt() if jwt else await self.installation_token(write=False)
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": f"Bearer {token}"}
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                response = await http.request(method, f"{settings.github_api_url}{path}", headers=headers, json=json_body)
        except httpx.HTTPError as exc:
            raise GitHubAppError(f"GitHub API is unreachable ({type(exc).__name__})") from exc
        if response.status_code >= 400:
            raise GitHubAppError(f"GitHub App request failed ({response.status_code}): {response.text[:300]}")
        return response.json() if response.content else {}

    async def verify_installation(self, install_id: str) -> dict[str, Any]:
        item = await self._request("GET", f"/app/installations/{quote(install_id, safe='')}", jwt=True)
        return {"id": str(item.get("id", "")), "account": (item.get("account") or {}).get("login", ""),
                "target_type": (item.get("account") or {}).get("type", "")}

    async def app_installations(self) -> list[dict[str, Any]]:
        """List installations of this App using its signed app JWT."""
        result = await self._request("GET", "/app/installations?per_page=100", jwt=True)
        return [item for item in result.get("installations", []) if isinstance(item, dict)]

    async def user_installations(self, user_token: str) -> list[dict[str, Any]]:
        """List GitHub App installations visible to this signed-in user."""
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": f"Bearer {user_token}"}
        url = f"{settings.github_api_url}/user/installations?per_page=100"
        installations: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                while url:
                    response = await http.get(url, headers=headers)
                    if response.status_code in {401, 403}:
                        try:
                            detail = str(response.json().get("message", ""))
                        except ValueError:
                            detail = ""
                        suffix = f": {detail[:180]}" if detail else ""
                        raise GitHubAppError(f"GitHub rejected the signed-in user's installation access ({response.status_code}){suffix}")
                    if response.status_code >= 400:
                        raise GitHubAppError(f"GitHub user installation access check failed ({response.status_code})")
                    items = response.json().get("installations", [])
                    installations.extend(item for item in items if isinstance(item, dict))
                    url = response.links.get("next", {}).get("url", "")
        except GitHubAppError:
            raise
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise GitHubAppError(f"Could not list the signed-in user's GitHub installations ({type(exc).__name__})") from exc
        return installations

    async def user_can_access_installation(self, install_id: str, user_token: str) -> bool:
        """Confirm this signed-in user can access the App installation, including org installs."""
        return any(str(item.get("id", "")) == install_id
                   for item in await self.user_installations(user_token))

    async def user_repositories(self, install_id: str, user_token: str) -> dict[str, dict[str, Any]]:
        """Return only repositories the signed-in user may access in this installation."""
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": f"Bearer {user_token}"}
        url = f"{settings.github_api_url}/user/installations/{quote(install_id, safe='')}/repositories?per_page=100"
        result: dict[str, dict[str, Any]] = {}
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                while url:
                    response = await http.get(url, headers=headers)
                    if response.status_code in {401, 403}:
                        raise GitHubAppError("GitHub user authorization expired or cannot access this installation; sign in again")
                    if response.status_code >= 400:
                        raise GitHubAppError(f"GitHub user repository access check failed ({response.status_code})")
                    for repo in response.json().get("repositories", []):
                        name = str(repo.get("full_name") or "").lower()
                        if name:
                            result[name] = {"id": repo.get("id"), "full_name": repo.get("full_name"),
                                            "private": bool(repo.get("private")),
                                            "default_branch": repo.get("default_branch"),
                                            "permissions": repo.get("permissions") or {}}
                    url = response.links.get("next", {}).get("url", "")
        except GitHubAppError:
            raise
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise GitHubAppError(f"Could not verify user repository access ({type(exc).__name__})") from exc
        return result

    async def assert_user_repository_access(self, repository: str, *, write: bool = True) -> int | None:
        owner = current_owner()
        if not owner:
            return None
        install_id = installation_id()
        if not install_id:
            raise GitHubAppError("Connect your GitHub App before accessing repositories")
        token = user_access_token(owner)
        repositories = await self.user_repositories(install_id, token)
        user_repository = repositories.get(repository.lower())
        if not user_repository:
            raise GitHubAppError(f"Your signed-in GitHub account cannot access {repository}")
        repository_id = user_repository.get("id")
        if not isinstance(repository_id, int) or repository_id < 1:
            raise GitHubAppError(f"GitHub did not return a valid repository id for {repository}")
        permission = user_repository.get("permissions", {})
        allowed = bool(permission.get("push")) if write else bool(permission.get("pull") or permission.get("push"))
        if not allowed:
            required = "write" if write else "read"
            raise GitHubAppError(f"Your signed-in GitHub account does not have {required} access to {repository}")
        return repository_id

    async def installation_token(self, write: bool = False, repository_id: int | None = None) -> str:
        install_id = installation_id()
        if not install_id:
            raise GitHubAppError("Install the GitHub App from Connections & policy before accessing repositories")
        cache_key = (install_id, write, repository_id)
        cached = self._tokens.get(cache_key)
        if cached and cached[1] > time.time() + 120:
            return cached[0]
        permissions = {"metadata": "read", "contents": "write" if write else "read",
                       "pull_requests": "write" if write else "read", "checks": "read", "statuses": "read"}
        token_request: dict[str, Any] = {"permissions": permissions}
        if repository_id is not None:
            token_request["repository_ids"] = [repository_id]
        item = await self._request("POST", f"/app/installations/{quote(install_id, safe='')}/access_tokens",
                                   jwt=True, json_body=token_request)
        token = item.get("token")
        expires = item.get("expires_at")
        if not token or not expires:
            raise GitHubAppError("GitHub did not return an installation token")
        expiry = datetime.fromisoformat(expires.replace("Z", "+00:00")).timestamp()
        self._tokens[cache_key] = (token, expiry)
        return token

    async def repositories(self) -> list[dict[str, Any]]:
        owner = current_owner()
        if owner:
            user_repositories = await self.user_repositories(installation_id(), user_access_token(owner))
            return [{key: repo[key] for key in ("id", "full_name", "private", "default_branch")}
                    for repo in user_repositories.values()
                    if bool(repo.get("permissions", {}).get("push")) and isinstance(repo.get("id"), int)]

        token = await self.installation_token(write=False)
        headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
                   "Authorization": f"Bearer {token}"}
        url = f"{settings.github_api_url}/installation/repositories?per_page=100"
        result: list[dict[str, Any]] = []
        try:
            async with httpx.AsyncClient(timeout=20) as http:
                while url:
                    response = await http.get(url, headers=headers)
                    if response.status_code >= 400:
                        raise GitHubAppError(f"GitHub repository list failed ({response.status_code}): {response.text[:300]}")
                    result.extend({"id": repo.get("id"), "full_name": repo.get("full_name"), "private": bool(repo.get("private")),
                                   "default_branch": repo.get("default_branch")}
                                  for repo in response.json().get("repositories", []) if repo.get("full_name"))
                    url = response.links.get("next", {}).get("url", "")
        except httpx.HTTPError as exc:
            raise GitHubAppError(f"GitHub repository list is unavailable ({type(exc).__name__})") from exc
        return result


github_app_auth = GitHubAppAuth()


def clear_private_key_cache() -> None:
    _private_key.cache_clear()
