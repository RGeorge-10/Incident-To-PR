"""Deterministic policy gate.

The gate inspects the actual proposed file contents, never the model's description of them.
Every rule fails closed: an unknown action, an unparsable manifest, or a missing base revision
denies the proposal. A passing result still always requires human approval.
"""
from __future__ import annotations

import re
from datetime import UTC, datetime
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from ..config import settings
from .actions import (
    ACTION_TYPES,
    RESERVED_TYPES,
    Action,
    ActionError,
    cpu_millis,
    lookup,
    memory_bytes,
    parse_action,
    plan,
)
from .runtime_config import for_service

POLICY_FILE = Path(__file__).resolve().parents[3] / "policy" / "policy.yaml"
ALLOWED_DECISIONS = {"INFRA_FIX", "CODE_FIX", "ROLLBACK", "ESCALATE_HUMAN"}


class PolicyFileError(RuntimeError):
    """The policy file is missing or malformed; the application must not start."""


def load_policy(path: Path = POLICY_FILE) -> dict[str, Any]:
    """Read and check the policy file. Any surprise is an error, never a default."""
    try:
        rules = yaml.safe_load(path.read_text(encoding="utf-8"))
        actions, protected = rules["actions"], rules["protected"]
        complete = (rules["version"] == "v3" and type(rules["history_depth"]) is int
                    and set(actions) == set(ACTION_TYPES + RESERVED_TYPES)
                    and all(rule["tier"] in {"standard", "elevated"} and type(rule["enabled"]) is bool for rule in actions.values())
                    and actions["set_netpol_rule"]["enabled"] is False and type(actions["revert_commit"]["max_age_hours"]) is int
                    and type(actions["set_replicas"]["min"]) is int and type(actions["set_replicas"]["max"]) is int
                    and memory_bytes(actions["set_memory_limit"]["max"]) > 0 and cpu_millis(actions["set_cpu_limit"]["max"]) > 0
                    and all(type(actions[name]["max_factor"]) in {int, float} for name in ("set_memory_limit", "set_cpu_limit"))
                    and all(isinstance(keys, list) for keys in actions["set_env"]["allowed_keys"].values())
                    and all(isinstance(word, str) and word for name in ("substrings", "file_names") for word in protected[name]))
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError, ActionError) as exc:
        raise PolicyFileError(f"Policy file {path} is missing or malformed") from exc
    if not complete:
        raise PolicyFileError(f"Policy file {path} is missing or malformed")
    return rules


RULES = load_policy()
RULE_VERSION = str(RULES["version"])
MIN_REPLICAS, MAX_REPLICAS = RULES["actions"]["set_replicas"]["min"], RULES["actions"]["set_replicas"]["max"]
SECRET_PATTERNS = (
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]{24,}"),
    re.compile(r"(?im)\b(?:password|passwd|secret|api[_-]?key|access[_-]?token)\s*[:=]\s*[\"']?(?!\$\{|\{\{)[^\"'\s,;#]{12,}"),
)


def _normalize(path: str) -> str:
    return PurePosixPath(path.replace("\\", "/")).as_posix().lstrip("/")


def _within(path: str, prefixes: tuple[str, ...]) -> bool:
    normalized = _normalize(path)
    return ".." not in PurePosixPath(normalized).parts and any(
        normalized == p or normalized.startswith(p.rstrip("/") + "/") for p in prefixes if p)


def _changed_paths(before: Any, after: Any, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    if isinstance(before, dict) and isinstance(after, dict):
        changed: list[tuple[str, ...]] = []
        for key in sorted(before.keys() | after.keys(), key=str):
            if key not in before or key not in after:
                changed.append((*prefix, str(key)))
            else:
                changed.extend(_changed_paths(before[key], after[key], (*prefix, str(key))))
        return changed
    if isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after):
            return [prefix]
        changed = []
        for index, (old_item, new_item) in enumerate(zip(before, after)):
            changed.extend(_changed_paths(old_item, new_item, (*prefix, str(index))))
        return changed
    # bool is a subclass of int in Python; `replicas: true` must not compare equal to `replicas: 1`.
    return [] if before == after and type(before) is type(after) else [prefix]


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _deny(reasons: list[str], checks: list[dict[str, Any]] | None = None, requires_approval: bool = False) -> dict[str, Any]:
    return {"allowed": False, "requires_approval": requires_approval, "reasons": reasons,
            "checks": checks or [], "rule_version": RULE_VERSION}


def _protected(path: str) -> bool:
    """True when the path names something no proposal may touch."""
    lower = path.lower()
    return (any(word in lower for word in RULES["protected"]["substrings"])
            or any(fnmatch(lower.rsplit("/", 1)[-1], pattern) for pattern in RULES["protected"]["file_names"]))


