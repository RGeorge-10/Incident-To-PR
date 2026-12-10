from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import settings
from ..database import current_owner, get_app_setting, set_app_settings

SERVICE_NAME = re.compile(r"[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?")


def normalize_github_repository(value: str) -> str:
    raw = value.strip()
    if re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", raw):
        owner, repository = raw.split("/", 1)
    else:
        parsed = urlparse(raw)
        if parsed.scheme != "https" or parsed.hostname not in {"github.com", "www.github.com"}:
            raise ValueError("Enter an HTTPS github.com repository link (or owner/repository).")
        parts = [part for part in parsed.path.strip("/").split("/") if part]
        if len(parts) != 2:
            raise ValueError("A repository link must point directly to https://github.com/OWNER/REPOSITORY.")
        owner, repository = parts
    if repository.lower().endswith(".git"):
        repository = repository[:-4]
    if (not re.fullmatch(r"[A-Za-z0-9_.-]+", owner) or not re.fullmatch(r"[A-Za-z0-9_.-]+", repository)
            or owner in {".", ".."} or repository in {".", ".."}):
        raise ValueError("Repository owner or name contains unsupported characters.")
    return f"{owner}/{repository}"


def repository_config() -> dict[str, str]:
    owner = current_owner()
    return {
        "code_repository": get_app_setting("code_repository", "" if owner else settings.github_code_repository),
        "gitops_repository": get_app_setting("gitops_repository", "" if owner else settings.github_gitops_repository),
    }


def code_base_branch() -> str:
    return get_app_setting("code_base_branch", settings.github_base_branch)


def gitops_base_branch() -> str:
    return get_app_setting("gitops_base_branch", settings.github_base_branch)


def active_repository_context(service: str = "") -> dict[str, Any]:
    repos = repository_config()
    code_repo = repos["code_repository"]
    profile = repository_context_profile(code_repo)
    code_files = (code_context_files(service) if profile.get("use_service_context_map")
                  else for_service(tuple(profile.get("code_context_files", [])), service))
    profile["code_context_files"] = list(code_files)
    for field in ("code_allowed_paths", "infra_context_files", "infra_allowed_paths"):
        profile[field] = list(for_service(tuple(profile.get(field, [])), service))
    # Resolve service-map lookups and templates at incident creation, so editing configuration
    # later cannot change this incident's source files or allowed edit paths.
    profile["use_service_context_map"] = False
    return {"code_repository": code_repo, "gitops_repository": repos["gitops_repository"],
            "code_base_branch": code_base_branch(), "gitops_base_branch": gitops_base_branch(), **profile}


def repository_context_profile(code_repository: str = "") -> dict[str, Any]:
    code_repository = code_repository or repository_config()["code_repository"]
    raw = get_app_setting(f"repository_context:{code_repository.lower()}", "") if code_repository else ""
    if raw:
        try:
            profile = json.loads(raw)
            if isinstance(profile, dict):
                return {"code_context_files": profile.get("code_context_files", []),
                        "code_allowed_paths": profile.get("code_allowed_paths", []),
                        "infra_context_files": profile.get("infra_context_files", []),
                        "infra_allowed_paths": profile.get("infra_allowed_paths", []),
                        "repository_context_customized": True,
                        "code_context_files_customized": bool(profile.get("code_context_files_customized", True)),
                        "use_service_context_map": bool(profile.get("use_service_context_map", False))}
        except (TypeError, ValueError):
            pass
    return {"code_context_files": list(settings.code_context_files), "code_allowed_paths": list(settings.code_allowed_paths),
            "infra_context_files": list(settings.infra_context_files), "infra_allowed_paths": list(settings.infra_allowed_paths),
            "repository_context_customized": False, "code_context_files_customized": False,
            "use_service_context_map": code_repository.lower() == "sim-lab/online-boutique"
            or code_repository.lower().endswith("/microservices-demo")}


def save_repository_context_profile(code_repository: str, profile: dict[str, Any]) -> None:
    set_app_settings({f"repository_context:{code_repository.lower()}": json.dumps(profile, separators=(",", ":"))})


def clean_repository_paths(values: list[str] | None, fallback: tuple[str, ...], field: str) -> list[str]:
    if values is None:
        return list(fallback)
    cleaned: list[str] = []
    for raw in values:
        if not isinstance(raw, str):
            raise ValueError(f"{field} entries must be text paths")
        path = raw.strip().replace("\\", "/")
        if path.startswith("/"):
            raise ValueError(f"{field} contains an unsafe or empty path")
        path = path.strip("/")
        parts = path.split("/")
        if (not path or len(path) > 500 or "\x00" in path or ":" in path or ".." in parts
                or any(part in {"", "."} for part in parts)):
            raise ValueError(f"{field} contains an unsafe or empty path")
        if path not in cleaned:
            cleaned.append(path)
    if not cleaned:
        raise ValueError(f"Set at least one path in {field}")
    return cleaned


def auto_monitor_config() -> dict[str, bool]:
    return {
        "enabled": get_app_setting("auto_monitor_enabled", "false").lower() == "true",
        "auto_analyze": get_app_setting("auto_analyze_enabled", "false").lower() == "true",
    }


def for_service(templates: tuple[str, ...], service: str) -> tuple[str, ...]:
    """Expand `$service` in configured paths.

    The service name comes from an incident report or alert, so it is untrusted: it is substituted
    only when it is a plain Kubernetes DNS label. Otherwise templated entries are dropped, which
    leaves the allowlist/context empty and makes the workflow fail closed.
    """
    safe = service if SERVICE_NAME.fullmatch(service or "") else None
    expanded = []
    for template in templates:
        if "$service" not in template:
            expanded.append(template)
        elif safe:
            expanded.append(template.replace("$service", safe))
    return tuple(expanded)


@lru_cache(maxsize=4)
def _load_context_map(path: Path) -> dict[str, tuple[str, ...]]:
    try:
        services = json.loads(path.read_text(encoding="utf-8")).get("services", {})
        return {name: tuple(str(f).strip().strip("/") for f in entry.get("code", []) if isinstance(f, str) and f.strip())
                for name, entry in services.items() if isinstance(entry, dict)}
    except (OSError, ValueError, AttributeError):
        return {}


def code_context_files(service: str) -> tuple[str, ...]:
    """Source files offered to the model for a code fix: the per-service map first, templates otherwise."""
    if SERVICE_NAME.fullmatch(service or ""):
        mapped = _load_context_map(settings.service_context_map).get(service)
        if mapped:
            return mapped
    return for_service(settings.code_context_files, service)
