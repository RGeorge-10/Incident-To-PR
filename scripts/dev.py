#!/usr/bin/env python3
"""Run the API and dashboard on this machine against the real kind lab.

The cross-platform equivalent of `scripts/dev.ps1`. Run `scripts/observer-kubeconfig.ps1` and
`scripts/port-forward.ps1` first; settings come from `.env`, with the lab's loopback addresses on top.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAB = {
    "KUBECONFIG": str(ROOT / ".local" / "observer-kubeconfig.json"), "K8S_CONTEXT": "incident-to-pr-observer",
    "PROMETHEUS_URL": "http://127.0.0.1:9090", "LOKI_URL": "http://127.0.0.1:3100",
    "ARGOCD_URL": "https://127.0.0.1:8081", "ARGOCD_VERIFY_TLS": "false",
    "DATABASE_PATH": str(ROOT / "data" / "real-lab.sqlite3"),
    "FRONTEND_ORIGIN": "http://127.0.0.1:3000", "APP_PUBLIC_URL": "http://127.0.0.1:3000",
    "API_PROXY_TARGET": "http://127.0.0.1:8000", "NEXT_TELEMETRY_DISABLED": "1", "NO_PROXY": "127.0.0.1,localhost",
}


def environment() -> dict[str, str]:
    """The process environment, then `.env`, then the lab addresses."""
    env = dict(os.environ)
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            env.setdefault(key.strip(), value.strip())
    return {**env, **LAB}


def main() -> int:
    env, frontend = environment(), ROOT / "frontend"
    npm = "npm.cmd" if os.name == "nt" else "npm"
    subprocess.run([npm, "run", "build"], cwd=frontend, env=env, check=True)
    processes = [
        subprocess.Popen([sys.executable, "-m", "uvicorn", "--app-dir", str(ROOT / "backend"), "--host", "127.0.0.1",
                          "--port", "8000", "app.main:app"], env=env, cwd=ROOT),
        subprocess.Popen([npm, "run", "start", "--", "--hostname", "127.0.0.1", "--port", "3000"], env=env, cwd=frontend),
    ]
    print("Dashboard: http://127.0.0.1:3000 (real lab; Ctrl+C stops it)", flush=True)
    try:
        while all(process.poll() is None for process in processes):
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    for process in processes:
        if process.poll() is None:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True, check=False)
            else:
                process.terminate()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