def _seen_before(action: Action, history: list[str]) -> set[Any]:
    """Values the action's field held in earlier revisions of the manifest."""
    seen: set[Any] = set()
    for content in history:
        try:
            document = yaml.safe_load(content)
            seen.add(lookup(document, next(iter(plan(action, document)))))
        except (yaml.YAMLError, ActionError, TypeError):
            continue
    return seen


def _measured(measure: Any) -> Any:
    """A measure that returns 0 for a quantity it cannot read, so bad history never widens a bound."""
    def safe(quantity: Any) -> int:
        try:
            return int(measure(quantity))
        except ActionError:
            return 0
    return safe


def _bound_reasons(action: Action, base_doc: dict[str, Any], planned: dict[tuple[str, ...], Any],
                   history: list[str], service: str) -> list[str]:
    """Why the declared value is outside the bounds the policy file sets for its action."""
    rule = RULES["actions"][action.type]
    target, value = next(iter(planned.items()))
    if action.type == "set_replicas":
        return [] if rule["min"] <= int(action.value) <= rule["max"] else [
            f"Replica count must be an integer from {rule['min']} to {rule['max']}"]
    if action.type in {"set_memory_limit", "set_cpu_limit"}:
        measure = memory_bytes if action.type == "set_memory_limit" else cpu_millis
        new, current = measure(action.value), measure(lookup(base_doc, target))
        restorable = [amount for amount in map(_measured(measure), _seen_before(action, history)) if amount]
        ceiling = min(max([current * rule["max_factor"], *restorable]), measure(rule["max"]))
        return [] if 0 < new <= ceiling else [
            (f"{action.type} must be above zero, at most {rule['max_factor']}x the current limit or a limit this "
            f"manifest had in its last {RULES['history_depth']} revisions, and at most {rule['max']}")]
    reasons = []
    if action.type == "set_env":
        allowed = [*rule["allowed_keys"].get("*", []), *rule["allowed_keys"].get(service, [])]
        if not any(fnmatch(action.name, pattern) for pattern in allowed):
            reasons.append(f"Environment variable {action.name} is not on the allowlist for this service")
    if value not in _seen_before(action, history):
        reasons.append(f"{action.type} value was not used in the last {RULES['history_depth']} revisions of this manifest")
    return reasons


def _declared(raw_actions: list[Any], path: str, base_doc: dict[str, Any], history: list[str],
              service: str) -> tuple[dict[tuple[str, ...], Any], list[str]]:
    """The fields the declared actions for this file may change, and every reason to refuse them."""
    fields: dict[tuple[str, ...], Any] = {}
    reasons: list[str] = []
    for raw in raw_actions:
        try:
            action = parse_action(raw)
            planned = plan(action, base_doc)
            reasons.extend(f"{reason}: {path}" for reason in _bound_reasons(action, base_doc, planned, history, service))
        except ActionError as exc:
            reasons.append(f"{exc}: {path}")
            continue
        if fields.keys() & planned.keys():
            reasons.append(f"Two actions change the same field: {path}")
        fields.update(planned)
    return fields, reasons


def _infra_reasons(path: str, base_content: str, content: str, raw_actions: list[Any],
                   history: list[str], service: str) -> list[str]:
    reasons: list[str] = []
    try:
        base_docs = list(yaml.safe_load_all(base_content))
        proposed_docs = list(yaml.safe_load_all(content))
    except yaml.YAMLError:
        return [f"Invalid YAML: {path}"]
    if len(base_docs) != 1 or len(proposed_docs) != 1 or not isinstance(base_docs[0], dict) or not isinstance(proposed_docs[0], dict):
        return [f"Infrastructure patch must replace a single YAML object: {path}"]
    base_doc, proposed_doc = base_docs[0], proposed_docs[0]
    if base_doc.get("kind") != "Deployment":
        reasons.append(f"Only Deployment manifests may be changed: {path}")
    for field in ("apiVersion", "kind"):
        if base_doc.get(field) != proposed_doc.get(field):
            reasons.append(f"Infrastructure identity field cannot change: {path} ({field})")
    base_meta = _mapping(base_doc.get("metadata"))
    new_meta = _mapping(proposed_doc.get("metadata"))
    for field in ("name", "namespace"):
        if base_meta.get(field) != new_meta.get(field):
            reasons.append(f"Infrastructure object identity cannot change: {path} ({field})")
    changed = set(_changed_paths(base_doc, proposed_doc))
    if not changed:
        reasons.append(f"Infrastructure patch has no effective change: {path}")
    if not raw_actions:
        reasons.append(f"No declared action covers this file: {path}")
    declared, action_reasons = _declared(raw_actions, path, base_doc, history, service)
    reasons.extend(action_reasons)
    for field_path in sorted(changed - declared.keys()):
        reasons.append(f"Changed field was not declared by an action: {path} ({'.'.join(field_path) or 'document'})")
    for field_path, value in declared.items():
        try:
            actual = lookup(proposed_doc, field_path)
        except ActionError:
            actual = None  # the field was removed, which no action declares
        if field_path not in changed or actual != value or type(actual) is not type(value):
            reasons.append(f"Declared action was not applied as declared: {path} ({'.'.join(field_path)})")
    return reasons


