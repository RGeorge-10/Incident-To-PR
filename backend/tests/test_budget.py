"""Spend caps, quota exhaustion and the kill switch (M8)."""
from __future__ import annotations

import asyncio
import time

import httpx
import pytest
from app import database
from app.services import budget, workflow
from litellm import RateLimitError

from .conftest import analyze, inject_fault, wait_for

REVIEW = {"decision": "approve_pr", "reviewer": "tester"}


def test_every_model_call_is_recorded_with_its_tokens(api):
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    used = database.model_usage_totals(incident_id=incident["id"])
    assert used["requests"] == 3 and used["tokens"] > 0
    operations = api.get("/api/v1/operations").json()
    assert operations["tokens_today"] == used["tokens"] and operations["kill_switch"] is False
    assert operations["max_tokens_per_incident"] == 300000 and operations["max_tokens_per_day"] == 3000000


@pytest.mark.parametrize("cap", ["max_tokens_per_incident", "max_tokens_per_day"])
def test_a_budget_breach_halts_the_analysis_before_the_next_model_call(api, override, cap):
    inject_fault("shippingservice", "capacity")
    override(**{cap: 1})
    database.record_model_usage("another-incident", "diagnoser", "m", 5, 5, None)
    created = api.post("/api/v1/incidents", json={"service": "shippingservice", "summary": "down"}).json()
    database.record_model_usage(created["id"], "diagnoser", "m", 5, 5, None)
    api.post(f"/api/v1/incidents/{created['id']}/analyze")
    incident = wait_for(api, created["id"])
    assert incident["status"] == "failed" and "cap is 1" in incident["failure"]
    assert incident.get("proposal") is None
    assert database.model_usage_totals(incident_id=created["id"])["requests"] == 1, "no model call was made after the breach"
    assert any(event["event_type"] == "budget.exceeded" for event in incident["events"])


def _rate_limited(**kwargs):
    raise RateLimitError("rate limited", llm_provider="test", model=kwargs["model"],
                         response=httpx.Response(429, request=httpx.Request("POST", "http://provider.test")))


def test_a_rate_limited_provider_with_no_fallback_escalates_to_a_human(api, monkeypatch):
    async def fake(**kwargs):
        _rate_limited(**kwargs)
    monkeypatch.setattr(workflow, "acompletion", fake)
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "escalated" and "rate limited" in incident["failure"]
    assert incident["escalation"]["by"] == "quota-tracker" and incident.get("proposal") is None


def test_a_rate_limited_provider_falls_back_to_the_next_one(api, monkeypatch, override):
    real, seen = workflow.acompletion, []

    async def fake(**kwargs):
        seen.append(kwargs["model"])
        if kwargs["model"] == "openai/sim-stub":
            _rate_limited(**kwargs)
        return await real(**{**kwargs, "model": "openai/sim-stub"})
    monkeypatch.setattr(workflow, "acompletion", fake)
    override(llm_fallback_model="openai/second-provider")
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "awaiting_review"
    assert seen[:2] == ["openai/sim-stub", "openai/second-provider"]


def test_the_local_quota_tracker_stops_calls_before_the_provider_refuses(api, override):
    override(llm_requests_per_minute=2)
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "escalated" and "2 requests in the last minute" in incident["failure"]
    assert database.model_usage_totals(incident_id=incident["id"])["requests"] == 2


def test_the_token_quota_is_tracked_per_model(override):
    override(llm_tokens_per_minute=10)
    database.record_model_usage("i", "diagnoser", "model-a", 6, 6, 0.01)
    assert "10 tokens in the last minute" in budget.quota_block("model-a")
    assert budget.quota_block("model-b") is None
    assert budget.summary()["cost_usd_today"] == 0.01


def test_the_kill_switch_refuses_new_analysis_and_pull_requests(api):
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert api.post(f"/api/v1/incidents/{incident['id']}/review", json=REVIEW).status_code == 200
    assert api.put("/api/v1/operations/kill-switch", json={"on": True}).json()["kill_switch"] is True
    refused = api.post(f"/api/v1/incidents/{incident['id']}/open-pr")
    assert refused.status_code == 409 and "kill switch" in refused.json()["detail"]
    other = api.post("/api/v1/incidents", json={"service": "frontend", "summary": "down"}).json()
    assert api.post(f"/api/v1/incidents/{other['id']}/analyze").status_code == 409
    assert api.put("/api/v1/operations/kill-switch", json={"on": False}).json()["kill_switch"] is False
    assert api.post(f"/api/v1/incidents/{incident['id']}/open-pr").status_code == 200


def test_the_kill_switch_stops_a_running_analysis_within_five_seconds(api, monkeypatch):
    async def slow(**kwargs):
        await asyncio.sleep(60)
    monkeypatch.setattr(workflow, "acompletion", slow)
    inject_fault("shippingservice", "capacity")
    created = api.post("/api/v1/incidents", json={"service": "shippingservice", "summary": "down"}).json()
    assert api.post(f"/api/v1/incidents/{created['id']}/analyze").status_code == 202
    time.sleep(0.5)
    started = time.monotonic()
    assert api.put("/api/v1/operations/kill-switch", json={"on": True}).json()["stopped_analyses"] == 1
    incident = wait_for(api, created["id"], timeout=5)
    assert time.monotonic() - started < 5
    assert incident["status"] == "open" and incident.get("proposal") is None
    assert any(event["event_type"] == "analysis.stopped_by_kill_switch" for event in incident["events"])


def test_the_kill_switch_stops_an_analysis_at_its_next_model_call(api, monkeypatch):
    real = workflow.acompletion

    async def flip_then_answer(**kwargs):
        budget.set_kill_switch(True)
        return await real(**kwargs)
    monkeypatch.setattr(workflow, "acompletion", flip_then_answer)
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "open" and "kill switch" in incident["failure"]
    assert database.model_usage_totals(incident_id=incident["id"])["requests"] == 1
