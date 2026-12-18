# Incident-to-PR

> **Status (17 Dec 2026):** On one machine, a real kind cluster runs Online Boutique deployed by Argo CD from a fork, and the application (run from the host with a fine-grained GitHub token and a Claude model) detected a real fault and proposed the correct fix. **No fix has yet been merged or verified on the real cluster**, so no repair result is claimed. The numbers are a small sample: one fault type, one machine. The GitHub App sign-in path and the in-cluster connected profile have not been exercised. The API's Kubernetes observer is namespace-scoped and has no workload-write or Secret-read permissions (checked with `kubectl auth can-i`). Several research-plan exit criteria for Phases 1–9 are **not** met (see the phase audit below); [`docs/STATUS.md`](docs/STATUS.md) tracks the current plan.

> **Update (18 Dec 2026, later):** Typed infrastructure actions and policy v3 (M2), token caps and a kill switch (M8), rollback proposals and escalation briefings (M7), versioned prompts (M6, part) and a journey prober with SLO-based detection and verification (M3, part) are merged. On the real cluster, a fault deployed by Argo CD was detected 61 s later by both the replica signal and the prober, and the model's typed action passed the new gate 30 s after that. Still open: no incident has reached `verified` on real components, because the fork has no CI for manifest changes. [`docs/STATUS.md`](docs/STATUS.md) has the detail.

> **Update (18 Dec 2026):** The first fix pull request on the real fork was opened by the application, merged by a person's stand-in (a test harness, never the application) and deployed by Argo CD; `currencyservice` came back. The incident is **not** marked verified: the fork ran no CI on that pull request and the verifier refuses to pass without CI results. One earlier run was escalated instead of fixed. See the section "First merged fix" in [`results/real-lab-2026-12-17.md`](results/real-lab-2026-12-17.md).

> **Update (17 Dec 2026):** First results on real components: a kind cluster, Argo CD deploying from a fork of Online Boutique, and a Claude model. The monitor detected a service scaled to zero 50 seconds after the fault commit, and the analysis proposed the correct one-line fix in 4 of 5 runs (`claude-haiku-5-5`) and 5 of 5 (`claude-sonnet-5-5`). No fix has been merged or verified on the real cluster yet. One fault, one machine: see [`results/real-lab-2026-12-17.md`](results/real-lab-2026-12-17.md) and [`docs/STATUS.md`](docs/STATUS.md).

> **Update (16 Dec 2026):** A regression from the connected-profile change is fixed: proposals keep their target branch (opening a PR works again), saving connection settings no longer fails, and the simulator reports the Argo CD source and sync time that verification requires. CI is green, and the simulation lab was run end to end from report to verified recovery, both as local processes and as the two Docker images run directly with the sandbox configuration. The `kind` scripts themselves, and the connected profile's GitHub App sign-in, real model and real Argo CD paths, were not exercised in this revision.

This README describes both the implemented system and the remaining setup needed for a cloneable live run. The application never merges a PR and never writes to Kubernetes. It proposes; the policy gate decides; human review and repository branch protection control merge; Argo CD reconciles only after merge.

## Ways to run it

