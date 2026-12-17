"""Encrypted, persistent connection settings for dashboard-configured integrations.

The encryption key is generated once beside the SQLite database and must be kept with the
database backup. Deployments with a secret manager may replace this with an externally managed
key in a later phase. Connection values remain account-scoped unless ``instance=True``.
"""
from __future__ import annotations

import base64
import os
import secrets
from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .config import settings
from .database import (
    current_owner,
    get_app_setting,
    reset_current_owner,
    set_app_settings,
    set_current_owner,
)

SECRET_FIELDS = {
    "github_app_client_secret", "github_app_private_key", "llm_api_key",
    "llm_fallback_api_key", "argocd_token", "alertmanager_webhook_token",
}
MISSING = "\u0000connection-setting-missing\u0000"


@lru_cache(maxsize=1)
def encryption_key() -> bytes:
    """Load or atomically create a stable 256-bit key in the persistent data directory."""
    directory = settings.database_path.parent
    directory.mkdir(parents=True, exist_ok=True)
    key_path = directory / ".connection-settings.key"
    try:
        descriptor = os.open(str(key_path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = key_path.read_bytes()
    else:
        key = secrets.token_bytes(32)
        try:
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:  # noqa: BLE001 - remove the partial key file whatever failed, then re-raise
            try:
                key_path.unlink(missing_ok=True)
            finally:
                raise
    if len(key) != 32:
        raise RuntimeError("Connection settings key is invalid; restore the key file from the same database backup")
    return key


def _scope(instance: bool) -> str:
    return "instance" if instance else (current_owner() or "local")


def _with_scope(instance: bool):
    return set_current_owner(None if instance else current_owner())


def _encode_secret(name: str, value: str, scope: str) -> str:
    nonce = secrets.token_bytes(12)
    ciphertext = AESGCM(encryption_key()).encrypt(nonce, value.encode("utf-8"), f"{scope}:{name}".encode())
    return "enc:v1:" + base64.urlsafe_b64encode(nonce + ciphertext).decode("ascii")


def _decode_secret(name: str, value: str, scope: str) -> str:
    payload = base64.urlsafe_b64decode(value.removeprefix("enc:v1:").encode("ascii"))
    if len(payload) < 29:
        raise ValueError("encrypted connection value is truncated")
    plaintext = AESGCM(encryption_key()).decrypt(payload[:12], payload[12:], f"{scope}:{name}".encode())
    return plaintext.decode("utf-8")


def connection_value(name: str, fallback: str = "", *, instance: bool = False,
                     secret: bool | None = None) -> str:
    """Read a saved setting, falling back to the legacy environment value if unset."""
    token = _with_scope(instance)
    try:
        saved = get_app_setting(f"connection:{name}", MISSING)
    finally:
        reset_current_owner(token)
    if saved == MISSING:
        return fallback
    if saved.startswith("enc:v1:"):
        return _decode_secret(name, saved, _scope(instance))
    # Older plaintext connection values are accepted for a one-time migration, then rewritten
    # encrypted by the next dashboard save.
    return saved


def connection_is_set(name: str, fallback: str = "", *, instance: bool = False) -> bool:
    return bool(connection_value(name, fallback, instance=instance))


def save_connections(values: Mapping[str, str | None], *, instance: bool = False) -> None:
    """Persist only supplied values; encrypt recognized secrets before writing SQLite."""
    scope = "instance" if instance else (current_owner() or "local")
    stored: dict[str, str] = {}
    for name, value in values.items():
        if value is None:
            continue
        rendered = str(value).strip()
        stored[f"connection:{name}"] = (_encode_secret(name, rendered, scope)
                                         if name in SECRET_FIELDS and rendered else rendered)
    if not stored:
        return
    token = _with_scope(instance)
    try:
        set_app_settings(stored)
    finally:
        reset_current_owner(token)


def connection_is_configured(name: str, fallback: str = "", *, instance: bool = False) -> bool:
    return connection_is_set(name, fallback, instance=instance)


def connection_key_path() -> Path:
    return settings.database_path.parent / ".connection-settings.key"


def connection_settings_snapshot(*, instance: bool = False) -> dict[str, str | bool]:
    """Return safe-to-display values; secret contents are never included."""
    names = ("llm_model", "llm_api_base", "prometheus_url", "loki_url", "argocd_url",
             "argocd_application", "app_public_url")
    fallbacks = {"llm_model": settings.llm_model, "llm_api_base": settings.llm_api_base,
                 "prometheus_url": settings.prometheus_url, "loki_url": settings.loki_url,
                 "argocd_url": settings.argocd_url, "argocd_application": settings.argocd_application,
                 "app_public_url": settings.app_public_url}
    result: dict[str, str | bool] = {name: connection_value(name, fallbacks[name], instance=instance)
                                     for name in names}
    secret_fallbacks = {"llm_api_key": settings.llm_api_key,
                        "llm_fallback_api_key": settings.llm_fallback_api_key,
                        "argocd_token": settings.argocd_token,
                        "alertmanager_webhook_token": settings.alertmanager_webhook_token}
    result.update({f"{name}_configured": connection_is_set(name, fallback, instance=instance)
                   for name, fallback in secret_fallbacks.items()})
    # GitHub App credentials are saved once for the whole instance, never per account.
    instance_secrets = {"github_app_client_secret": settings.github_app_client_secret, "github_app_private_key": ""}
    result.update({f"{name}_configured": connection_is_set(name, fallback, instance=True)
                   for name, fallback in instance_secrets.items()})
    return result
