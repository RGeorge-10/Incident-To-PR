from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

import httpx
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .config import settings
from .connection_settings import connection_value, encryption_key
from .database import (
    get_app_setting,
    reset_current_owner,
    set_app_settings,
    set_current_owner,
)

SESSION_SECONDS = 8 * 60 * 60


class DashboardAuthError(RuntimeError):
    pass


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _oauth_token_key() -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32,
                salt=b"incident-to-pr/oauth-token-storage/v2",
                info=b"github-user-access-token").derive(encryption_key())


def _legacy_oauth_token_key() -> bytes:
    secret = connection_value("github_app_client_secret", settings.github_app_client_secret,
                              instance=True).encode("utf-8")
    return HKDF(algorithm=hashes.SHA256(), length=32,
                salt=b"incident-to-pr/oauth-token-storage/v1",
                info=b"github-user-access-token").derive(secret)


def _encrypt_user_token(login: str, token: str) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(_oauth_token_key()).encrypt(nonce, token.encode("utf-8"), login.encode("utf-8"))
    return _b64url(nonce + ciphertext)


def _decrypt_user_token(login: str, encrypted: str) -> str:
    payload = base64.urlsafe_b64decode(encrypted + "=" * (-len(encrypted) % 4))
    if len(payload) < 29:
        raise ValueError("encrypted token is truncated")
    try:
        plaintext = AESGCM(_oauth_token_key()).decrypt(payload[:12], payload[12:], login.encode("utf-8"))
    except InvalidTag:
        plaintext = AESGCM(_legacy_oauth_token_key()).decrypt(payload[:12], payload[12:], login.encode("utf-8"))
    return plaintext.decode("utf-8")


def oauth_redirect_uri() -> str:
    public_url = connection_value("app_public_url", settings.app_public_url, instance=True).rstrip("/")
    return f"{public_url}/api/v1/auth/github/callback"


def new_oauth_state() -> tuple[str, str, str]:
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(64)
    challenge = _b64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return state, verifier, challenge


def oauth_authorize_url(state: str, challenge: str) -> str:
    client_id = connection_value("github_app_client_id", settings.github_app_client_id, instance=True)
    query = urlencode({"client_id": client_id, "redirect_uri": oauth_redirect_uri(),
                       "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
                       "allow_signup": "false"})
    return f"https://github.com/login/oauth/authorize?{query}"


async def exchange_code_for_login(code: str, verifier: str) -> str:
    client_id = connection_value("github_app_client_id", settings.github_app_client_id, instance=True)
    client_secret = connection_value("github_app_client_secret", settings.github_app_client_secret, instance=True)
    if not client_id or not client_secret:
        raise DashboardAuthError("GitHub App OAuth client credentials are not configured")
    try:
        async with httpx.AsyncClient(timeout=15) as http:
            response = await http.post("https://github.com/login/oauth/access_token", json={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "redirect_uri": oauth_redirect_uri(),
                "code_verifier": verifier,
            }, headers={"Accept": "application/json"})
            response.raise_for_status()
            oauth_result = response.json()
            token = oauth_result.get("access_token")
            if not token:
                raise DashboardAuthError("GitHub did not return an authorization token")
            identity = await http.get(f"{settings.github_api_url}/user", headers={
                "Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}",
                "X-GitHub-Api-Version": "2022-11-28"})
            identity.raise_for_status()
            login = str(identity.json().get("login") or "").strip().lower()
    except DashboardAuthError:
        raise
    except (httpx.HTTPError, ValueError, TypeError) as exc:
        raise DashboardAuthError("GitHub sign-in could not be completed") from exc
    if not login:
        raise DashboardAuthError("GitHub did not return a valid account name")
    allowed_raw = connection_value("dashboard_allowed_github_users",
                                   ",".join(settings.dashboard_allowed_github_users), instance=True)
    allowed_users = tuple(user.strip().lower() for user in allowed_raw.split(",") if user.strip())
    if allowed_users and login not in allowed_users:
        raise DashboardAuthError("This GitHub account is not allowed to use this dashboard")
    try:
        lifetime = max(60, min(int(oauth_result.get("expires_in") or SESSION_SECONDS), SESSION_SECONDS))
    except (TypeError, ValueError):
        lifetime = SESSION_SECONDS
    owner_token = set_current_owner(login)
    try:
        set_app_settings({"github_user_access_token": _encrypt_user_token(login, token),
                          "github_user_access_token_expires_at": str(int(time.time() + lifetime))})
    finally:
        reset_current_owner(owner_token)
    return login


def user_access_token(login: str) -> str:
    login = login.lower()
    owner_token = set_current_owner(login)
    try:
        encrypted = get_app_setting("github_user_access_token", "")
        expires_at = get_app_setting("github_user_access_token_expires_at", "0")
        try:
            valid = int(expires_at) > int(time.time())
        except (TypeError, ValueError):
            valid = False
        if not encrypted or not valid:
            raise DashboardAuthError("GitHub authorization expired; sign out and sign in again to refresh repository access")
        try:
            return _decrypt_user_token(login, encrypted)
        except (ValueError, InvalidTag, UnicodeDecodeError) as exc:
            raise DashboardAuthError("GitHub authorization could not be decrypted; sign in again to refresh repository access") from exc
    finally:
        reset_current_owner(owner_token)


def discard_user_access_token(login: str) -> None:
    owner_token = set_current_owner(login.lower())
    try:
        set_app_settings({"github_user_access_token": "", "github_user_access_token_expires_at": "0"})
    finally:
        reset_current_owner(owner_token)


def issue_session(login: str) -> str:
    payload = _b64url(json.dumps({"login": login, "expires": int(time.time()) + SESSION_SECONDS},
                                 separators=(",", ":")).encode("utf-8"))
    signature = hmac.new(encryption_key(), payload.encode("ascii"), hashlib.sha256).digest()
    return f"{payload}.{_b64url(signature)}"


def session_login(cookie: str | None) -> str | None:
    if not cookie:
        return None
    try:
        payload, signature = cookie.split(".", 1)
        expected = _b64url(hmac.new(encryption_key(), payload.encode("ascii"),
                                    hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
        login = str(claims.get("login") or "").lower()
        allowed_raw = connection_value("dashboard_allowed_github_users",
                                       ",".join(settings.dashboard_allowed_github_users), instance=True)
        allowed_users = tuple(user.strip().lower() for user in allowed_raw.split(",") if user.strip())
        if (int(claims.get("expires", 0)) <= int(time.time())
                or (allowed_users and login not in allowed_users)):
            return None
        return login
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
