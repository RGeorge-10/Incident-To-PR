from __future__ import annotations

import asyncio
import hashlib
import json
import math
import re
from functools import lru_cache
from typing import Any, TypedDict

import litellm
from langgraph.graph import END, StateGraph
from litellm import RateLimitError, acompletion

# Providers differ in which sampling parameters they accept; drop unsupported ones instead of failing.
litellm.drop_params = True
litellm.telemetry = False

from ..config import settings
from ..connection_settings import connection_value
from ..database import add_event
from ..integrations.github import GitHubClient, GitHubError
from ..integrations.telemetry import (
    kubernetes_evidence,
    loki_evidence,
    prometheus_evidence,
)
from . import budget
from .actions import ActionError, apply_action, parse_action
from .policy import (
    RULE_VERSION,
    RULES,
    SECRET_PATTERNS,
    validate_proposal,
    validate_revert,
)
from .prompts import load_prompt
from .runtime_config import for_service


class IncidentState(TypedDict, total=False):
    incident: dict[str, Any]
    evidence: list[dict[str, Any]]
    diagnosis: dict[str, Any]
    decision: dict[str, Any]
    patches: list[dict[str, str]]
    actions: list[dict[str, Any]]
    history: dict[str, list[str]]
    revert: dict[str, Any]
    engineer_summary: str
    rollback_plan: str
    repository: str
    base_branch: str
    policy: dict[str, Any]
    workflow_error: str | None


class WorkflowUnavailable(RuntimeError):
    """A prerequisite is missing; the incident stays open and nothing is proposed."""


class AnalysisStopped(RuntimeError):
    """The kill switch is on; the incident stays open and nothing is proposed."""


class ModelError(RuntimeError):
    """The model provider failed or returned unusable output; the analysis fails closed."""


class QuotaExhausted(RuntimeError):
    """Every configured provider is rate limited or over quota; the incident goes to a human."""


FAULT_CLASSES = {"INFRA", "CODE", "AMBIGUOUS", "UNKNOWN"}
ACTIONS = {"INFRA_FIX", "CODE_FIX", "ROLLBACK", "ESCALATE_HUMAN"}
MIN_CONFIDENCE = 0.65
DIAGNOSER_PROMPT = load_prompt("diagnoser")
DECIDER_PROMPT = load_prompt("decider")
INFRA_ENGINEER_PROMPT = load_prompt("infra_engineer")
CODE_ENGINEER_PROMPT = load_prompt("code_engineer")
INFRA_CONSTRAINTS = str(load_prompt("infra_constraints"))


def _confidence(value: Any) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return 0.0
    return 0.0 if math.isnan(number) else max(0.0, min(1.0, number))


def _bounded_json(payload: dict[str, Any], limit: int) -> str:
    """Serialize prompt context, refusing (not truncating) when it is too large.

    Truncated JSON could cut a source file in half; a model that echoes it back would produce a
    destructive patch. Failing closed is the only safe behaviour.
    """
    text = json.dumps(payload, ensure_ascii=False)
    if len(text) > limit:
        raise WorkflowUnavailable(f"Analysis context is too large for the model request ({len(text)} > {limit} characters)")
    return text


def _temperature_for(model: str) -> float | None:
    """Sampling temperature to send, or None to omit it.

    Current Claude models reject non-default sampling parameters with a 400, so nothing is sent
    for them unless LLM_TEMPERATURE is set explicitly.
    """
    configured = settings.llm_temperature.strip()
    if configured:
        try:
            return float(configured)
        except ValueError:
            return None
    return None if "claude" in model.lower() else 0.0


def _redact(value: Any) -> Any:
    if isinstance(value, str):
        value = value[:6000]
        value = re.sub(r"(?i)(authorization\s*[:=]\s*bearer\s+)\S+", r"\1[REDACTED]", value)
        value = re.sub(r"(?i)((?:password|token|secret|api[_-]?key)\s*[:=]\s*)[^\s,;]+", r"\1[REDACTED]", value)
        return value
    if isinstance(value, list):
        return [_redact(item) for item in value[:60]]
    if isinstance(value, dict):
        return {str(k)[:100]: _redact(v) for k, v in list(value.items())[:80]}
    return value


