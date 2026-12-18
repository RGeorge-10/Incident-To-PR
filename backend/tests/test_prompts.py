"""Versioned prompts and the single repair retry for malformed model output (M6 tasks 3 and 4)."""
from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest
from app import database
from app.services import workflow
from app.services.prompts import PROMPT_DIR, load_prompt

from .conftest import analyze, inject_fault

RELEASED = {
    "code_engineer_v1": "ddf518501d9283693999d3a393e7d13f54cafd7aa6d0b47553f0b4c27c5ca59e",
    "decider_v1": "507b3cfb669f040ebca40eb28f4eed024e880baeba5a8076d526e6c4c9f29f19",
    "diagnoser_v1": "3104c3ff2040b120acf9173c976dc14c6826eb695a360678b49d1aa8424033fa",
    "infra_constraints_v1": "47e72370470925a7d605484503d0a7d3cb2c28fbfe38b81b8948a75f28ada1bf",
    "infra_engineer_v1": "998d9de8b2b2de73e1ecf5961f48b60326e3f9e4925a47d7dd93ccffd5eb133e",
}


def test_the_newest_version_of_a_prompt_is_loaded_with_its_label(tmp_path):
    for number in (1, 2, 10):
        (tmp_path / f"decider_v{number}.txt").write_text(f"text {number}\n", encoding="utf-8")
    (tmp_path / "decider_v11.txt.bak").write_text("ignored", encoding="utf-8")
    prompt = load_prompt("decider", tmp_path)
    assert prompt == "text 10" and prompt.version == "decider_v10"


def test_a_missing_prompt_stops_the_load(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_prompt("decider", tmp_path)


@pytest.mark.parametrize("name", sorted(RELEASED))
def test_released_prompts_are_never_edited_in_place(name):
    """Change a prompt by adding the next version and a CHANGELOG line, not by editing this one."""
    text = (PROMPT_DIR / f"{name}.txt").read_bytes().replace(b"\r\n", b"\n")
    assert hashlib.sha256(text).hexdigest() == RELEASED[name]


def test_every_model_call_records_its_prompt_version(api):
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    versions = [event["details"]["prompt_version"] for event in incident["events"] if event["event_type"] == "llm.request"]
    assert versions == ["diagnoser_v1", "decider_v1", "infra_engineer_v1"]


def reply(content: str) -> SimpleNamespace:
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=5, model_dump=lambda: {"total_tokens": 15})
    return SimpleNamespace(id="r", model="openai/sim-stub", usage=usage,
                           choices=[SimpleNamespace(finish_reason="stop", message=SimpleNamespace(content=content))])


def test_a_malformed_reply_gets_one_repair_request_and_then_succeeds(api, monkeypatch):
    real, calls = workflow.acompletion, []

    async def fake(**kwargs):
        calls.append(kwargs["messages"])
        if len(calls) == 1:
            return reply("Sure! Here is my analysis: the service is down.")
        return await real(**{**kwargs, "messages": kwargs["messages"][:2]})
    monkeypatch.setattr(workflow, "acompletion", fake)
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "awaiting_review"
    assert calls[1][-1]["content"] == workflow.REPAIR_REQUEST and calls[1][-2]["role"] == "assistant"
    assert any(event["event_type"] == "llm.repair_requested" for event in incident["events"])
    assert database.model_usage_totals(incident_id=incident["id"])["requests"] == 4


@pytest.mark.parametrize("bad", ["still not json", "[1, 2, 3]", "{broken"])
def test_a_reply_that_is_still_malformed_after_one_repair_fails_closed(api, monkeypatch, bad):
    calls = []

    async def fake(**kwargs):
        calls.append(1)
        return reply(bad)
    monkeypatch.setattr(workflow, "acompletion", fake)
    inject_fault("shippingservice", "capacity")
    incident = analyze(api, "shippingservice")
    assert incident["status"] == "failed" and "not valid JSON" in incident["failure"]
    assert len(calls) == 2 and incident.get("proposal") is None
