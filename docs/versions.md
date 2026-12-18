# Versions

Recorded from the installed tools and the lock files, not from memory. Anything not checked is marked `UNVERIFIED`.

## Development machine (16–17 Dec 2026, Windows 11)

| Tool | Version | How it was read |
|---|---|---|
| uv | 0.13.0 | `uv --version` |
| Python (used by every task) | 3.11.17 | `uv run --no-project --python 3.11 python --version` |
| Node.js / npm | 24.14.1 / 11.21.0 | `node --version`, `npm --version` |
| Git | 2.51.1.windows.1 | `git --version` |
| Docker Engine (client and server) | 29.7.2 | `docker version` |
| Docker memory / CPUs | 8.16 GB / 16 | `docker info` |
| kind | 0.33.0 | `.tools\bin\kind.exe version` (project-local) |
| Helm | 4.3.1 | `.tools\bin\helm.exe version --short` (project-local) |
| kubectl (client) | 1.36.1 | Docker Desktop's bundled `kubectl version --client` |
| PowerShell | 7.6.11 | `.tools\pwsh\pwsh.exe` (project-local); the system has Windows PowerShell 5.1 |
| kind node image | `kindest/node:v1.37.0`, pinned by digest | `lab/kind-config.yaml`, `lab/kind-sandbox.yaml` |

kubectl 1.36.1 is one minor version behind the 1.37.0 node image, which is inside Kubernetes' supported client skew. The README's pinned kubectl is 1.37.0.

## Backend (from `backend/requirements-lock.txt`)

| Package | Version |
|---|---|
| fastapi | 0.162.5 |
| uvicorn | 0.54.0 |
| httpx | 0.28.1 |
| pydantic | 2.14.3 |
| langgraph | 1.2.20 |
| litellm | 1.109.1 |
| kubernetes | 34.1.0 |
| cryptography | 50.0.2 |
| PyYAML | 6.0.3 |
| pytest / pytest-asyncio | 9.2.0 / 1.5.0 (resolved from `requirements-dev.txt`, which is not locked) |
| hypothesis / pytest-cov / coverage | 6.177.1 / 7.1.0 / 7.18.0 (resolved 18 Dec 2026, not locked) |

## Dashboard (from `npm ls`)

| Package | Version |
|---|---|
| next | 16.4.6 |
| react | 19.3.1 |
| typescript | 5.9.3 |
| eslint / eslint-config-next | 9.39.5 / 16.5.2 |

## Quality tools

| Tool | Version | Pinned in |
|---|---|---|
| ruff | 0.17.7 | `.pre-commit-config.yaml` and `scripts/tasks.py` |
| mypy | 2.5.0 | not pinned (resolved by uv) |
| pre-commit | 4.7.0 | not pinned (run with `uvx pre-commit`) |
| gitleaks | 8.30.1 | `.pre-commit-config.yaml` |
| prettier | 3.10.3 | `.pre-commit-config.yaml` and `scripts/tasks.py` |
| astral-sh/setup-uv | v10.4.2 | `.github/workflows/ci.yml` |
| Playwright (smoke test) | `UNVERIFIED`: installed ad hoc with `npm install --no-save playwright`, not a project dependency |

## Lab components

Chart and application versions are pinned in `scripts/lab-up.ps1` and listed in the README. `lab-up.ps1` installed them on this machine on 17 Dec 2026 (raw output: `docs/evidence/M1/lab-up.txt`): Online Boutique v0.10.7, Prometheus chart 29.47.2, kube-state-metrics 9.0.1, Loki 7.6.0, Alloy 1.15.0, Grafana 10.5.15, Argo CD v3.6.1. With the full lab running, the kind node used 2.9 to 3.7 GiB of the 7.6 GiB Docker reports (`docker stats`).

## Models

Called on 17 Dec 2026 through LiteLLM 1.109.1 with the owner's key: `anthropic/claude-haiku-5-5` and `anthropic/claude-sonnet-5-5`. Both identifiers were accepted by the provider. Usage is in `results/real-lab-2026-12-17.md`. The caps in D-117 are confirmed (D-128) but not yet enforced in code (M8).