# Simulation-lab only: a model and key typed into the dashboard. Held in memory, never persisted or logged.
session_model: dict[str, str] = {}


def active_model() -> tuple[str, str, str]:
    if session_model:
        return session_model["model"], session_model["api_key"], ""
    return (connection_value("llm_model", settings.llm_model),
            connection_value("llm_api_key", settings.llm_api_key),
            connection_value("llm_api_base", settings.llm_api_base))


async def check_model(model: str, api_key: str, api_base: str = "") -> None:
    """One tiny request to confirm the model id and key work. Raises the provider error otherwise."""
    kwargs: dict[str, Any] = {"model": model, "api_key": api_key, "max_tokens": 512, "timeout": 30,
                              "messages": [{"role": "user", "content": "Reply with the single word: ok"}]}
    if api_base:
        kwargs["api_base"] = api_base
    temperature = _temperature_for(model)
    if temperature is not None:
        kwargs["temperature"] = temperature
    await acompletion(**kwargs)


async def _model_json(system: str, user: str, incident_id: str, stage: str) -> dict[str, Any]:
    llm_model, llm_api_key, llm_api_base = active_model()
    if not llm_model or not llm_api_key:
        raise WorkflowUnavailable("Model provider is not configured; incident remains open and no change is proposed")
    if budget.kill_switch_on():
        raise AnalysisStopped("The kill switch is on; analysis stopped and no change was proposed")
    over_budget = budget.budget_block(incident_id)
    if over_budget:
        add_event(incident_id, "budget", "budget.exceeded", {"stage": stage, "reason": over_budget})
        raise ModelError(f"{over_budget}; analysis halted and no change was proposed")
    kwargs: dict[str, Any] = {"model": llm_model, "api_key": llm_api_key,
                              "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
                              "max_tokens": settings.llm_max_tokens, "timeout": settings.llm_timeout_seconds}
    if llm_api_base:
        kwargs["api_base"] = llm_api_base
    if any(pattern.search(user) for pattern in SECRET_PATTERNS):
        add_event(incident_id, f"model:{stage}", "llm.blocked_sensitive_context", {
            "input_sha256": hashlib.sha256(user.encode("utf-8")).hexdigest()})
        raise WorkflowUnavailable("Model request blocked because repository or incident context matched a credential pattern")
    attempts = [(llm_model, llm_api_key, llm_api_base)]
    if not session_model and settings.llm_fallback_model and settings.llm_fallback_model != llm_model:
        attempts.append((settings.llm_fallback_model,
                         settings.llm_fallback_api_key or llm_api_key,
                         settings.llm_fallback_api_base or llm_api_base))
    result = None
    for model, api_key, api_base in attempts:
        over_quota = budget.quota_block(model)
        if over_quota:
            add_event(incident_id, f"model:{stage}", "llm.quota_exhausted", {"model": model, "reason": over_quota})
            if model == attempts[-1][0]:
                raise QuotaExhausted(f"{over_quota}; no further provider is configured")
            continue
        kwargs["model"] = model
        kwargs.pop("temperature", None)
        temperature = _temperature_for(model)
        if temperature is not None:
            kwargs["temperature"] = temperature
        kwargs["api_key"] = api_key
        if api_base:
            kwargs["api_base"] = api_base
        else:
            kwargs.pop("api_base", None)
        if settings.llm_trace_enabled:
            add_event(incident_id, f"model:{stage}", "llm.request", {
                "model": model, "prompt_version": getattr(system, "version", "unversioned"), "messages": kwargs["messages"],
                "temperature": kwargs.get("temperature"), "max_tokens": kwargs["max_tokens"]})
        try:
            result = await acompletion(**kwargs)
            break
        except Exception as exc:
            if settings.llm_trace_enabled:
                add_event(incident_id, f"model:{stage}", "llm.error", {"model": model, "error": type(exc).__name__})
            if model == attempts[-1][0]:
                if isinstance(exc, RateLimitError):
                    raise QuotaExhausted(f"{model} is rate limited by its provider; no further provider is configured") from exc
                raise ModelError(f"Model provider request failed ({type(exc).__name__}); no change was proposed") from exc
    try:
        if result is None:
            raise ValueError("model provider returned no response")
        budget.record(incident_id, stage, kwargs["model"], result)
        choice = result.choices[0]
        content = choice.message.content or ""
        finish = getattr(choice, "finish_reason", None)
        if finish == "length":
            raise ModelError(f"Model output for the {stage} stage was cut off at LLM_MAX_TOKENS; raise it and retry. No change was proposed")
        if finish in {"refusal", "content_filter"}:
            raise ModelError(f"The model declined the {stage} request; no change was proposed")
        if settings.llm_trace_enabled:
            response_content = content
            if any(pattern.search(response_content) for pattern in SECRET_PATTERNS):
                response_content = "[REDACTED: model response matched a credential pattern]"
            usage = getattr(result, "usage", None)
            add_event(incident_id, f"model:{stage}", "llm.response", {
                "model": getattr(result, "model", None) or kwargs["model"],
                "response_id": getattr(result, "id", None), "content": response_content,
                "fallback": kwargs["model"] != llm_model,
                "usage": usage.model_dump() if usage else None})
        parsed = _json_object(content)
        if parsed is None:
            parsed = await _repair(kwargs, content, incident_id, stage)
        return parsed
    except ModelError:
        raise
    except Exception as exc:
        raise ModelError(f"Model response for the {stage} stage was not valid JSON; no change was proposed") from exc


