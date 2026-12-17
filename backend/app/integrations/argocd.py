from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
from kubernetes import client, config
from kubernetes.client.exceptions import ApiException
from kubernetes.config.config_exception import ConfigException

from ..config import settings
from ..connection_settings import connection_value


def argocd_application() -> str:
    return connection_value("argocd_application", settings.argocd_application)


def argocd_url() -> str:
    return connection_value("argocd_url", settings.argocd_url)


def argocd_token() -> str:
    return connection_value("argocd_token", settings.argocd_token)


def _read_application() -> dict[str, Any]:
    try:
        config.load_incluster_config()
    except ConfigException:
        config.load_kube_config(context=settings.k8s_context or None)
    return client.CustomObjectsApi().get_namespaced_custom_object(
        group="argoproj.io", version="v1alpha1", namespace="argocd",
        plural="applications", name=argocd_application(), _request_timeout=6)


def _repository_name(value: str) -> str:
    raw = value.strip()
    if raw.startswith("git@github.com:"):
        raw = raw.removeprefix("git@github.com:")
    else:
        parsed = urlsplit(raw)
        if parsed.hostname and parsed.hostname.lower() == "github.com":
            raw = parsed.path.strip("/")
        elif re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
            pass
        else:
            return ""
    raw = raw.removesuffix(".git").strip("/")
    return raw.lower() if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw) else ""


def _timestamp(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except ValueError:
        return None


def _status(payload: dict[str, Any], expected_repository: str | None,
            merged_at: str | None = None) -> dict[str, Any]:
    sync = payload.get("status", {}).get("sync", {}).get("status", "Unknown")
    health = payload.get("status", {}).get("health", {}).get("status", "Unknown")
    spec = payload.get("spec", {})
    sources = spec.get("sources") if isinstance(spec, dict) else None
    if not isinstance(sources, list):
        single = spec.get("source") if isinstance(spec, dict) else None
        sources = [single] if isinstance(single, dict) else []
    repositories = sorted({_repository_name(str(source.get("repoURL") or ""))
                           for source in sources if isinstance(source, dict)} - {""})
    expected = _repository_name(expected_repository) if expected_repository else ""
    matches = not expected or expected in repositories
    status = payload.get("status", {})
    sync_state = status.get("sync", {}) if isinstance(status, dict) else {}
    operation = status.get("operationState", {}) if isinstance(status, dict) else {}
    history = status.get("history", []) if isinstance(status, dict) else []
    observed_values = []
    operation_finished = _timestamp(operation.get("finishedAt")) if isinstance(operation, dict) else None
    if operation_finished and operation.get("phase") == "Succeeded":
        observed_values.append(operation_finished)
    if isinstance(history, list):
        observed_values.extend(t for t in (_timestamp(item.get("deployedAt")) for item in history
                                           if isinstance(item, dict)) if t)
    observed_at = max(observed_values) if observed_values else None
    merged = _timestamp(merged_at)
    fresh_after_merge = merged is None or bool(observed_at and observed_at >= merged)
    reason = None
    if not matches:
        reason = f"Argo CD application {argocd_application()!r} does not deploy the selected GitOps repository"
    elif not fresh_after_merge:
        reason = "Argo CD has no successful sync recorded after this pull request was merged"
    return {"configured": True, "synced": sync == "Synced" and matches and fresh_after_merge,
            "healthy": health == "Healthy" and matches and fresh_after_merge, "sync_status": sync,
            "health_status": health, "revision": sync_state.get("revision"),
            "revisions": sync_state.get("revisions"), "source_repositories": repositories,
            "repository_matches": matches, "fresh_after_merge": fresh_after_merge,
            "sync_observed_at": observed_at.isoformat() if observed_at else None, "reason": reason}


async def application_status(expected_repository: str | None = None,
                             merged_at: str | None = None) -> dict[str, Any]:
    """Read-only Argo CD Application status: Kubernetes API first, Argo CD REST API as fallback."""
    try:
        payload = await asyncio.to_thread(_read_application)
        return _status(payload, expected_repository, merged_at)
    except ApiException as exc:
        if exc.status == 404:
            return {"configured": False, "synced": False, "healthy": False,
                    "reason": f"Argo CD application {argocd_application()!r} is not installed"}
        if not (argocd_url() and argocd_token()):
            return {"configured": True, "synced": False, "healthy": False,
                    "reason": f"Read-only Kubernetes API query failed ({exc.status})"}
    except Exception as exc:  # noqa: BLE001 - any Argo CD read failure is reported as not verified (fail closed)
        if not argocd_url() or not argocd_token():
            return {"configured": False, "synced": False, "healthy": False,
                    "reason": f"Read-only Kubernetes API unavailable: {type(exc).__name__}"}
    try:
        async with httpx.AsyncClient(timeout=10, verify=settings.argocd_verify_tls) as http:
            response = await http.get(
                f"{argocd_url()}/api/v1/applications/{argocd_application()}",
                headers={"Authorization": f"Bearer {argocd_token()}"})
            response.raise_for_status()
            payload = response.json()
        return _status(payload, expected_repository, merged_at)
    except Exception as exc:  # noqa: BLE001 - any Argo CD read failure is reported as not verified (fail closed)
        return {"configured": True, "synced": False, "healthy": False,
                "reason": f"Argo CD status query failed: {type(exc).__name__}"}