| Profile | What it uses | Start with |
|---|---|---|
| Simulation on the host | Local processes, synthetic telemetry, in-memory GitHub/Argo CD, stub or real model. No cluster or credentials. | [`python scripts/sim.py`](#run-the-simulator-directly-on-the-host) |
| Portable Kubernetes sandbox | The same simulation as workloads in a dedicated `kind` cluster. | [`scripts/k8s-sandbox-up.ps1`](#portable-kubernetes-sandbox) |
| Real lab from the host | API and dashboard as local processes against the real kind lab: real Prometheus, Loki, Argo CD and model, GitHub through a fine-grained `GITHUB_TOKEN` in `.env` (Contents and Pull requests read/write on the fork). No GitHub App needed on loopback. | `scripts/lab-up.ps1`, `scripts/observer-kubeconfig.ps1`, `scripts/port-forward.ps1`, then `uv run python scripts/tasks.py dev` |
| Connected Kubernetes profile | API and dashboard inside the real lab cluster; real GitHub App, model provider, Prometheus, Loki and Argo CD. | [`scripts/k8s-connected-up.ps1`](#run-the-connected-kubernetes-profile) |
| Local processes against the lab cluster | API and dashboard on the host, port-forwarded to the lab cluster. | [`scripts/dev.ps1`](#run-it-on-this-machine-or-a-fresh-clone) |

**If you cannot run the PowerShell scripts** (they need PowerShell 7.6+, Docker Desktop, `kind`, `kubectl`, and for `lab-up.ps1` also Helm), use the first row. `scripts/sim.py` needs only Python 3.11+ and Node.js 22+, runs on Windows, macOS and Linux, and exercises the same workflow and dashboard as the sandbox. Only the connected profile, which talks to a real cluster and real GitHub, has no script-free equivalent.

**Plan and status:** [`docs/PLAN.md`](docs/PLAN.md) is the current build plan, [`docs/STATUS.md`](docs/STATUS.md) records what is verified, and [`docs/decision-log.md`](docs/decision-log.md) records every change to the plan. The original research plan is archived in [`docs/archive/research-plan-v1.md`](docs/archive/research-plan-v1.md).

Related documents: [`docs/DEMO.md`](docs/DEMO.md) (walkthrough), [`lab/README.md`](lab/README.md) (lab directory), [`results/partial-results.md`](results/partial-results.md) (latest generated report).

## Portable Kubernetes sandbox

The portable profile runs the web UI, API, and simulation services as Kubernetes workloads in a dedicated local [`kind`](https://kind.sigs.k8s.io/) cluster. Docker Desktop supplies the local container engine that `kind` uses to run its Kubernetes nodes. You do not need to copy a `.env` file, model key, GitHub token, or existing cluster to another PC.

This remains the optional **simulation profile**. It exercises the interface and workflow using synthetic telemetry and the in-cluster GitHub/Argo simulator. It does not exercise a developer's real GitHub repository or run that repository's test suite.

### Prerequisites

- Windows 11 with virtualization enabled and [Docker Desktop installed and running in Linux-container mode](https://docs.docker.com/desktop/setup/install/windows-install/). The install guide describes the supported WSL 2 backend and per-user install.
- PowerShell 7.6+, Docker Engine, `kind`, and `kubectl` on `PATH`. Install `kind` using its [official quick start](https://kind.sigs.k8s.io/docs/user/quick-start) and `kubectl` using the [official Windows instructions](https://kubernetes.io/docs/tasks/tools/install-kubectl-windows/). The expected versions are listed below under **Local components**.
- To keep the tools out of the system `PATH`, put `kind.exe` and `helm.exe` in a `.tools\bin` folder at the repository root. The scripts search it first, and `.tools/` is git-ignored. A portable PowerShell 7 unpacked anywhere (for example `.tools\pwsh`) can run the scripts with `pwsh.exe -File scripts\<name>.ps1`. Set `KUBECONFIG` to a file under the ignored `.local\` folder before running a script if you do not want `kind` to add its context to `~/.kube/config`.
- Internet access for the initial Kubernetes node image and locked Python/npm dependencies.
- Keep enough Docker Desktop resources available for one Kubernetes control-plane node and three application pods; 4 CPU cores and 8 GB memory are a practical starting point.

Verify the tools from PowerShell before starting:

```powershell
docker info
kind version
kubectl version --client
```

`docker info` must show a **Server** section; a Docker CLI version alone is not enough. If it reports that it cannot connect, start Docker Desktop and wait for its engine to become ready.

### Start it

From the repository root, run:

```powershell
.\scripts\k8s-sandbox-up.ps1
```

The script builds the API/simulator and web images, loads them into the `incident-to-pr-sandbox` kind cluster, applies the Kubernetes resources in `lab/kubernetes/sandbox`, waits for all three deployments, and opens a loopback-only port-forward to the UI. Open the URL printed by the script (default `http://127.0.0.1:3000`). If that port is already occupied, use `-LocalPort 3001`.

The incident database is on a persistent volume claim, so stopping and restarting the port-forward keeps sandbox state. Stop only the local UI connection with:

```powershell
.\scripts\k8s-sandbox-stop.ps1
```

The cluster and data remain. To remove the entire isolated cluster and its state, run `kind delete cluster --name incident-to-pr-sandbox`. This does not target the separate `incident-to-pr` research cluster.

### What runs inside the sandbox

- **Web, API, and simulator** run as separate Kubernetes deployments in namespace `incident-to-pr-sandbox`.
- **Telemetry, GitHub, Argo CD, and the default model** are simulated services inside the cluster. No real repository, cluster, or provider credentials are used by default.
- **Manual and automatic workflows** are available: submit an incident or inject one of the synthetic faults; inspect evidence, analysis, policy, approval, pull request, merge, and recovery verification.
- **Optional real model:** open **Simulation lab → Model** and enter a provider model ID and key. This sends synthetic incident text, logs, and source files to the selected provider. The key stays in API process memory and is lost when the API pod restarts.
- **Not included in this profile:** real GitHub PRs or deploying changes to an external Kubernetes cluster. Those remain a separate live configuration that needs a writable fork, credentials, and the target cluster.

To carry this setup to another PC, clone the repository, install the prerequisites above, and run the same PowerShell command. kind runs its Kubernetes nodes in Docker containers, and locally built images are explicitly loaded into that cluster before the manifests are applied. [kind quick start](https://kind.sigs.k8s.io/docs/user/quick-start)

### Run the simulator directly on the host

For development without Kubernetes, install Python 3.11+ and Node.js 22+, then run:

```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r backend\requirements-lock.txt
.\.venv\Scripts\python scripts\sim.py --dev
```

Open `http://127.0.0.1:3000`. This launches the simulator, control-plane API, and dashboard as local processes against the same synthetic integrations. Use `--fresh` only when you intentionally want to clear the local simulation database.

### Use a real LLM in the simulation lab

The lab can take its diagnosis, decision and patch from a real model while telemetry, GitHub and Argo CD stay simulated. Incident text, synthetic logs and synthetic source files are then sent to that provider.

- **In the dashboard (simplest):** *Simulation lab* → **Model** card → enter a LiteLLM model id (for example `anthropic/claude-haiku-5-5`) and your API key → **Use this model**. The key is checked with one small request, kept in the API's memory only (never written to disk or the audit trail), and forgotten when the lab stops. This endpoint exists only when `APP_ENV=simulation`.
- **From `.env`:** set `LLM_MODEL` and `LLM_API_KEY`, then start with `python scripts/sim.py --fresh --real-model`.

Claude models are supported through LiteLLM's `anthropic/` prefix. Sampling temperature is omitted for them automatically (current Claude models reject it); set `LLM_TEMPERATURE` to override for other providers. `LLM_MAX_TOKENS` defaults to 16000 because thinking tokens count against it.

### Run it in the browser with GitHub Codespaces

`.devcontainer/devcontainer.json` installs the dependencies and starts the lab when a codespace is created on this branch; open the forwarded port 3000. This configuration has not been exercised in Codespaces yet.

## Connect the dashboard and external services

The dashboard owns the day-to-day connection setup. The operator starts the app, then each developer signs in with GitHub, authorizes the GitHub App for selected repositories, and saves their model provider and runtime endpoints in **Connections & policy**. GitHub OAuth credentials and the App private key are entered once on the first-run screen before sign-in is available. Secret values are encrypted before storage, are never returned by the API, and are kept with the persistent database.

### One-time GitHub App setup

Create a GitHub App and request **Metadata: read**, **Contents: read/write**, **Pull requests: read/write**, **Checks: read**, and **Commit statuses: read**. The app creates a branch and PR after human approval; it never merges or writes to Kubernetes. Open the dashboard's setup screen and provide the App ID, slug, OAuth client ID/secret, downloaded private key PEM, and the dashboard's public origin. Set the GitHub App OAuth callback URL to `<dashboard-origin>/api/v1/auth/github/callback` and its setup URL to `<dashboard-origin>/api/v1/github/callback`.

On a local loopback deployment, first-run setup is available from localhost without a bootstrap token. A remotely reachable deployment must set the operator-only `DASHBOARD_SETUP_TOKEN` in the API's secret store before initial setup. Remote origins must use HTTPS. The setup screen compares the browser origin with the entered public origin and validates the PEM before saving. After setup, first-run changes lock; do not expose the bootstrap token as a normal user credential.

Each developer signs in, chooses **Connect GitHub**, and installs the App only on repositories they want to grant it access to. The dashboard checks which installations and repositories that signed-in user can access, then scopes API calls to the selected repository. The short-lived OAuth identity token is encrypted in the account's settings and is not returned to the browser. Use GitHub branch protection or rulesets to require CI checks and reviewer approval. Repository workflows execute tests; the dashboard reads check runs and commit statuses on the PR's current head revision and fails closed if results are missing, pending, or failing.

### Per-account provider and runtime settings

In **Connections & policy → Provider and runtime access**, enter:

- A LiteLLM model ID and API key (and optional API base URL). The app makes a short validation request before saving. Analysis sends incident details, selected source context, and relevant telemetry to that provider.
- Prometheus and Loki URLs reachable **from the API container/pod**, not from the developer's browser. In Kubernetes, use service DNS names. The app only queries these integrations for evidence.
- Optional Argo CD URL, application name, and a read-only token. In the connected kind profile, the API instead uses its namespace-limited Kubernetes permission to read the Application. Never supply an Argo CD token with sync or write permissions.
- Optional per-account Alertmanager webhook token. Send it in `X-Alertmanager-Token`; include the signed-in GitHub login in each remote alert's `dashboard_owner` label.

Secrets are encrypted using an AES-GCM key stored next to the SQLite database. Back up and restore the database and `.connection-settings.key` together. If either is lost, stored secrets or GitHub sessions cannot be recovered. For multiple API replicas, mount the same persistent database and key (or replace the local key file with a shared secret manager before scaling replicas). The current SQLite profile is a single-writer local deployment, not a horizontally scaled service.

A setting that has not been saved in the dashboard falls back to the matching environment variable (`LLM_MODEL`, `LLM_API_KEY`, `LLM_API_BASE`, `PROMETHEUS_URL`, `LOKI_URL`, `ARGOCD_URL`, `ARGOCD_APPLICATION`, `ARGOCD_TOKEN`, `ALERTMANAGER_WEBHOOK_TOKEN`). The simulation and connected profiles use this for their defaults. A `GITHUB_TOKEN` is honoured only when dashboard sign-in is not required (local loopback or simulation); signed-in accounts always use the GitHub App.

Runtime settings are scoped to the signed-in account, as are GitHub installations, selected repositories, and incidents. Kubernetes namespace and permissions come from the deployment: this dashboard does not accept arbitrary kubeconfigs or grant cluster access. The connected profile's observer can read workload metadata in the `online-boutique` namespace and read the Online Boutique Argo CD Application; it cannot read secrets or mutate workloads.

## Run the connected Kubernetes profile

The connected profile runs the API and dashboard inside the real local `kind` cluster. It observes Online Boutique, Prometheus, Loki, and Argo CD. GitHub and model-provider connections are configured in the dashboard after the workloads are ready; do not place those credentials in `.env`.

1. Complete the [prerequisites](#prerequisites), then run `scripts/bootstrap.ps1`.
2. Run `scripts/lab-up.ps1` to create/reuse the kind cluster and install Online Boutique, Prometheus, Loki/Alloy, and Argo CD. For this lab, Argo CD's Application source is initialized from the repository options in `.env` when available; private source credentials belong in Argo CD's own repository secret. If no GitOps repository is configured, the dashboard can still connect and analyze, but post-merge Argo CD verification will not be available until the Application is configured.
3. Run `scripts/k8s-connected-up.ps1`. It builds and loads the app images, applies the manifests, checks the observer permissions, and starts a loopback-only port-forward. It does not require GitHub, model, Prometheus, or Argo credentials in `.env`.
4. Open the printed URL. Complete the first-run GitHub App setup. On a remote deployment, the operator must inject `DASHBOARD_SETUP_TOKEN` as a Kubernetes Secret before exposing the service and enter that token only on first-run setup.
5. Sign in with GitHub, choose **Connect GitHub**, install the App on only the repositories you want to grant it access to, then select your code and GitOps repositories in the dashboard.
6. Open **Connections & policy**, enter the model ID/key and any Prometheus, Loki, and Argo CD settings needed by your deployment, then save. The connected kind profile has in-cluster service defaults for Prometheus and Loki and Kubernetes read access for Argo CD; the model and GitHub App must still be configured.
7. Submit an incident and choose **Analyze incident**. The backend gathers live Kubernetes, Prometheus, and Loki evidence, proposes a bounded patch, and runs policy checks. Review and approve before the app opens a PR. GitHub Actions or another CI system runs repository checks; after merge, the app checks CI, Argo CD freshness, and sustained Prometheus health.
8. Automatic monitoring is opt-in under Connections & policy. Stop only the local UI port-forward with `scripts/k8s-connected-stop.ps1`; workloads and the persistent data volume remain in the cluster.

The local kind profile uses persistent storage for both the database and its encryption key. For another PC, clone the repository, install the prerequisites, run the same bootstrap/lab/connected scripts, and enter that developer's own GitHub App or provider settings in the dashboard. To migrate an existing configured instance, move its database and matching `.connection-settings.key` together using a secure channel. Do not commit the key, database, `.env`, PEM, or provider credentials.

## Walkthrough guide and partial results

- [`docs/DEMO.md`](docs/DEMO.md) — a 6–8 minute walkthrough with what to click and say, likely questions, and fallbacks.
- [`results/partial-results.md`](results/partial-results.md) — the latest generated report: decision matrix over 14 synthetic scenarios, automatic detection latency, one verified recovery, one masking case that is correctly not verified, and the policy/guard test counts. The report names the model that produced the decisions; with the stub it validates the pipeline and guards, **not** diagnostic accuracy.

Regenerate it with the lab running:

```bash
python scripts/evaluate.py --with-tests     # full run, about 8 minutes
python scripts/evaluate.py --quick          # decision matrix only
```

## Tests

```bash
.venv/bin/pip install -r backend/requirements-lock.txt -r backend/requirements-dev.txt
cd backend && ../.venv/bin/python -m pytest -q             # 143 tests, about 1 minute
cd frontend && npm ci && npm run typecheck && npm run build
node frontend/e2e/smoke.mjs                                 # browser flow; needs the simulation lab running and Playwright
```

The same checks run through the task runner on any OS: `uv run python scripts/tasks.py test`, `lint` and `typecheck`. Install the commit hooks (secret scan, ruff, mypy, eslint, prettier) once with `uvx pre-commit install`. On Windows the interpreter is `.venv\Scripts\python.exe`. The backend tests start the simulator in-process on a free port; they need no cluster, credentials or network access. Playwright is not a project dependency: install it once from `frontend/` with `npm install --no-save playwright` and `npx playwright install chromium` before running the smoke test.

| Suite | What it covers |
|---|---|
| `tests/test_policy.py` | The policy gate: allowed changes, replica bounds/types, every non-replica field, multi-document and invalid YAML, path traversal, protected paths, credentials in patches, size limits, untrusted service names. |
| `tests/test_actions.py`, `tests/test_policy_v3.py` | Typed infrastructure actions and policy v3: each action inside and outside its bounds, the policy file loader, 47 adversarial change sets, protected paths, and a property test that the gate allows a change only when the changed fields equal the declared ones. |
| `tests/test_github_contract.py` | The read-only Git history methods, on the simulator and (opt-in) on GitHub. |
| `tests/test_budget.py` | Token caps, provider rate limits and fallback, the per-minute quota tracker, and the kill switch (new work refused, a running analysis stopped within 5 seconds). |
| `tests/test_rollback.py` | Rollback as a reviewed pull request, 22 reverts the gate refuses, the escalation briefing, and one revert then escalation after a fix fails verification. |
| `tests/test_prompts.py` | Versioned prompt files, the version recorded on each model call, and the single repair retry for malformed model output. |
| `tests/test_slo.py` | The objectives file, verification blocked while a user journey still fails, and the journey prober against a stand-in storefront. |
| `tests/test_manual_flow.py` | Manual mode end to end through the real API, LangGraph, LiteLLM and GitHub client: infrastructure fault to verified recovery, code fault, escalation, rejection, closed PR, idempotent PR creation, an unhealthy sample inside the window, and an infrastructure patch that masks a code fault (never verified). |
| `tests/test_monitor.py` | Automatic mode: off by default, two-poll debounce, deduplication, one incident per service, recovery notes, automatic analysis stopping at human review, Prometheus outage, open-incident limit. |
| `tests/test_guards.py` | State-machine guards, stale evidence, restart recovery, saving connection settings without echoing secrets, Alertmanager token/dedup/resolved handling, and adversarial model output (contradictory or unknown actions, invented evidence, out-of-scope patches, prompt injection, credential-shaped context, provider outage). |
| `tests/test_github_client.py` | Branch-only pushes, resuming a half-finished attempt, refusing foreign branches and stale base revisions. |
| `frontend/e2e/smoke.mjs` | The dashboard in a real browser: both modes, approval gating, simulated merge, verification, narrow-viewport layout. |

CI (`.github/workflows/ci.yml`) runs lint, type checks, the backend suite and the dashboard build on Ubuntu and Windows for every pull request.

## Phase audit — what "done through Phase 9" does and does not mean

| Phase | State | Gap against the plan's exit criterion |
|---|---|---|
| 0 Project contract | Partial | Scope and action boundary are documented here; no separately versioned contract, owners or threat-model document. |
| 1 Repositories and foundation | Partial | Lockfiles, sample config and CI exist. Branch protection, secret scanning and the separate fork/GitOps repositories are yours to create. |
| 2 Platform and GitOps | Implemented, not re-verified here | Lab scripts are PowerShell + kind; they were not executed in this revision. Deterministic reset and operator stop/pause-sync are not implemented. |
| 3 Fault lab and ground truth | **Not implemented** | No F01–F14 injectors against the real cluster. The simulator's three synthetic faults are test fixtures, not the fault lab. |
| 4 Evaluator and preregistration | **Not implemented** | No hidden tests, mutation testing or preregistration. |
| 5 Data model, API, UI, audit | Mostly | Incident lifecycle, audit trail, GitHub OAuth login, signed sessions, and owner-scoped repositories/incidents exist. There are no separate operator/admin roles; keep a shared deployment restricted to intended users and use HTTPS. |
| 6 Observation and diagnosis | Partial | Connected Kubernetes, Prometheus, and Loki evidence is collected; monitoring signals currently emphasize Kubernetes replica shortfall, crash loops, and restarts. No traces or general application-level latency/error diagnosis. |
| 7 Proposal-only engineers | Implemented | Rollback proposals are not generated; rollback is escalated to a human. |
| 8 Policy gate, PR, CI | Implemented | The gate and its negative suite exist. Trusted CI and branch protection on the *target* repository are your configuration. |
| 9 Apply, verify, rollback | Partial | Sustained-window verification exists. No automated rollback, no canary, no hidden-test check. |

## Do I need to fork Online Boutique?

Yes, for the live path. The bot pushes a branch and opens a pull request, so it needs a repository the connected GitHub App can write to; it cannot do that on `GoogleCloudPlatform/microservices-demo`.

1. On GitHub, open `GoogleCloudPlatform/microservices-demo` and press **Fork** (keep the name `microservices-demo`).
2. From this repository, run the setup script with your fork's name. It uses the git login already on your computer, adds `deploy/online-boutique/` to the fork in one commit, and writes the repository name into `.env`:

   ```powershell
   .\.venv\Scripts\python scripts\setup-fork.py YOUR_USER/microservices-demo
   ```

   Add `--pin` on a fresh fork to move its `main` to the `v0.10.7` tag the lab runs (this force-pushes the fork's `main`). `--dry-run` shows what would happen without pushing.
3. Install your configured GitHub App on **only that fork**. Its permissions are documented in [One-time GitHub App setup](#one-time-github-app-setup). Enter the model ID and key in the dashboard Connections panel. Do not paste a personal SSH key into the dashboard or commit credentials.
4. Run `.\scripts\lab-up.ps1` so Argo CD deploys from the fork, then `.\scripts\port-forward.ps1` and `.\scripts\dev.ps1`.
5. Protect `main` on the fork (pull request required).

One fork serves as both the code and the GitOps repository. The source files offered to the model for each service are listed in `lab/service-context.json` (verified against `v0.10.7`), so `CODE_CONTEXT_FILES` needs no editing for Online Boutique.

**A limit to know before you test a code fix:** the lab runs Google's prebuilt `v0.10.7` images. A merged *infrastructure* PR (replica count) is deployed by Argo CD and can be verified. A merged *code* PR changes source in your fork but nothing rebuilds or redeploys an image, so the running service does not change and verification will not pass. Closing that loop needs an image build pipeline in the fork, which is not part of this prototype.

## Current implementation and live demo

Manual and opt-in automatic incident intake are implemented with safe failure states. Automatic monitoring covers Kubernetes deployment replica shortfalls, CrashLoopBackOff, and repeated container restarts. Application-level latency and error detection still needs service-specific metrics or alert rules. The repo is a research prototype, not a production remediation service.

### Local components

| Component | Version/configuration |
|---|---|
| Python | 3.11.9 |
| Node.js / npm | 24.1.0 / 11.3.0 |
| kind / node image | kind 0.33.0 / Kubernetes 1.37.0 pinned by digest |
| kubectl / Helm | 1.37.0 / 4.3.1 |
| Online Boutique | GoogleCloudPlatform/microservices-demo v0.10.7 (vendored with upstream license) |
| Prometheus chart / kube-state-metrics | 29.47.2 / 9.0.1 |
| Loki / Alloy / Grafana charts | 7.6.0 / 1.15.0 / 10.5.15 |
| Argo CD | v3.6.1 |
| API / UI | FastAPI + LangGraph + LiteLLM / Next.js 16 + React 19 |

Versions for the target, monitoring, logging, Argo CD, and the kind node image are pinned in the lab manifests/scripts. Python ranges are listed in `backend/requirements.txt` and the current resolved set is pinned in `backend/requirements-lock.txt`; npm is pinned by `frontend/package-lock.json`.

### Run it on this machine or a fresh clone

Run PowerShell 7.6 or later from the repository root. Docker Desktop must be installed and running in Linux-container mode. `kind`, `kubectl`, Helm, Python 3.11+, Node.js 22+ (CI uses 24), npm, and Git must be on `PATH`. The bootstrap script reports their versions. The portable Kubernetes sandbox uses Docker Engine plus `kind`; it does not require Helm or the separate research lab cluster.

1. Install application dependencies and create a local-only `.env` if it does not exist:

   ```powershell
   .\scripts\bootstrap.ps1
   ```

2. `.env` contains local process, Kubernetes-observer, and repair-policy defaults. Provider credentials are entered in the dashboard, not here. If you want `lab-up.ps1` to initialize Argo CD before the first dashboard run, you may set:

   - `GITHUB_GITOPS_REPOSITORY=OWNER/REPO` for `lab-up.ps1` to provision the shared Online Boutique Argo CD Application. Its `deploy/online-boutique` directory must contain a valid `kustomization.yaml` and the configured manifest file. The dashboard also stores each user's GitOps selection, but the app intentionally does not create or change Kubernetes Applications. If the source is private, configure its read-only repository credential in Argo CD's own Secret store.
   - `CODE_CONTEXT_FILES` and `INFRA_CONTEXT_FILES` to files that exist in the corresponding repositories. `$service` expands to the incident's service name, so `deploy/online-boutique/$service.yaml` selects that service's manifest. Online Boutique services are written in different languages; list each service's real entry files. Files that do not exist are skipped, and a proposal is refused if none exist.
   - `CODE_ALLOWED_PATHS`, `INFRA_ALLOWED_PATHS`, and `PROMETHEUS_HEALTH_QUERY` to the target repository and deployment names. Infrastructure edits are currently limited to changing one YAML Deployment's `spec.replicas` to an integer from 1 through 10.

   `.env.example` has local defaults for the included Online Boutique lab. GitHub and model-provider credentials are entered through the dashboard. The configured model provider receives incident details, telemetry evidence, and allowlisted source-file context used to propose a change; use only a provider approved for that data. Analysis fails closed until a model and repositories are configured.

3. Create the isolated local cluster and install the pinned workload and platform services:

   ```powershell
   .\scripts\lab-up.ps1
   ```

   The script targets only `kind-incident-to-pr`. It installs Online Boutique in `online-boutique`, Prometheus and kube-state-metrics, Loki and Alloy log collection, Grafana, Argo CD, and namespace-scoped observer RBAC. If `GITHUB_GITOPS_REPOSITORY` is set, it creates the `online-boutique` Argo CD Application from that repository. Argo is configured to sync after a Git change with pruning disabled. Configure private source credentials in Argo CD's repository Secret store; the dashboard does not send those credentials to the cluster.

4. Start localhost-only forwards and the application:

   ```powershell
   .\scripts\port-forward.ps1
   .\scripts\dev.ps1
   ```

   Open `http://127.0.0.1:3000`. The dashboard proxies `/api` to the API server-side, so the browser needs no CORS setup. The API documentation is at `http://127.0.0.1:8000/docs`, Prometheus at `http://127.0.0.1:9090`, Grafana at `http://127.0.0.1:3001` (lab login `admin` / `incident-to-pr-local`), Argo CD at `https://127.0.0.1:8081`, and Loki's API at `http://127.0.0.1:3100`. These listeners bind to loopback; do not expose the local lab to the public internet. Argo CD uses its self-signed local certificate.

5. In **Connections & policy → Connect GitHub**, choose a code repository from the repos granted to the App installation. An optional GitOps repo can be selected separately; if omitted, the code repo is used for both roles. The browser receives repository names only. The GitHub App private key remains server-side, and installation tokens are short-lived. Each incident snapshots the selected repositories, target branches, service-specific context files, and allowed paths at creation, including incidents from the automatic monitor and Alertmanager. Changing setup later cannot retarget or widen an existing incident; if an incident was created before a repository was connected, create a new incident after selecting the repository.

6. Choose an operating mode in **Connections & policy → Automatic detection**:

   - **Manual mode:** leave automatic monitoring stopped. Press **Report incident**, enter the service/deployment name and observed symptom, then click **Analyze incident**. Analysis runs in the background and the page updates as each stage finishes. A diagnosis that cites no collected telemetry is downgraded and escalated.
   - **Automatic detection:** enable monitoring. It polls Prometheus every 30 seconds for replica shortfalls, `CrashLoopBackOff`, and more than three container restarts in five minutes. Two consecutive unhealthy polls create one deduplicated incident; recovery appears in its timeline.
   - **Automatic analysis:** optionally enable it after setting the model key. Each detected incident then runs the same evidence, diagnosis, proposal, and policy workflow. GitHub access and repository context are additionally needed to prepare a usable code patch or open a PR. Human approval is still required before a PR can be opened.

   A repository URL alone cannot reveal a runtime issue. The repository must correspond to a workload running in the monitored Kubernetes namespace, and Prometheus must have kube-state-metrics data for it. The automatic detector does not scan source code or identify arbitrary app-level errors; those require matching metrics or alert rules.

   For automatic post-merge deployment, make the selected GitOps repository match the shared Argo CD Application provisioned by `lab-up.ps1`. Set `GITHUB_GITOPS_REPOSITORY` for the lab bootstrap if needed, then rerun `lab-up.ps1`. Saving a GitOps link does not itself modify the cluster. Private source credentials must be configured in Argo CD's repository Secret store.

7. Inspect the evidence, diagnosis, proposed diff, and policy checks. All patches need human approval. Evidence freshness is measured from analysis start, and checked both at approval and again when the PR is opened; if it expires after approval, the approval is cleared and the proposal must be regenerated and reviewed again. Rejecting ends the path; **Escalate** hands any open incident to a human. Approving unlocks **Open pull request**; the app pushes a uniquely named branch and creates a PR in the code or GitOps repository selected by the decision. Configure repository branch protection separately so required CI and human review are enforced by GitHub.

8. GitHub Actions and repository reviewers decide whether the change can merge. After an authorized merge, Argo CD syncs the GitOps repository. In the incident UI, refresh the PR, then request verification. The verifier first requires successful GitHub check runs or commit statuses for the merged head revision; it then requires Argo to report **Synced + Healthy** and Prometheus to report every sample healthy over both 5-minute and 15-minute windows, with at least 20 samples in the long window.

9. Stop local application and port-forward processes with:

   ```powershell
   .\scripts\dev-stop.ps1
   .\scripts\port-forward-stop.ps1
   ```

   The kind cluster is left intact so the demo state and data remain available. To remove it explicitly, run `kind delete cluster --name incident-to-pr` only after you are done with the lab; this also deletes its ephemeral Prometheus, Loki, and Grafana data. Do not delete any other cluster.

### Present implementation boundaries

- Manual incidents, opt-in Prometheus monitoring, and authenticated Alertmanager intake are supported. External alert routing is not provisioned by default.
- Repository URLs can be saved from the web setup panel. Automatic monitoring polls the configured namespace every 30 seconds and requires two consecutive unhealthy readings to create a deduplicated incident. Automatic analysis is separate and optional; it still stops before human approval/PR creation.
- Kubernetes observation uses the connected API's namespace-scoped ServiceAccount. Kubernetes RBAC grants list access to pod, Deployment, and event objects in the observed namespace and `get` access only to the named Argo CD Application. The API emits only selected status fields and event summaries, but Kubernetes list access lets that API process read whole pod/Deployment objects, including any literal values placed in their specs. Keep the observed namespace trusted and reference credentials through Secret objects; the deployment script verifies the ServiceAccount cannot read Secret objects or patch Deployments.
- Remote dashboard use requires GitHub OAuth and can be restricted with `DASHBOARD_ALLOWED_GITHUB_USERS`; each account gets its own GitHub installation and repository settings. There is no finer viewer/approver role model yet, so every allowed account can create incidents, approve proposals, and escalate them. Local loopback development can run without sign-in and must not be exposed to an untrusted network.
- The instance operator completes the one-time GitHub App setup and may provide environment defaults. Each signed-in developer authorizes their own GitHub account, selects repositories through the GitHub App, and saves their own model-provider and runtime/Argo CD connections. This workspace does not contain live GitHub or model credentials.
- PR merge is never automatic. `AUTO_APPLY_ENABLED` remains false. Human approval is always required before creating a PR.
- Infrastructure proposals have a strict deterministic one-field policy. Code proposals are constrained to configured source paths and pass through the PR/CI/reviewer path. Repository CI is the current validation gate; the independent hidden regression-test framework from the research plan is not implemented yet, so generated fixes are not independently regression-tested.
- Sustained recovery is verified from time-series data, not a one-time check. Automated rollback execution is not enabled; rollback remains a human action.
- The model identifier, redacted-safe exact request messages, response, provider response ID, and usage are recorded in the local incident audit timeline when `LLM_TRACE_ENABLED=true` (the default). Context matching common credential patterns is blocked before it is sent to the model. Audit data and SQLite state remain local and should be treated as private repository data.
- The independent evaluator, mutation testing, held-out fault suite, preregistered statistical analysis, and ORCA/GuardedAct baselines from the research plan remain separate evaluation work. Do not report benchmark generalization or comparative wins from this platform demo.

## Local setup and command contract

The current executable commands and their real behavior are:

| Entry point | Required behavior |
|---|---|
| `scripts/tasks.py` | Cross-platform task runner: `uv run python scripts/tasks.py <task>` with `bootstrap [--no-lab]`, `test`, `lint`, `typecheck`, `sim`, `e2e`, `evidence`, `lab-up`, `lab-down`. `reset` and `smoke` arrive with milestone M1. Tasks that touch Kubernetes refuse any context other than this project's kind clusters. |
| `scripts/bootstrap.ps1` | Check tool availability, install the pinned Python lock and npm lock, create local data and `.env.example` copy only when missing, and never fabricate credentials. |
| `scripts/lab-up.ps1` | Create or reuse only `kind-incident-to-pr`; install the vendored Online Boutique and pinned Prometheus, kube-state-metrics, Loki, Alloy, Grafana, and Argo CD resources; apply observer RBAC; optionally create the GitOps Argo Application from `.env`; wait for rollouts. |
| `scripts/observer-kubeconfig.ps1` | Mint a short-lived (10-hour) observer token and write a `.local` kubeconfig. The app receives read-only workload/event access and read-only access to the named Argo Application. |
| `scripts/port-forward.ps1` / `scripts/port-forward-stop.ps1` | Start or stop tracked loopback-only forwards for Prometheus, Loki, Grafana, and Argo CD. Stop checks the saved PID command before terminating it. |
| `scripts/dev.ps1` / `scripts/dev-stop.ps1` | Start or stop the FastAPI and Next.js development processes. Logs and PID records live under ignored `.local/`. |
| `scripts/sim.py` | Cross-platform. Start the synthetic simulation lab (simulator, API, dashboard) with every integration pointed at the simulator; real credentials in `.env` are not used. |
| `scripts/evaluate.py` | Run the scenario matrix against a running simulation lab and write `results/partial-results.md` and `.json`. Refuses to run outside the simulation lab. |
| `scripts/setup-fork.py` | Cross-platform. Add `deploy/online-boutique/` to your Online Boutique fork and record the repository in `.env`. Never handles tokens. |
| `scripts/prepare-gitops.py` | Split the vendored Online Boutique manifest into the per-Deployment GitOps layout in `lab/gitops/online-boutique/`. |

The following research/evaluation tools are **not implemented yet**: independent hidden regression evaluator, mutation-testing harness, held-out fault suite, preregistered analysis runner, sample-size/power calculator, ORCA/GuardedAct baseline adapters, dedicated fault injector/resetter, and research-report generator. [`docs/PLAN.md`](docs/PLAN.md) schedules them as future milestones; do not read them as shipped commands or completed experiments. No automated rollback or auto-merge command exists. Keep all credentials local or in a proper secret store; never commit `.env`, observer tokens, model API keys, or GitHub tokens.

## Primary references

- [Kubernetes RBAC good practices](https://kubernetes.io/docs/concepts/security/rbac-good-practices/)
- [GitHub rulesets and required status checks](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets)
- [NIST AI Risk Management Framework 1.0](https://nvlpubs.nist.gov/nistpubs/ai/NIST.AI.100-1.pdf)