def _json_object(content: str) -> dict[str, Any] | None:
    """The JSON object in a model reply, or None when there is not exactly one usable object."""
    match = re.search(r"\{[\s\S]*\}", content)
    try:
        parsed = json.loads(match.group(0)) if match else None
    except ValueError:
        return None
    return parsed if isinstance(parsed, dict) else None


REPAIR_REQUEST = "Your reply was not a single valid JSON object. Reply again with only the JSON object, nothing else."


async def _repair(kwargs: dict[str, Any], content: str, incident_id: str, stage: str) -> dict[str, Any]:
    """One second chance for a malformed reply, on the same model. After that the stage fails closed."""
    add_event(incident_id, f"model:{stage}", "llm.repair_requested", {"model": kwargs["model"]})
    over_budget = budget.budget_block(incident_id)
    if budget.kill_switch_on() or over_budget:
        raise ValueError("no repair attempt: the kill switch is on or the budget is spent")
    retry = {**kwargs, "messages": [*kwargs["messages"], {"role": "assistant", "content": content[:20000]},
                                    {"role": "user", "content": REPAIR_REQUEST}]}
    result = await acompletion(**retry)
    budget.record(incident_id, f"{stage}:repair", kwargs["model"], result)
    parsed = _json_object(result.choices[0].message.content or "")
    if parsed is None:
        raise ValueError("model response was not a JSON object after one repair attempt")
    return parsed


