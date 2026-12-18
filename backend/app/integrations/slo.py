"""Service-level objectives measured by the journey prober (docs/PLAN.md, M3).

`config/slo.yaml` holds the thresholds. This module turns them into Prometheus queries for the
monitor (which services are in breach now) and for the verifier (did a service stay inside its
objective for the whole window). Without prober metrics nothing is in breach and the verifier
records that the objective was not measured.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import httpx
import yaml

from .telemetry import prometheus_url

SLO_FILE = Path(__file__).resolve().parents[3] / "config" / "slo.yaml"


class SloFileError(RuntimeError):
    """The objectives file is missing or malformed; the application must not start."""


def load_slo(path: Path = SLO_FILE) -> dict[str, Any]:
    """Read and check the objectives. Any surprise is an error, never a default."""
    try:
        slo = yaml.safe_load(path.read_text(encoding="utf-8"))
        valid = (all(type(slo[key]) is int and slo[key] > 0 for key in ("probe_interval_seconds", "window_seconds", "min_bad_probes"))
                 and type(slo["latency_seconds"]) in {int, float} and slo["latency_seconds"] > 0
                 and all(isinstance(name, str) and type(bound) in {int, float} and bound > 0
                         for name, bound in slo["latency_overrides"].items()))
    except (OSError, yaml.YAMLError, KeyError, TypeError, AttributeError) as exc:
        raise SloFileError(f"Objectives file {path} is missing or malformed") from exc
    if not valid:
        raise SloFileError(f"Objectives file {path} is missing or malformed")
    return slo


SLO = load_slo()


def _slow(selector: str, bound: float, seconds: int) -> str:
    """Count of probes in the window that were slower than the bound, per service."""
    return (f"sum by (service) (count_over_time((journey_duration_seconds{{{selector}}} > {bound})"
            f"[{seconds}s:{SLO['probe_interval_seconds']}s]))")


def breach_queries() -> dict[str, str]:
    """Queries that return one row per service currently in breach."""
    seconds, floor = SLO["window_seconds"], SLO["min_bad_probes"] - 0.5
    overrides = SLO["latency_overrides"]
    others = "|".join(sorted(overrides)) or "none"
    slow = [_slow(f'service!~"{others}"', SLO["latency_seconds"], seconds),
            *[_slow(f'service="{name}"', bound, seconds) for name, bound in sorted(overrides.items())]]
    return {"journey_failures": f"sum by (service) (increase(journey_failures_total[{seconds}s])) > {floor}",
            "journey_slow": " or ".join(f"({query} > {floor})" for query in slow)}


async def _value(http: httpx.AsyncClient, query: str) -> float | None:
    response = await http.get(f"{prometheus_url()}/api/v1/query", params={"query": query})
    response.raise_for_status()
    rows = response.json().get("data", {}).get("result", [])
    return float(rows[0]["value"][1]) if rows else None


async def slo_window(service: str, minutes: int) -> dict[str, Any]:
    """Whether the service's journey stayed inside its objective for the last `minutes`."""
    if not prometheus_url():
        return {"measured": False, "reason": "Prometheus is not configured"}
    bound = SLO["latency_overrides"].get(service, SLO["latency_seconds"])
    selector, seconds = f'service="{service}"', minutes * 60
    try:
        async with httpx.AsyncClient(timeout=12) as http:
            failures = await _value(http, f"sum(increase(journey_failures_total{{{selector}}}[{seconds}s]))")
            if failures is None:
                return {"measured": False, "reason": "No journey probes this service"}
            slow = await _value(http, f"sum(count_over_time((journey_duration_seconds{{{selector}}} > {bound})"
                                      f"[{seconds}s:{SLO['probe_interval_seconds']}s]))") or 0.0
    except Exception as exc:  # noqa: BLE001 - an unreadable objective is reported and blocks verification (fail closed)
        return {"measured": True, "holds": False, "reason": f"objective query failed: {type(exc).__name__}"}
    floor = SLO["min_bad_probes"] - 0.5
    return {"measured": True, "holds": failures <= floor and slow <= floor, "failed_probes": round(failures, 2),
            "slow_probes": slow, "latency_bound_seconds": bound, "window_minutes": minutes}
