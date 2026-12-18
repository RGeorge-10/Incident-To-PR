#!/usr/bin/env python3
"""Record what the configured model provider reports about its own limits (docs/PLAN.md, M8 task 1).

    uv run python scripts/tasks.py probe

Makes two tiny requests and one model lookup, then writes `docs/provider-limits.md` from the
response headers and bodies. Nothing is assumed: a value the provider did not send is written as
"not reported". It never probes by exhausting a quota, and it never prints the key.
Only Anthropic is supported so far; other providers are listed as not probed.
"""
from __future__ import annotations

import sys
from datetime import UTC, datetime

import httpx
from reset import ROOT, env_file

API = "https://api.anthropic.com"


def probe_anthropic(client: httpx.Client, model: str) -> dict:
    """Two minimal messages and the model's own description."""
    body = {"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "Reply with: ok"}]}
    responses = [client.post("/v1/messages", json=body) for _ in range(2)]
    last = responses[-1]
    headers = {name: value for name, value in sorted(last.headers.items())
               if name.startswith("anthropic-ratelimit") or name == "retry-after"}
    described = client.get(f"/v1/models/{model}")
    return {"statuses": [response.status_code for response in responses], "headers": headers,
            "usage": last.json().get("usage") if last.status_code == 200 else None,
            "model": described.json() if described.status_code == 200 else {"status": described.status_code}}


def report(model: str, result: dict) -> str:
    lines = ["# Provider limits", "",
             (f"Probed {datetime.now(UTC).date().isoformat()} by `scripts/probe_providers.py` with two requests of 8 output tokens each. "
             "Values are copied from the provider's responses; nothing here is assumed."), "",
             f"## Anthropic, `{model}`", "", f"- HTTP status of the two requests: {result['statuses']}",
             f"- Token usage of one probe request: `{result['usage']}`", "", "| Response header | Value |", "|---|---|"]
    lines += [f"| `{name}` | `{value}` |" for name, value in result["headers"].items()] or ["| (no rate-limit headers) | not reported |"]
    lines += ["", "What the provider's model endpoint returns for this model:", "",
              *[f"- `{key}`: `{value}`" for key, value in result["model"].items()], "",
              "Structured output: see `capabilities` above for what the provider reports. The application does not use it yet: it asks for JSON in the prompt and parses it (M6 task 4).", "",
              "## Other providers", "", "None is configured, so none was probed. The open-weight comparison arm (D-107) needs keys first.", ""]
    return "\n".join(lines)


def main() -> int:
    settings = env_file()
    model, key = settings.get("LLM_MODEL", ""), settings.get("LLM_API_KEY", "")
    if not model.startswith("anthropic/") or not key:
        raise SystemExit("Set LLM_MODEL=anthropic/<model> and LLM_API_KEY in .env first")
    model = model.split("/", 1)[1]
    with httpx.Client(base_url=API, timeout=60, headers={"x-api-key": key, "anthropic-version": "2023-06-01"}) as client:
        result = probe_anthropic(client, model)
    (ROOT / "docs" / "provider-limits.md").write_text(report(model, result), encoding="utf-8")
    print(f"Wrote docs/provider-limits.md for {model}: statuses {result['statuses']}, {len(result['headers'])} rate-limit headers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