def _evidence_brief(evidence: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Trim evidence for the prompt so the request stays bounded but remains valid JSON."""
    brief = []
    for item in evidence:
        entry = dict(item)
        if isinstance(entry.get("items"), list):
            entry["items"] = entry["items"][:25]
        for key in ("pods", "events"):
            if isinstance(entry.get(key), list):
                entry[key] = entry[key][:15]
        brief.append(entry)
    return brief


def _service_match(value: Any, service: str) -> bool:
    name = str(value or "").lower()
    expected = service.lower()
    return name == expected or name.startswith(expected + "-")


def _has_usable_telemetry(item: dict[str, Any], service: str) -> bool:
    if item.get("error"):
        return False
    source = item.get("source")
    if source == "prometheus":
        for query in item.get("items", []):
            if not isinstance(query, dict) or not isinstance(query.get("result"), list) or not query["result"]:
                continue
            if query.get("name") != "configured_query":
                return True  # The built-in queries constrain deployment/pod labels to this service.
            for row in query["result"]:
                labels = row.get("metric", {}) if isinstance(row, dict) else {}
                if isinstance(labels, dict) and any(_service_match(labels.get(key), service)
                                                    for key in ("service", "deployment", "pod", "app", "job")):
                    return True
        return False
    if source == "loki":
        return any(isinstance(line, dict) and any(_service_match(line.get(key), service)
                   for key in ("service", "deployment", "pod", "app")) for line in item.get("items", []))
    if source == "kubernetes":
        return any(isinstance(row, dict) and _service_match(row.get("name"), service)
                   for key in ("deployments", "pods") for row in item.get(key, [])) or any(
            isinstance(row, dict) and _service_match(row.get("object"), service) for row in item.get("events", []))
    return False


async def gitops_history(incident: dict[str, Any]) -> dict[str, Any]:
    """Recent Git changes to the service's manifest: what was deployed, by whom, and when."""
    repository, branch, paths = _repository_for("INFRA_FIX", incident["service"], incident.get("repository_context"))
    if not (repository and branch and paths):
        return {"source": "gitops_history", "configured": False}
    found = {"source": "gitops_history", "configured": True, "repository": repository, "branch": branch, "path": paths[0]}
    try:
        return {**found, "commits": await GitHubClient().recent_changes(repository, branch, paths[0])}
    except GitHubError as exc:
        return {**found, "commits": [], "error": str(exc)[:300]}


async def gather_evidence(state: IncidentState) -> dict[str, Any]:
    incident = state["incident"]
    service = incident["service"]
    prom, loki, k8s, git = await asyncio.gather(prometheus_evidence(service), loki_evidence(service),
                                                asyncio.to_thread(kubernetes_evidence, service), gitops_history(incident))
    evidence = [
        {"id": f"ev-{incident['id'][:8]}-prom", **prom},
        {"id": f"ev-{incident['id'][:8]}-loki", **loki},
        {"id": f"ev-{incident['id'][:8]}-k8s", **k8s},
        {"id": f"ev-{incident['id'][:8]}-git", **git},
        {"id": f"ev-{incident['id'][:8]}-report", "source": "incident_report",
         "configured": True, "summary": incident["summary"], "labels": incident.get("labels", {})},
    ]
    evidence = _redact(evidence)
    add_event(incident["id"], "observer", "evidence.collected", {
        "sources": [{"id": e["id"], "source": e.get("source"),
                     "usable_for_diagnosis": (e.get("source") == "incident_report"
                                              or _has_usable_telemetry(e, service)),
                     "error": e.get("error")} for e in evidence]})
    return {"evidence": evidence}


async def diagnose(state: IncidentState) -> dict[str, Any]:
    incident = state["incident"]
    evidence = state.get("evidence", [])
    telemetry = [e for e in evidence if _has_usable_telemetry(e, incident["service"])]
    if not telemetry:
        answer: dict[str, Any] = {"root_cause": "The connected runtime returned no service-specific observations.",
                  "fault_class": "UNKNOWN", "confidence": 0.0, "evidence_ids": [],
                  "contradictions": [], "missing_evidence": ["matching Prometheus, Loki, or Kubernetes data"],
                  "rationale": "A symptom report without service-matched runtime evidence cannot support an automated repair.",
                  "guard": "No service-specific telemetry was found; escalated without sending a diagnosis request to the model"}
        add_event(incident["id"], "diagnoser", "diagnosis.completed", {
            "fault_class": "UNKNOWN", "confidence": 0.0, "evidence_ids": [], "guard": answer["guard"]})
        return {"diagnosis": answer}
    prompt = {"incident": {"service": incident["service"], "summary": incident["summary"]},
              "evidence": _evidence_brief(evidence)}
    answer = await _model_json(
        DIAGNOSER_PROMPT,
        _bounded_json(prompt, 40000), incident["id"], "diagnoser")
    allowed_ids = {e["id"] for e in evidence}
    cited_ids = answer.get("evidence_ids")
    cited = cited_ids if isinstance(cited_ids, list) else []
    answer["evidence_ids"] = [x for x in cited if isinstance(x, str) and x in allowed_ids]
    answer["confidence"] = _confidence(answer.get("confidence"))
    answer["fault_class"] = str(answer.get("fault_class", "UNKNOWN")).upper()
    if answer["fault_class"] not in FAULT_CLASSES:
        answer["fault_class"] = "UNKNOWN"
    telemetry_ids = {e["id"] for e in telemetry}
    if not answer["evidence_ids"]:
        answer["fault_class"], answer["confidence"] = "UNKNOWN", 0.0
        answer["guard"] = "No valid evidence ID was cited; diagnosis downgraded to UNKNOWN"
    elif not telemetry_ids.intersection(answer["evidence_ids"]):
        # A human report alone is a symptom, not evidence of a cause.
        answer["fault_class"], answer["confidence"] = "UNKNOWN", min(answer["confidence"], 0.3)
        answer["guard"] = "Diagnosis cites no successfully collected telemetry; downgraded to UNKNOWN"
    add_event(incident["id"], "diagnoser", "diagnosis.completed", {
        "fault_class": answer["fault_class"], "confidence": answer["confidence"], "evidence_ids": answer["evidence_ids"]})
    return {"diagnosis": answer}


async def decide(state: IncidentState) -> dict[str, Any]:
    incident, diagnosis = state["incident"], state["diagnosis"]
    fault_class = diagnosis.get("fault_class")
    diagnosis_confidence = _confidence(diagnosis.get("confidence"))
    if fault_class in {"AMBIGUOUS", "UNKNOWN"} or diagnosis_confidence < MIN_CONFIDENCE:
        rationale = "Diagnosis is uncertain or lacks service-specific evidence; human investigation is required."
        answer: dict[str, Any] = {"action": "ESCALATE_HUMAN", "confidence": diagnosis_confidence,
                  "rationale": rationale, "evidence_ids": list(diagnosis.get("evidence_ids") or []),
                  "overridden_by_guard": ["Uncertain diagnoses cannot authorize an automated repair"]}
        add_event(incident["id"], "decider", "decision.made", {
            "action": answer["action"], "guards": answer["overridden_by_guard"]})
        return {"decision": answer}
    answer = await _model_json(
        DECIDER_PROMPT,
        _bounded_json({"incident": {"service": incident["service"], "summary": incident["summary"]},
                       "diagnosis": diagnosis}, 20000),
        incident["id"], "decider")
    action = answer.get("action")
    answer["confidence"] = _confidence(answer.get("confidence"))
    cited_ids = answer.get("evidence_ids")
    cited = cited_ids if isinstance(cited_ids, list) else []
    diagnosis_ids = set(diagnosis.get("evidence_ids") or [])
    answer["evidence_ids"] = [value for value in cited if isinstance(value, str) and value in diagnosis_ids]
    overrides: list[str] = []
    if not isinstance(action, str) or action not in ACTIONS:
        overrides.append(f"Model returned an unknown action ({str(action)[:40]!r})")
        action = "ESCALATE_HUMAN"
    if action != "ESCALATE_HUMAN":
        # Deterministic guards: the model cannot talk its way past a weak or mismatched diagnosis.
        if diagnosis.get("confidence", 0) < MIN_CONFIDENCE:
            overrides.append(f"Diagnosis confidence is below {MIN_CONFIDENCE}")
        elif answer["confidence"] < MIN_CONFIDENCE:
            overrides.append(f"Decision confidence is below {MIN_CONFIDENCE}")
        elif not answer["evidence_ids"]:
            overrides.append("Decision cites no evidence from the diagnosis")
        elif fault_class in {"AMBIGUOUS", "UNKNOWN"}:
            overrides.append(f"Diagnosis fault class is {fault_class}")
        elif (action, fault_class) in {("INFRA_FIX", "CODE"), ("CODE_FIX", "INFRA")}:
            overrides.append(f"{action} contradicts the diagnosed fault class {fault_class}")
        if action == "ROLLBACK" and not overrides and answer.get("revert_commit") not in _history_commits(state.get("evidence", [])):
            overrides.append("ROLLBACK did not name a commit from the Git history evidence")
        if overrides:
            action = "ESCALATE_HUMAN"
    answer["action"] = action
    answer["confidence"] = _confidence(answer.get("confidence"))
    if overrides:
        answer["overridden_by_guard"] = overrides
    add_event(incident["id"], "decider", "decision.made", {"action": action, "guards": overrides})
    return {"decision": answer}


def _history_commits(evidence: list[dict[str, Any]]) -> set[str]:
    """Commits the Git history evidence showed: the only ones a rollback may name."""
    return {str(commit.get("sha")) for item in evidence if item.get("source") == "gitops_history"
            for commit in item.get("commits", []) if isinstance(commit, dict) and commit.get("sha")}


async def revert_proposal(repository: str, base_branch: str, sha: str) -> dict[str, Any]:
    """Patches that undo one commit, with what was read from Git so the gate can re-check them."""
    github = GitHubClient()
    commit = await github.commit_changes(repository, sha)
    patches: list[dict[str, str]] = []
    for file in commit["files"]:
        if file["status"] != "modified" or len(commit["parents"]) != 1:
            continue
        file["before"] = (await github.get_file(repository, commit["parents"][0], file["path"]))["content"]
        file["after"] = (await github.get_file(repository, sha, file["path"]))["content"]
        current = await github.get_file(repository, base_branch, file["path"])
        patches.append({"path": file["path"], "content": file["before"], "sha": current["sha"], "base_content": current["content"]})
    return {"patches": patches, "revert": commit}


async def rollback(state: IncidentState) -> dict[str, Any]:
    """ROLLBACK: build the revert of the named commit in code; the gate judges it like any proposal."""
    incident, sha = state["incident"], str(state["decision"].get("revert_commit"))
    repository, base_branch, _ = _repository_for("INFRA_FIX", incident["service"], incident.get("repository_context"))
    result: dict[str, Any] = {"patches": [], "repository": repository, "base_branch": base_branch,
                              "actions": [{"type": "revert_commit", "sha": sha}],
                              "engineer_summary": f"Revert commit {sha[:12]}.",
                              "rollback_plan": "Revert this pull request to restore the commit."}
    try:
        result.update(await revert_proposal(repository, base_branch, sha))
    except GitHubError as exc:
        result["workflow_error"] = f"The commit could not be read; no rollback was proposed: {str(exc)[:300]}"
    add_event(incident["id"], "engineer", "proposal.generated", {
        "repository": repository, "files": [p["path"] for p in result["patches"]], "actions": result["actions"]})
    return result


def briefing(incident: dict[str, Any], diagnosis: dict[str, Any], decision: dict[str, Any], reasons: list[str]) -> dict[str, Any]:
    """What a person taking over an escalated incident needs, assembled from the recorded analysis."""
    missing = [str(item)[:500] for item in diagnosis.get("missing_evidence") or []]
    return {"symptoms": incident.get("summary", ""), "likely_cause": str(diagnosis.get("root_cause", ""))[:2000],
            "fault_class": diagnosis.get("fault_class"), "confidence": diagnosis.get("confidence"),
            "evidence_ids": list(diagnosis.get("evidence_ids") or []),
            "ruled_out": [str(item)[:500] for item in diagnosis.get("contradictions") or []],
            "why_escalated": [*decision.get("overridden_by_guard", []), *reasons, str(decision.get("rationale", ""))[:2000]],
            "next_checks": [f"Obtain: {item}" for item in missing] or ["Inspect the service's recent deployments and logs by hand."]}


def _repository_for(action: str, service: str, context: dict[str, Any] | None = None) -> tuple[str, str, tuple[str, ...]]:
    context = context or {}
    if action == "INFRA_FIX":
        return (context.get("gitops_repository", ""),
                context.get("gitops_base_branch", ""),
                for_service(tuple(context.get("infra_context_files", [])), service))
    if action == "CODE_FIX":
        source_paths = for_service(tuple(context.get("code_context_files", [])), service)
        return (context.get("code_repository", ""),
                context.get("code_base_branch", ""), source_paths)
    return "", "", ()


async def engineer(state: IncidentState) -> dict[str, Any]:
    incident = state["incident"]
    action = state["decision"]["action"]
    repository, base_branch, paths = _repository_for(action, incident["service"], incident.get("repository_context"))
    if not repository:
        return {"patches": [], "workflow_error": f"This incident has no pinned repository for {action}; create a new incident after connecting a repository"}
    if not base_branch:
        return {"patches": [], "repository": repository,
                "workflow_error": "This incident has no pinned target branch; create a new incident after connecting a repository"}
    if not paths:
        return {"patches": [], "repository": repository,
                "workflow_error": f"No repository context file is configured for service {incident['service']!r}"}
    files, missing = [], []
    try:
        github = GitHubClient()
        for path in paths:
            try:
                files.append(await github.get_file(repository, base_branch, path))
            except GitHubError as exc:
                if exc.status != 404:
                    raise
                missing.append(path)
    except GitHubError as exc:
        return {"patches": [], "repository": repository,
                "workflow_error": f"Repository context unavailable; diagnosis is retained but no patch can be proposed: {exc}"}
    if not files:
        return {"patches": [], "repository": repository,
                "workflow_error": f"None of the configured context files exist in {repository}@{base_branch}: {', '.join(missing)}"}
    prompt = {"action": action, "incident": {"service": incident["service"], "summary": incident["summary"]},
              "diagnosis": state["diagnosis"],
              "constraints": INFRA_CONSTRAINTS if action == "INFRA_FIX" else "Change only the supplied source files.",
              "files": [{"path": f["path"], "content": f["content"]} for f in files]}
    answer = await _model_json(INFRA_ENGINEER_PROMPT if action == "INFRA_FIX" else CODE_ENGINEER_PROMPT,
                               _bounded_json(prompt, 120000), incident["id"], "engineer")
    source_by_path = {f["path"]: f for f in files}
    if action == "INFRA_FIX":
        return await _infra_proposal(incident, answer, source_by_path, repository, base_branch)
    patches: list[dict[str, str]] = []
    ignored = 0
    proposed_patches = answer.get("patches")
    proposed = proposed_patches if isinstance(proposed_patches, list) else []
    for p in proposed:
        if not isinstance(p, dict) or p.get("path") not in source_by_path or not isinstance(p.get("content"), str):
            ignored += 1
            continue
        source = source_by_path[p["path"]]
        patches.append({"path": p["path"], "content": p["content"], "sha": source["sha"],
                        "base_content": source["content"]})
    add_event(incident["id"], "engineer", "proposal.generated", {
        "repository": repository, "files": [p["path"] for p in patches], "ignored_out_of_scope_entries": ignored})
    result: dict[str, Any] = {"patches": patches, "repository": repository, "base_branch": base_branch,
                              "engineer_summary": str(answer.get("summary", ""))[:2000],
                              "rollback_plan": str(answer.get("rollback_plan", ""))[:2000]}
    if ignored:
        result["workflow_error"] = f"{ignored} proposed file entr{'y was' if ignored == 1 else 'ies were'} outside the supplied context and ignored"
    return result


def _apply_actions(raw_actions: Any, sources: dict[str, dict[str, str]]) -> tuple[list[dict[str, str]], list[dict[str, Any]]]:
    """Turn declared actions into patches by editing the supplied manifests in code."""
    if not isinstance(raw_actions, list) or not raw_actions:
        raise ActionError("The proposer declared no action")
    contents: dict[str, str] = {}
    for raw in raw_actions:
        action = parse_action(raw)
        if action.path not in sources:
            raise ActionError(f"The action targets a file outside the supplied context: {action.path[:200]}")
        contents[action.path] = apply_action(contents.get(action.path, sources[action.path]["content"]), action)
    patches = [{"path": path, "content": content, "sha": sources[path]["sha"], "base_content": sources[path]["content"]}
               for path, content in contents.items()]
    return patches, raw_actions


async def _manifest_history(repository: str, base_branch: str, actions: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Earlier revisions of each manifest whose action is judged against previous values. Read-only."""
    paths = {str(raw["path"]) for raw in actions if raw.get("type") != "set_replicas"}
    github = GitHubClient()
    return {path: await github.file_history(repository, base_branch, path, RULES["history_depth"]) for path in sorted(paths)}


async def _infra_proposal(incident: dict[str, Any], answer: dict[str, Any], sources: dict[str, dict[str, str]],
                          repository: str, base_branch: str) -> dict[str, Any]:
    """An infrastructure proposal: the model names typed actions, the code writes the files."""
    result: dict[str, Any] = {"patches": [], "actions": [], "repository": repository, "base_branch": base_branch,
                              "engineer_summary": str(answer.get("summary", ""))[:2000],
                              "rollback_plan": str(answer.get("rollback_plan", ""))[:2000]}
    try:
        result["patches"], result["actions"] = _apply_actions(answer.get("actions"), sources)
        result["history"] = await _manifest_history(repository, base_branch, result["actions"])
    except (ActionError, GitHubError) as exc:
        result["workflow_error"] = f"No infrastructure patch was produced: {str(exc)[:300]}"
    add_event(incident["id"], "engineer", "proposal.generated", {
        "repository": repository, "files": [p["path"] for p in result["patches"]],
        "actions": [{key: raw.get(key) for key in ("type", "path", "container", "name", "value")} for raw in result["actions"]]})
    return result


def gate(state: IncidentState) -> dict[str, Any]:
    incident = state["incident"]
    context = incident.get("repository_context") or {}
    action = (state.get("decision") or {}).get("action")
    if action == "ROLLBACK":
        allowed = for_service((*context.get("infra_allowed_paths", []), *context.get("code_allowed_paths", [])), incident["service"])
        policy = validate_revert(state.get("patches", []), state.get("revert"), allowed)
        if not GitHubClient.connected():
            policy["allowed"] = False
            policy["reasons"].append("GitHub integration is not configured")
        add_event(incident["id"], "policy-gate", "policy.evaluated", {
            "allowed": policy["allowed"], "reasons": policy["reasons"], "rule_version": policy.get("rule_version")})
        return {"policy": policy}
    field = "infra_allowed_paths" if action == "INFRA_FIX" else "code_allowed_paths"
    configured_paths = context.get(field)
    policy = validate_proposal(state.get("decision", {}), state.get("patches", []), incident["service"],
                               tuple(configured_paths) if isinstance(configured_paths, list) else (),
                               actions=state.get("actions"), history=state.get("history"))
    if not GitHubClient.connected():
        policy["allowed"] = False
        policy["reasons"].append("GitHub integration is not configured")
    add_event(incident["id"], "policy-gate", "policy.evaluated", {
        "allowed": policy["allowed"], "reasons": policy["reasons"], "rule_version": policy.get("rule_version")})
    return {"policy": policy}


def _route_after_decision(state: IncidentState) -> str:
    action = state.get("decision", {}).get("action")
    return "finish" if action == "ESCALATE_HUMAN" else "rollback" if action == "ROLLBACK" else "engineer"


async def _finish_escalation(state: IncidentState) -> dict[str, Any]:
    reason = "Human escalation selected; no patch generated"
    return {"patches": [], "policy": {"allowed": False, "requires_approval": True,
            "reasons": [reason], "checks": [], "rule_version": RULE_VERSION}}


@lru_cache(maxsize=1)
def compile_workflow():
    graph = StateGraph(IncidentState)
    graph.add_node("evidence", gather_evidence)
    graph.add_node("diagnose", diagnose)
    graph.add_node("decide", decide)
    graph.add_node("engineer", engineer)
    graph.add_node("rollback", rollback)
    graph.add_node("gate", gate)
    graph.add_node("escalate", _finish_escalation)
    graph.set_entry_point("evidence")
    graph.add_edge("evidence", "diagnose")
    graph.add_edge("diagnose", "decide")
    graph.add_conditional_edges("decide", _route_after_decision, {"engineer": "engineer", "rollback": "rollback", "finish": "escalate"})
    graph.add_edge("engineer", "gate")
    graph.add_edge("rollback", "gate")
    graph.add_edge("gate", END)
    graph.add_edge("escalate", END)
    return graph.compile()


async def analyze_incident(incident: dict[str, Any]) -> dict[str, Any]:
    return await compile_workflow().ainvoke({"incident": incident})
