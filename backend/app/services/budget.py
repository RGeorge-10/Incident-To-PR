"""Spend caps, a local quota tracker and the kill switch (docs/PLAN.md, M8).

Every model call is recorded with the token counts the provider reported. Before a call the
workflow asks this module whether the incident or the day is over its cap, whether the model is
over its configured per-minute quota, and whether the kill switch is on. All three fail closed:
the answer is a reason to stop, never a silent continue. Caps are never raised by code.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import litellm
from litellm import completion_cost

from ..config import settings
from ..database import (
    get_global_setting,
    model_usage_totals,
    record_model_usage,
    set_global_setting,
)

KILL_SWITCH = "kill_switch"
litellm.suppress_debug_info = True  # an unpriced model would otherwise print a provider list on every call


def kill_switch_on() -> bool:
    """True while an operator has stopped all analysis and pull-request creation."""
    return get_global_setting(KILL_SWITCH, "false") == "true"


def set_kill_switch(on: bool) -> None:
    set_global_setting(KILL_SWITCH, "true" if on else "false")


def _start_of_day() -> str:
    return datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0).isoformat()


def budget_block(incident_id: str) -> str | None:
    """Why no further model call may be made for this incident, or None."""
    incident = model_usage_totals(incident_id=incident_id)["tokens"]
    if incident >= settings.max_tokens_per_incident:
        return f"This incident has used {incident} tokens; the cap is {settings.max_tokens_per_incident} per incident"
    today = model_usage_totals(since=_start_of_day())["tokens"]
    if today >= settings.max_tokens_per_day:
        return f"Today's analyses have used {today} tokens; the cap is {settings.max_tokens_per_day} per day"
    return None


def quota_block(model: str) -> str | None:
    """Why this model is over its configured per-minute quota, or None. Zero means not limited."""
    minute = model_usage_totals(model=model, since=(datetime.now(UTC) - timedelta(seconds=60)).isoformat())
    if settings.llm_requests_per_minute and minute["requests"] >= settings.llm_requests_per_minute:
        return f"{model} reached {settings.llm_requests_per_minute} requests in the last minute"
    if settings.llm_tokens_per_minute and minute["tokens"] >= settings.llm_tokens_per_minute:
        return f"{model} reached {settings.llm_tokens_per_minute} tokens in the last minute"
    return None


def record(incident_id: str, stage: str, model: str, result: Any) -> None:
    """Store what the provider says one call used. Cost is recorded only when it can be computed."""
    usage = getattr(result, "usage", None)
    prompt = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion = int(getattr(usage, "completion_tokens", 0) or 0)
    try:
        cost: float | None = float(completion_cost(completion_response=result))
    except Exception:  # noqa: BLE001 - an unknown model has no price list entry; the cost stays unknown
        cost = None
    record_model_usage(incident_id, stage, model, prompt, completion, cost)


def summary() -> dict[str, Any]:
    """Usage against the caps, for the dashboard and the API."""
    today = model_usage_totals(since=_start_of_day())
    return {"kill_switch": kill_switch_on(), "tokens_today": today["tokens"], "requests_today": today["requests"],
            "cost_usd_today": today["cost_usd"], "max_tokens_per_day": settings.max_tokens_per_day,
            "max_tokens_per_incident": settings.max_tokens_per_incident,
            "requests_per_minute": settings.llm_requests_per_minute, "tokens_per_minute": settings.llm_tokens_per_minute}
