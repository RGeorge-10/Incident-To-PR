"""Objectives from the journey prober: the file, the verifier, and the prober itself (M3)."""
from __future__ import annotations

import copy
import importlib.util
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
import yaml
from app.integrations import slo
from app.integrations.slo import SloFileError, breach_queries, load_slo
from simulator.main import world

from .conftest import age_world, analyze, backdate_merge, inject_fault, sim_post

REVIEW = {"decision": "approve_pr", "reviewer": "tester"}
PROBER = Path(__file__).resolve().parents[2] / "lab" / "kubernetes" / "prober" / "prober.py"


def merged_fix(api, service: str = "shippingservice") -> str:
    """A capacity fault fixed by a merged pull request, old enough for the window to have passed."""
    inject_fault(service, "capacity")
    iid = analyze(api, service)["id"]
    api.post(f"/api/v1/incidents/{iid}/review", json=REVIEW)
    api.post(f"/api/v1/incidents/{iid}/open-pr")
    sim_post("/sim/pulls/1/merge")
    api.post(f"/api/v1/incidents/{iid}/refresh")
    age_world(600)
    backdate_merge(iid, 200)
    return iid


def test_recovery_is_verified_when_pods_are_healthy_and_the_objective_holds(api):
    result = api.post(f"/api/v1/incidents/{merged_fix(api)}/verify").json()
    assert result["status"] == "verified"
    assert result["verification"]["slo"]["measured"] is True and result["verification"]["slo"]["holds"] is True


def test_healthy_pods_are_not_enough_when_the_user_journey_still_fails(api):
    """Masking: replicas are available again, but shoppers still cannot get a shipping quote."""
    iid = merged_fix(api)
    with world.lock:
        world.slo_breaches.add("shippingservice")
    result = api.post(f"/api/v1/incidents/{iid}/verify").json()
    assert result["status"] == "merged_waiting_verification"
    assert result["verification"]["slo"] == {**result["verification"]["slo"], "holds": False, "failed_probes": 3.0}
    assert all(window["stable"] for window in result["verification"]["prometheus_windows"].values())


def test_the_objective_queries_follow_the_file(monkeypatch):
    rules = copy.deepcopy(slo.SLO)
    rules.update(window_seconds=60, min_bad_probes=3, latency_seconds=0.5, latency_overrides={"checkoutservice": 2})
    monkeypatch.setattr(slo, "SLO", rules)
    queries = breach_queries()
    assert queries["journey_failures"] == "sum by (service) (increase(journey_failures_total[60s])) > 2.5"
    assert 'journey_duration_seconds{service!~"checkoutservice"} > 0.5' in queries["journey_slow"]
    assert 'journey_duration_seconds{service="checkoutservice"} > 2' in queries["journey_slow"]


@pytest.mark.parametrize("mutate", [
    lambda s: s.pop("window_seconds"), lambda s: s.update(min_bad_probes=0), lambda s: s.update(probe_interval_seconds="10"),
    lambda s: s.update(latency_seconds=-1), lambda s: s.update(latency_overrides={"frontend": "slow"}),
    lambda s: s.update(latency_overrides=["frontend"]),
])
def test_a_malformed_objectives_file_stops_the_load(tmp_path, mutate):
    rules = copy.deepcopy(slo.SLO)
    mutate(rules)
    target = tmp_path / "slo.yaml"
    target.write_text(yaml.safe_dump(rules), encoding="utf-8")
    with pytest.raises(SloFileError):
        load_slo(target)
    with pytest.raises(SloFileError):
        load_slo(tmp_path / "absent.yaml")


class Shop(BaseHTTPRequestHandler):
    """A stand-in storefront: every page works except checkout."""

    def _answer(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(length)
        self.send_response(500 if self.path == "/cart/checkout" else 200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"ok")

    do_GET = do_POST = _answer

    def log_message(self, *_: object) -> None:
        return


def test_the_prober_reports_each_journey_and_marks_the_failing_one(monkeypatch):
    server = HTTPServer(("127.0.0.1", 0), Shop)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    spec = importlib.util.spec_from_file_location("prober", PROBER)
    assert spec and spec.loader
    prober = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prober)
    monkeypatch.setattr(prober, "FRONTEND", f"http://127.0.0.1:{server.server_port}")
    prober.probe_once()
    prober.probe_once()
    server.shutdown()
    text = prober.render()
    assert 'journey_up{journey="home",service="frontend"} 1' in text
    assert 'journey_up{journey="currency",service="currencyservice"} 1' in text
    assert 'journey_up{journey="checkout",service="checkoutservice"} 0' in text
    assert 'journey_failures_total{journey="checkout",service="checkoutservice"} 2' in text
    assert 'journey_probes_total{journey="cart",service="cartservice"} 2' in text
    assert 'journey_failures_total{journey="cart",service="cartservice"} 0' in text