def _safe_path(path: Any) -> bool:
    """One canonical repository-relative spelling, so the judged path is the written path."""
    return (isinstance(path, str) and bool(path) and path == path.strip() and not path.startswith("/")
            and "\\" not in path and "\x00" not in path and ":" not in path
            and not any(part in {"", ".", ".."} for part in path.split("/")))


def _commit_age_hours(revert: dict[str, Any]) -> float | None:
    try:
        committed = datetime.fromisoformat(str(revert.get("date")))
        return (datetime.now(UTC) - committed.astimezone(UTC)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def validate_revert(patches: Any, revert: Any, allowed_paths: tuple[str, ...]) -> dict[str, Any]:
    """Judge a proposal that undoes one whole commit.

    `revert` is what the code read from Git: the commit, its date and parents, and each changed
    file before and after. The patches must restore exactly the earlier content, on files that
    still hold the commit's content.
    """
    rule = RULES["actions"]["revert_commit"]
    if not rule["enabled"]:
        return _deny(["revert_commit is not enabled in this policy"], requires_approval=True)
    if not isinstance(revert, dict) or not isinstance(revert.get("files"), list) or not revert["files"]:
        return _deny(["No commit was resolved for the rollback"], requires_approval=True)
    if not isinstance(patches, list) or not all(isinstance(p, dict) for p in patches):
        return _deny(["No patch was generated"], requires_approval=True)
    reasons: list[str] = []
    age = _commit_age_hours(revert)
    if age is None or age < 0 or age > rule["max_age_hours"]:
        reasons.append(f"The commit is not within the last {rule['max_age_hours']} hours")
    if len(revert.get("parents") or []) != 1:
        reasons.append("Only a commit with exactly one parent can be reverted")
    if len(revert["files"]) > settings.max_patch_files:
        reasons.append(f"The commit changes too many files (limit {settings.max_patch_files})")
    by_path = {p.get("path"): p for p in patches}
    if len(by_path) != len(patches) or set(by_path) != {f.get("path") for f in revert["files"] if isinstance(f, dict)}:
        reasons.append("The patch does not cover exactly the files the commit changed")
    for file in revert["files"]:
        path = file.get("path") if isinstance(file, dict) else None
        if not isinstance(path, str) or not _safe_path(path):
            reasons.append(f"Unsafe path: {path!r}")
            continue
        patch = by_path.get(path, {})
        if _protected(path):
            reasons.append(f"Protected path is forbidden: {path}")
        if not _within(path, allowed_paths):
            reasons.append(f"The commit touches a path outside the allowlist: {path}")
        if file.get("status") != "modified" or not isinstance(file.get("before"), str) or not isinstance(file.get("after"), str):
            reasons.append(f"Only commits that modify existing files can be reverted: {path}")
        elif patch.get("base_content") != file["after"]:
            reasons.append(f"The file changed after the commit; a revert would discard later work: {path}")
        elif patch.get("content") != file["before"] or not patch.get("sha"):
            reasons.append(f"The patch does not restore the content from before the commit: {path}")
        if isinstance(patch.get("content"), str) and any(pattern.search(patch["content"]) for pattern in SECRET_PATTERNS):
            reasons.append(f"Patch appears to contain a credential or private key: {path}")
    if reasons:
        return _deny(reasons, requires_approval=True)
    return {"allowed": True, "requires_approval": True, "reasons": [], "checks": [],
            "rule_version": RULE_VERSION, "approval_tier": rule["tier"], "patch_files": sorted(by_path),
            "reverted_commit": revert.get("sha")}


def _action_path(raw: Any) -> Any:
    return raw.get("path") if isinstance(raw, dict) else None


def validate_proposal(decision: dict[str, Any], patches: list[dict[str, str]], service: str = "",
                      allowed_paths: tuple[str, ...] | None = None, actions: list[Any] | None = None,
                      history: dict[str, list[str]] | None = None) -> dict[str, Any]:
    """Judge a proposal from its real file contents. `actions` are the declared infrastructure
    actions; `history` maps a manifest path to its earlier revisions, read from Git by the code."""
    action = decision.get("action") if isinstance(decision, dict) else None
    if action not in ALLOWED_DECISIONS:
        return _deny(["Unknown decision type"])
    if action == "ESCALATE_HUMAN":
        return _deny(["Decision requires human escalation"], requires_approval=True)
    if action == "ROLLBACK":
        return _deny(["A rollback is judged by validate_revert, from the commit read out of Git"], requires_approval=True)
    actions = actions if isinstance(actions, list) else []
    reserved = sorted({raw["type"] for raw in actions if isinstance(raw, dict) and raw.get("type") in RESERVED_TYPES})
    if reserved:
        return _deny([f"Action {name} is reserved and not enabled in policy {RULE_VERSION}" for name in reserved])
    if not isinstance(patches, list) or not patches:
        return _deny(["No patch was generated"])
    if len(patches) > settings.max_patch_files:
        return _deny([f"Patch changes too many files (limit {settings.max_patch_files})"])
    if any(not isinstance(p, dict) or not isinstance(p.get("content"), str) or not isinstance(p.get("path"), str) for p in patches):
        return _deny(["Patch entries must contain a text path and text content"])
    total = sum(len(p["content"].encode("utf-8")) for p in patches)
    if total > settings.max_patch_bytes:
        return _deny([f"Patch exceeds byte limit ({settings.max_patch_bytes})"])

    allowed_prefixes = for_service(allowed_paths if allowed_paths is not None else
                                   (settings.infra_allowed_paths if action == "INFRA_FIX" else settings.code_allowed_paths), service)
    buckets: dict[str, list[str]] = {name: [] for name in (
        "Safe file paths", "Path allowlist", "Protected resources", "No credentials in patch",
        "Change scope", "Pinned base revision")}
    patch_paths = {p["path"] for p in patches}
    for raw in actions if action == "INFRA_FIX" else []:
        if _action_path(raw) not in patch_paths:
            buckets["Change scope"].append(f"A declared action targets a file that is not in the patch: {_action_path(raw)!r}")
    seen_paths: set[str] = set()
    for patch in patches:
        path = patch["path"]
        # GitHub's contents endpoint and local POSIX path libraries can normalize dot,
        # repeated-separator, or backslash forms differently. Accept only one canonical
        # repository-relative spelling so the policy path is the path that gets written.
        normalized = path
        parts = path.split("/")
        if (not path or path != path.strip() or path.startswith("/") or "\\" in path
                or any(part in {"", ".", ".."} for part in parts)
                or "\x00" in path or ":" in path):
            buckets["Safe file paths"].append(f"Unsafe path: {path!r}")
            continue
        if normalized in seen_paths:
            buckets["Safe file paths"].append(f"Duplicate patch path: {normalized}")
        seen_paths.add(normalized)
        if _protected(normalized):
            buckets["Protected resources"].append(f"Protected path is forbidden: {path}")
        content = patch["content"]
        if "\x00" in content:
            buckets["Change scope"].append(f"Binary content is not allowed: {path}")
        if any(pattern.search(content) for pattern in SECRET_PATTERNS):
            buckets["No credentials in patch"].append(f"Patch appears to contain a credential or private key: {path}")
        if not _within(normalized, allowed_prefixes):
            kind = "Infrastructure" if action == "INFRA_FIX" else "Code"
            buckets["Path allowlist"].append(f"{kind} path is outside allowlist: {path}")
        base_content = patch.get("base_content")
        if action == "INFRA_FIX":
            if not normalized.lower().endswith((".yaml", ".yml")):
                buckets["Change scope"].append(f"Infrastructure changes must target YAML manifests: {path}")
            buckets["Change scope"].extend(_infra_reasons(
                path, base_content if isinstance(base_content, str) else "", content,
                [raw for raw in actions if _action_path(raw) == path], (history or {}).get(path, []), service))
        elif isinstance(base_content, str) and base_content == content:
            buckets["Change scope"].append(f"Code patch has no effective change: {path}")
        if not patch.get("sha") or not isinstance(base_content, str):
            buckets["Pinned base revision"].append(f"Missing base file revision: {path}")

    checks = [{"name": name, "passed": not problems, "detail": "; ".join(problems)} for name, problems in buckets.items()]
    reasons = [problem for problems in buckets.values() for problem in problems]
    if reasons:
        return _deny(reasons, checks)
    return {"allowed": True, "requires_approval": True, "reasons": [], "checks": checks,
            "rule_version": RULE_VERSION, "approval_tier": "standard", "patch_files": [p["path"] for p in patches], "patch_bytes": total}
