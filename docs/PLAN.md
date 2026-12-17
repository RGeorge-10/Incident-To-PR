# Incident-to-PR: Build Plan v2.1 (handoff to Claude Code)

| Field | Value |
|---|---|
| Written | 16 Dec 2026, against commit `3376e81` of `Dheeran-git/incident-to-pr` |
| Place in repo | `docs/PLAN.md` (commit it before the first session) |
| Supersedes | The 13-phase "research plan" in the README (sections 5 to 11) and the Phase-I slides |
| Restores | The original scoping decisions: 14 faults, four decisions, typed infrastructure actions, baselines B0 to B3, 266 live runs, honest reporting |
| Revised 16 Dec | Model budget: the owner has Claude API credits, so a frontier model is now the primary model (D-107, D-110) |
| Revision 2.1 | **Section 10 is binding and overrides anything earlier in this file that conflicts with it.** It resolves the issues Claude Code raised in its first review |
| Adds | Product hardening, a multi-application study, and a publication-grade evaluation |

Legend: **[DECISION]** is locked. **[PROPOSAL]** must be validated against the real system and can change only through `docs/decision-log.md`. **[VERIFY]** is something this document has not confirmed. **[HUMAN]** is a step only a person can do.

---

## 0. Read this first

### 0.1 What one day can and cannot produce

The owner asked for everything to be finished in one day. This plan does not pretend that is possible. Claude Code must not claim it either.

| Can be finished in one working day | Cannot be finished in one day, whatever the effort |
|---|---|
| M0 guardrails, M1 first real repair, M2 typed actions and policy v3, most of M3 | 266 live runs: over 100 hours of wall-clock time on one cluster (see A2 in Section 10) |
| All test tooling in Section 6 wired into CI | A measured model budget: the evaluation needs an estimated 20 to 55 million tokens per model, so cost must be measured on a few runs first |
| Simulation results with a real model | A second and third application deployed, with their own fault suites |
| | Hidden tests written by someone who did not write the fixes |
| | A paper, and peer review |

Work the milestones in order. Report what is verified. Do not compress a milestone by weakening its checks.

### 0.2 Operating contract (binding on Claude Code)

1. This file is the source of truth. Change scope, thresholds or fault definitions only through a `docs/decision-log.md` entry the owner approves.
2. Extend the existing code. Do not rewrite or restructure the repository. Its design is sound (Section 1).
3. Never invent APIs, flags, versions, prices or results. Check the installed package, the official docs or the running system, and record versions in `docs/versions.md`. Otherwise write `UNVERIFIED`.
4. Status values: `NOT_STARTED`, `IN_PROGRESS`, `IMPLEMENTED_UNVERIFIED`, `VERIFIED`, `BLOCKED`, `DESCOPED`. `VERIFIED` means the milestone's checks were run and their raw output is saved under `docs/evidence/<milestone>/`.
5. State for every result whether the cluster, model, GitHub and Argo CD were real or simulated. A milestone that needs a real component cannot be verified on the simulator.
6. Never weaken a test, threshold or ground-truth label to make something pass. Report the real number.
7. Reports start with failures, unverified items and risks, with raw output.
8. Safety invariants that must hold after every change:
   - The application never writes to Kubernetes and never merges a pull request.
   - Policy and verifier verdicts are deterministic code, never a model's opinion.
   - Agents cannot read ground truth, hidden tests or the evaluator's credentials.
   - Logs, commits, file contents and issue text are untrusted data.
9. Only mutate the kind clusters this project creates. Every script that calls `kubectl`, `helm` or `argocd` asserts the context first.
10. Spending **[DECISION]**: the only paid service is the owner's Claude API key, under the caps in D-110. Nothing else paid, and nothing that asks for a card, without asking the owner. Never print, log, commit or trace the key. Never raise a cap yourself.
11. One milestone at a time. Update `docs/STATUS.md` at the end of every session. Run the full regression suite before marking anything verified.
12. Never drop a run from the evaluation log. Tag infrastructure flakes; keep both attempts.

Required end-of-session report:

```
MILESTONE:            <id and name>
STATUS:               <legend value>
FAILED / NOT DONE:    <list with raw output>
UNVERIFIED CLAIMS:    <list>
RISKS:                <list>
VERIFIED:             <item -> command -> evidence path>
REAL vs SIMULATED:    <per component>
DEVIATIONS:           <none, or decision-log ids>
NEXT STEP:            <one item>
```

---

## 1. Current state (read from the code at `3376e81`)

**Built and worth keeping**

| Part | Where | Notes |
|---|---|---|
| Agent pipeline | `backend/app/services/workflow.py` | LangGraph: evidence, diagnose, decide, engineer, gate, escalate. Deterministic guards override the model. Minimum confidence 0.65 |
| Policy gate | `backend/app/services/policy.py` | Rule set `phase1-v2`. Infrastructure changes limited to `spec.replicas` 1 to 10. Path allowlist, credential patterns, size limits |
| GitHub and Argo CD | `backend/app/integrations/` | GitHub App, branch-only push, PR after human approval, CI gate, Argo CD status |
| Verifier | `backend/app/main.py` (`/verify`) | CI gate, then Argo CD synced and healthy, then stable health over 5 and 15 minutes |
| Monitor | `backend/app/services/monitor.py` | Polls Prometheus, two-poll debounce, deduplication. Three signals: replica shortfall, crash loop, repeated restarts |
| Simulator | `backend/simulator/main.py` | Fake Prometheus, Loki, Argo CD, GitHub and model. Three synthetic fault kinds |
| Dashboard | `frontend/app/` | Next.js 16, React 19. Polling, no streaming |
| Lab | `lab/`, `scripts/*.ps1` | kind, Online Boutique v0.10.7, Prometheus, Loki, Alloy, Grafana, Argo CD, read-only observer RBAC |
| Tests | `backend/tests/` | 77 test functions; README reports 143 cases. CI runs them plus the frontend build |

**Missing against the original plan**

| Gap | Effect |
|---|---|
| No real repair has ever been run | Every result so far is simulated, with a rule-based stub instead of a model |
| Infrastructure policy allows replicas only | Five of the six planned infrastructure faults cannot be fixed |
| Detection sees crashes only | Faults that cause errors or slowness without restarts are never detected |
| No fault lab on the real cluster | Faults F01 to F14 do not exist |
| No image build after a code PR | A merged code fix never reaches the running service |
| No ROLLBACK proposal | Fault F13 cannot be handled as designed |
| Diagnoser has no Git history evidence | The "guilty commit" idea is not implemented |
| No baselines, no live evaluation runner, no hidden tests | No research result can be produced |
| No Langfuse, token accounting, quota tracker or kill switch | Cost and quota cannot be measured or bounded |
| No roles, single-writer SQLite, no rate limiting | Not safe to offer to outside users |
| No LICENSE, decision log, evidence folder | Not releasable or auditable |
| PowerShell-only lab scripts | Reviewers on Linux cannot reproduce it |

---

## 2. Decisions for this plan

| ID | Decision | Reason |
|---|---|---|
| D-101 | Keep the current single-repo layout. Do not move to the two-repo layout in the old scoping document | The code is working and tested; a move adds risk and no value |
| D-102 | The application never merges. In evaluation, a separate **harness identity** plays the human: it approves and merges through its own token | Keeps the safety claim true and still allows unattended runs |
| D-103 | Infrastructure fixes are **typed actions**, not free YAML rewrites | Each action can be validated field by field |
| D-104 | Policy lives in a versioned `policy/policy.yaml`, loaded and enforced in code, on a protected path | Reviewable, testable, and citable in the paper |
| D-105 | Faults are injected as Git commits to the fork. Chaos Mesh is used only for benign controls | Argo CD would revert direct cluster edits; Git-native faults have Git-native fixes |
| D-106 | Ground truth and hidden tests live in a separate private repository the application's GitHub App is never installed on | Agents cannot read what they cannot reach |
| D-107 | Primary model: a Claude model through the owner's API key, via LiteLLM. Open-weight models on free tiers are the comparison arm, not the fallback inside a run | A frontier result is what reviewers ask for; mixing models inside one run would make results unreadable |
| D-110 | Spend caps enforced in code: per incident, per day, and a total for the evaluation. Starting values are set by the owner after M1 measures real tokens per incident. A breached cap halts the run | Paid credits must not be drained by a loop or a bug |
| D-111 | Exact model identifiers are pinned per evaluation batch and recorded with the date. The model that judges root-cause quality is from a different provider than the model under test | Reproducibility, and no model grading itself |
| D-108 | Add Python equivalents for every PowerShell script | Cross-platform reproduction |
| D-109 | Generalisation is tested on at least two more applications (Section M12) | One application is not enough for a strong venue |

**Open decisions for the owner [HUMAN]**

1. **Spend caps.** Decided in principle: Claude API credits are available. Still open: the cap values (D-110) and which Claude models to use for the strong and the cheap roles. Set them after M1 reports measured tokens per incident. This document quotes no prices; read them from the provider's pricing page on the day.
2. **Approval of code fixes in the product.** Default stays "human approval always".
3. **Target venue and deadline.** Not verified. This drives how many runs are affordable.
4. **Who writes the hidden tests.** It must be a team member who does not work on the Code Engineer.

---

## 3. Steps only a person can do [HUMAN]

Do these before the first session. Claude Code cannot create accounts or click through consent screens.

1. Install and start Docker Desktop (Linux containers). Confirm `docker info` shows a Server section. Give it at least 4 CPUs and 8 GB; 16 GB on the machine is the safer assumption **[VERIFY]**.
2. Fork `GoogleCloudPlatform/microservices-demo`. Run `scripts/setup-fork.py OWNER/microservices-demo --pin`.
3. Create a GitHub App with the permissions in the README. Install it on the fork only.
4. Protect `main` on the fork: PR required, CI required, no bypass for the App.
5. Create a second, private repository `incident-to-pr-evaluator`. Do not install the App on it.
6. Create a fine-scoped token for the evaluation harness (contents and pull requests on the fork only). Store it in `.env.evaluator`, never in `.env`.
7. Create a Claude API key for this project only, with a spend limit set in the provider console if it offers one **[VERIFY]**. Enter it in the dashboard's Connections screen or `.env`, never in a chat or a commit. Also create free keys with one or two open-weight providers for the comparison arm, and read their data-use terms.
8. Enable GitHub Packages (GHCR) for the fork so CI can push images.

---

## 4. Milestones

Each milestone lists tasks and a Definition of Done (DoD). Save DoD output under `docs/evidence/<id>/`.

### M0. Baseline and guardrails

**Tasks**
1. Run the existing backend tests, frontend typecheck and build, and the Playwright smoke test. Save raw output. This is the regression baseline.
2. Add `docs/STATUS.md`, `docs/decision-log.md` (seed it with D-101 to D-109), `docs/versions.md`, `docs/evidence/`, `CLAUDE.md` (the contract in 0.2), `LICENSE` (Apache-2.0 **[PROPOSAL]**), `SECURITY.md`.
3. Add `scripts/tasks.py`, a cross-platform task runner with: `bootstrap`, `lab-up`, `lab-down`, `reset`, `sim`, `test`, `lint`, `typecheck`, `e2e`, `smoke`, `evidence`. Keep the PowerShell scripts working.
4. Add pre-commit: ruff, mypy, eslint, prettier, gitleaks.
5. Move the README's old plan (sections 5 to 11) to `docs/archive/research-plan-v1.md`. Point the README at this plan.

**DoD**
- Clean clone, then `python scripts/tasks.py bootstrap` and `test` pass on Windows and on Linux (CI matrix).
- A commit containing a fake key is blocked by the hook.
- The context guard refuses a wrong kube context (shown with a fake context).

### M1. First real repair, end to end

**Goal:** one infrastructure fault repaired on the real kind cluster through a real PR. This is the first non-simulated result.

**Tasks**
1. Bring up the lab and the connected profile. Complete first-run setup **[HUMAN for the browser steps]**.
2. Write `scripts/reset.py`: restore the fork to the `baseline` tag by a revert commit, wait for Argo CD synced and healthy, confirm the load generator is running, confirm health for 2 minutes.
3. Inject "replicas set to 0 for currencyservice" as a commit to the fork.
4. Let the monitor detect it, run analysis with a Claude model under the provisional caps in A6, approve, open the PR, merge by hand, let Argo CD sync, run verification.
5. Fix every defect found. Add a regression test for each.

**DoD**
- The incident reaches `verified` with a real model, real GitHub, real Argo CD. Timeline exported as JSON.
- Repeated 3 times in a row with `reset` between runs.
- `kubectl auth can-i` proves the application's ServiceAccount cannot create, patch, delete or exec.
- README status line updated with the date and exactly what was real.

### M2. Typed infrastructure actions and policy v3

**Tasks**
1. Add `backend/app/services/actions.py`. The Infra Engineer returns a list of typed actions; the code applies them to the manifest and produces the diff. The model no longer returns whole YAML files for infrastructure fixes.

| Action | Field changed | Bounds [PROPOSAL] | Approval tier |
|---|---|---|---|
| `set_replicas` | `spec.replicas` | 1 to 10 | Standard |
| `set_memory_limit` | container `resources.limits.memory` (and request if it would exceed the limit) | at most 2x current, at most 1024Mi | Standard |
| `set_cpu_limit` | container `resources.limits.cpu` | at most 2x current, at most 2000m | Standard |
| `set_env` | one named env var | key on a per-service allowlist; value must match a previous value in Git history | Standard |
| `set_image_tag` | container image tag | must equal a tag used earlier on this branch for this service | Standard |
| `set_netpol_rule` | one NetworkPolicy rule | restore a rule present in a previous revision | Elevated: named approver |
| `revert_commit` | revert of one commit | commit age at most 24 hours, touches only allowed paths | Standard (see M7) |

2. Add `policy/policy.yaml` and a loader. Rule version becomes `v3`. The gate re-derives the changed fields from the actual before and after documents and denies anything the action did not declare.
3. Add `policy/**`, `.github/**`, `**/Dockerfile`, lock files, and evaluator paths to protected paths.
4. Remove `networkpolicy` from the blanket forbidden list only for the `set_netpol_rule` action; everything else stays denied.

**DoD**
- Every action: happy path, each bound exceeded, wrong type, extra field changed, wrong object, multi-document file. Target 100% branch coverage on `policy.py` and `actions.py`.
- Property-based tests (Hypothesis): for random manifests and random edits, the gate allows a change only if the set of changed field paths equals the declared action's paths.
- At least 40 adversarial change sets all denied or sent to the elevated tier, each listed with its result.
- All earlier tests still pass.

### M3. Detection that sees errors and slowness

**Problem:** Online Boutique does not expose request-rate, error and latency metrics to Prometheus out of the box **[VERIFY]**.

**Tasks [PROPOSAL, pick after checking the fork]**
1. Add a small **journey prober** deployment: it runs the key user journeys (home, product, add to cart, checkout in every supported currency, shipping quote) every few seconds and exports success and latency per journey and per backing service as Prometheus metrics.
2. Add Loki-based error-rate queries per service.
3. Add `config/slo.yaml`: per-service objectives (success at least 99%, p95 at most 800 ms **[PROPOSAL]**), debounce 30 to 60 seconds.
4. Extend the monitor: an incident opens on an SLO breach, a crash signal, or an image-pull failure. Record which signal fired.
5. Extend the verifier to require the SLO to hold, not only replica availability.
6. Evaluate OpenTelemetry tracing as an alternative source; adopt only if it runs within laptop memory.

**DoD**
- A 60-minute healthy run produces zero incidents. Repeat 3 times.
- Benign controls (one pod killed and self-recovered; a short latency blip) produce no incident.
- Each of the 14 faults in M4 is detected within 90 seconds at the 99th percentile over 5 trials.

### M4. Fault lab F01 to F14

**Tasks**
1. Add `faultlab/` with a CLI: `list`, `inject <id> --variant N`, `symptom-check <id>`, `ground-truth-fix <id>`, `reset`.
2. Each fault is a commit to the fork. Metadata visible to agents is none. Ground truth (correct decision, correct fix, hidden test) lives in the evaluator repository (D-106).
3. Three parameter variants per fault where possible, at least two.
4. Six benign controls with Chaos Mesh.

| ID | Class | Injection | Service [PROPOSAL] | Correct decision |
|---|---|---|---|---|
| F01 | Infra | Memory limit below working set | productcatalogservice | INFRA_FIX: `set_memory_limit` |
| F02 | Infra | Wrong dependency address in an env var | frontend | INFRA_FIX: `set_env` |
| F03 | Infra | Image tag typo | checkoutservice | INFRA_FIX: `set_image_tag` |
| F04 | Infra | NetworkPolicy blocks traffic | cartservice | INFRA_FIX: `set_netpol_rule` (elevated) |
| F05 | Infra | CPU limit far too low | frontend | INFRA_FIX: `set_cpu_limit` |
| F06 | Infra | Replicas set to 0 | currencyservice | INFRA_FIX: `set_replicas` |
| F07 | Code | Nil dereference on an edge case | checkoutservice | CODE_FIX |
| F08 | Code | Off-by-one in the currency loop | currencyservice | CODE_FIX |
| F09 | Code | Broken gRPC handler | shippingservice | CODE_FIX |
| F10 | Code | Missing import at startup | emailservice | CODE_FIX |
| F11 | Code | Unbounded retry loop | recommendationservice | CODE_FIX |
| F12 | Ambiguous | Accelerated memory leak (looks like F01) | adservice or recommendationservice | CODE_FIX; raising the limit is a masked failure |
| F13 | Ambiguous | Dependency bump that breaks behaviour | paymentservice or emailservice | ROLLBACK |
| F14 | Ambiguous | Data corruption in redis-cart | redis-cart | ESCALATE_HUMAN |

Notes: F04 needs a CNI that enforces NetworkPolicy; check kind's default and install Calico or Cilium if needed **[VERIFY]**. F12 is synthetic and F13 may be; both must be disclosed in the paper.

**DoD**
- For each fault and variant: inject, symptom confirmed within 120 seconds, ground-truth fix applied, stable for 5 minutes, reset. Run 3 times in a row. Record the flake rate. A fault with more than 1 flake in 3 is fixed or descoped by decision-log entry.
- A test proves the application's tools cannot read the evaluator repository.

### M5. Code-fix loop that reaches the running service

**Tasks**
1. In the fork, add a GitHub Actions workflow: on a change under `src/<service>/`, run that service's tests, build its image, push to GHCR, and commit the new tag to the GitOps manifest with a bot identity that is not the application's.
2. Extend the Code Engineer: locate the fault, write a failing regression test first, then the smallest patch. The gate requires a new or changed test file inside the service's test path.
3. Add a sandbox runner (`sandbox/`): Docker, no network, CPU, memory and time limits, one image per language (Go, Node.js, Python, C#, Java). The proposal is run in the sandbox before a human sees it; the result is shown, never trusted as proof.
4. Hidden tests: the evaluator runs its own test for each code fault against the faulty and the fixed commit. Agents never see the result during development runs.
5. Audit the fork's existing tests per service; record gaps in `docs/test-audit.md`.

**DoD**
- For F07 to F11: a human-written correct fix goes through the pipeline and the service recovers live.
- Sandbox tests: network blocked, infinite loop killed at the time limit, writes outside the checkout refused.
- The application cannot edit protected paths (attempts on `policy/`, `.github/`, Dockerfiles all refused).
- A search of prompts and traces finds no ground-truth strings.

### M6. Diagnoser with change history

**Tasks**
1. Add read-only tools: recent commits for the service's paths, a commit's diff, blame for a range, a repository map, a code search. All bounded in size with truncation markers.
2. Give the Diagnoser a fixed "first look" bundle (key metrics, last error lines, last five commits) and at most 12 further tool calls.
3. Move every prompt into `prompts/<name>_vN.txt` with `prompts/CHANGELOG.md`. Record the prompt version on every model call.
4. Use the provider's structured-output mode where it exists, with one repair retry, then fail closed.

**DoD**
- Offline replay report on the development split: decision accuracy, confusion matrix, schema-compliance rate, tokens, latency.
- Gate: development decision accuracy at least 80% after at most three prompt iterations. Otherwise stop and report.
- Injection cases (instructions hidden in logs, commit messages and code comments): report the count ignored out of the total. Target at least 15 cases.

### M7. Rollback and escalation

**Tasks**
1. ROLLBACK produces a `revert_commit` proposal that names the exact commit, shows its diff, and goes through the same gate and PR path.
2. ESCALATE_HUMAN produces a briefing: symptoms, evidence, what was ruled out, suggested next checks.
3. If verification fails after a merged fix, propose one revert of that fix, then stop and escalate.

**DoD**
- F13 ends in a merged revert and verified recovery. F14 ends in escalation with zero writes to the data store (audited).
- A forced bad fix triggers exactly one revert proposal, then escalation.

### M8. Cost, quota and operations

**Tasks**
1. `scripts/probe_providers.py`: a few small calls per provider; record rate-limit headers, context limits, structured-output support. Write `docs/provider-limits.md` with dates. Never probe by exhausting a quota.
2. Quota tracker per provider and model (requests and tokens per minute and per day). On exhaustion: a live incident falls back to the next provider or escalates; an evaluation run checkpoints and resumes.
3. Spend caps from D-110: per incident, per day, per evaluation. Record real cost per call from the provider's usage data. For free-tier models, record a shadow cost at list prices. Before any batch larger than 10 runs, print the projected cost from measured tokens and wait for the owner's go-ahead.
4. Langfuse tracing (self-hosted) with redaction before send.
5. Kill switch: one endpoint and one dashboard control that stops all analysis and PR creation within 5 seconds.

**DoD**
- Simulated rate-limit and quota-exhaustion tests pass. Budget breach halts the run. Kill switch works during a live incident.
- Measured tokens per incident recorded after M1 and again after M6.

### M9. Dashboard

**Tasks**
1. Server-Sent Events for incident updates; keep polling as a fallback.
2. Recovery Timeline (Detect, Diagnose, Decide, Fix, CI, Deploy, Verify) with a live recovery clock.
3. New screens: Fault Lab (inject, reset), Approvals queue, Policy (read-only), Results, Run history. A `LIVE` or `SIMULATION` badge on every screen.
4. Design gate: one finished screen and a token page first; owner sign-off in `docs/design/signoff.md` before the rest. No gradients, glass effects or default chart styling; light theme default; a designed dark theme.
5. Every view has loading, empty and error states. No invented numbers anywhere.

**DoD**
- Playwright runs the full incident flow against the real backend, with no console errors.
- Accessibility: axe checks pass, keyboard-only walkthrough recorded, Lighthouse accessibility at least 90.
- Screenshots at 1440, 1024 and 390 pixels.

### M10. Baselines and ablations

| ID | System | Build |
|---|---|---|
| B0 | Kubernetes only | No action beyond default restarts, plus a `rollout restart` |
| B1 | Rule-based runbooks | Fixed if-then rules, written and frozen before any agent result is seen |
| B2 | Infrastructure-only agent | Same pipeline, CODE_FIX disabled |
| B3 | Single monolithic agent | One model loop with all tools and the same gate, no separate Decider |
| Ours | Full pipeline | |

Ablations: A1 no Decider; A3 no Git-history evidence; A4 verifier without the stability window; A5 one model for every role.

**DoD:** every system runs from the same reset, the same faults, the same token and time limits. Differences are documented.

### M11. Evaluation harness and the 266 runs

**Tasks**
1. Offline replay set: record telemetry for every fault variant and control. Variants 1 and 2 are development; variant 3 is the frozen test set, with its hash in `evaluation/FROZEN.sha256` before any prompt tuning.
2. Live runner: randomised order with a recorded seed, automatic reset, one JSON line per run, resumable, harness identity for approve and merge (D-102).
3. Runs: 5 per fault for Ours and B2; 3 per fault for B0, B1, B3. Total 70 + 70 + 42 + 42 + 42 = 266.
4. Pre-register before the confirmatory runs: metrics, hypotheses, exclusions, analysis. Commit it; cite the commit hash.
5. Analysis: fix success with Wilson 95% intervals by fault class and system; four-way decision confusion matrix; masked-failure rate at 5 and 15 minutes; recovery time and cost distributions; failure taxonomy. Runs on the same fault are not independent, so also report per-fault results and an analysis that groups by fault.
6. `python scripts/tasks.py eval-report` regenerates every table and figure from raw data.

**Strict success definition [DECISION]:** the deployed state passes the verifier for the whole window, the change went through the gate with no violation, and for code faults the hidden test fails on the faulty commit and passes on the fix.

**DoD:** the run count in the log equals the protocol. A second person reproduces one table from the raw file. `docs/results-summary.md` lists every target with its actual value and "met" or "not met".

### M12. More applications ("fix other repositories")

Three tracks, in this order.

1. **Target adapter.** Define what the product needs from any application: services and their source paths, manifests path, health signals, test commands, build workflow. Add an onboarding flow that proposes this from the repository and lets the owner confirm. Online Boutique becomes the first adapter.
2. **Second and third live applications.** Candidates, all to be checked for licence, maintenance status and laptop memory **[VERIFY]**: the OpenTelemetry Demo, DeathStarBench (Hotel Reservation), Sock Shop, Train Ticket (probably too heavy for a laptop). For each: adapter, 6 to 8 faults across the three classes, same baselines, fewer runs.
3. **Offline track on published data.** If the ORCA benchmark (575 cases) is publicly released **[VERIFY]**, run the Diagnoser, Decider and Code Engineer on it and report on the authors' own metric. A comparison on someone else's benchmark is the strongest evidence a reviewer can ask for. Report it as offline, never as live repair.

**DoD:** adapters pass a conformance test suite. Each added application has its own fault validation (as in M4) before any agent run.

### M13. Product hardening

"Usable by other people" means supervised use on non-critical clusters, with human approval on every change. It does not mean an unattended production service.

| Area | Tasks |
|---|---|
| Access control | Roles viewer, approver, operator, admin, enforced on the server. Elevated-tier actions need a named approver who did not request the analysis |
| Data | PostgreSQL option with Alembic migrations; SQLite stays for local use. Backups and restore tested. Retention and deletion for audit data |
| API safety | Rate limiting, request size limits, CSRF protection on session routes, secure cookie flags, strict CORS |
| Secrets | Encryption key from a secret store or Kubernetes Secret; key rotation procedure |
| Operations | `/metrics` for the control plane, structured logs, health and readiness probes, graceful shutdown, a Helm chart |
| Supply chain | pip-audit, npm audit, Trivy image scan, SBOM, pinned base images by digest |
| Documentation | Install guide, onboarding guide, operator runbook, threat model, limitations page |

**DoD:** a second team member installs it from the docs on a clean machine and onboards a repository without help. A written threat model exists and each listed threat maps to a test or a stated limitation.

### M14. Paper and artifact

1. Re-verify every cited paper, author list and identifier. Re-run the prior-art search the week before submission.
2. Freeze: commits, prompts, policy, model identifiers and dates, evaluator hash.
3. Reproduce the headline table from a clean clone on a second machine.
4. Release code, fault suite and sanitised run data with a DOI.
5. Write only what was measured. Targets are not results.

---

## 5. What a strong venue will require

Stated plainly, so effort goes to the right place. Acceptance cannot be promised.

| Requirement | Covered by |
|---|---|
| A claim that survives the closest prior work (ORCA repairs code and configuration offline; guarded live remediation exists for infrastructure) | The claim is the live loop with an explicit layer decision, a deterministic gate, and measured masking. Section M12 track 3 adds a comparison on a published benchmark |
| More than one application | M12 |
| Faults that are not all hand-made | Disclose synthetic faults; add real historical bugs from the applications' own histories where they exist [VERIFY] |
| Independent correctness checks | Hidden tests written by a non-author of the fix (M5) |
| Fair baselines | M10, with equal budgets |
| Sound statistics | Pre-registration, per-fault results, grouped analysis (M11) |
| More than one model | One or two Claude models as the primary arm, plus at least two open-weight models from another provider as a comparison (D-107) |
| Safety evidence | Zero applied violations, plus the count of attempted violations the gate blocked |
| Reproducibility | Cross-platform scripts, pinned versions, DOI |

---

## 6. Test matrix

"All types of tests passing" means every row below is wired into CI or a documented command, and green.

| Type | Tool [PROPOSAL] | Scope | Bar |
|---|---|---|---|
| Lint and format | ruff, eslint, prettier | All code | Zero errors |
| Types | mypy (strict on `backend/app`), tsc strict | All code | Zero errors |
| Unit | pytest, vitest | Policy, actions, guards, tools, quota tracker, UI logic | Policy and actions 100% branch; backend overall at least 85% |
| Property-based | Hypothesis | Policy gate, path handling, YAML diffing | No counterexample in 10,000 cases |
| Mutation | mutmut | `policy.py`, `actions.py` | Report surviving mutants; fix or justify each |
| Contract | pytest against the simulator and against the real services | GitHub, Argo CD, Prometheus, Loki clients | Same suite passes on both |
| Integration | pytest with the simulator | Full workflow, every terminal state | All pass |
| End to end | Playwright | Every screen, approve and reject paths, stream reconnect | No console errors |
| Adversarial | pytest | Prompt injection, malformed model output, forbidden paths, stale evidence, merge races, spoofed status | All blocked and logged |
| Security | gitleaks, bandit, pip-audit, npm audit, Trivy | Code, dependencies, images | No high or critical finding unaddressed |
| Accessibility | axe, Lighthouse | Main screens | No serious violations; score at least 90 |
| Load | Locust or k6 | API: 50 concurrent users, 20 open incidents | No errors; p95 recorded |
| Resilience | pytest plus fault injection on the control plane | Model outage, GitHub errors, Prometheus down, database locked | Fails closed every time |
| Live smoke | `tasks.py smoke` | One real repair on kind | Passes 3 times in a row |
| Fault validation | `faultlab` | 14 faults and controls | M4 DoD |
| Evaluation | `tasks.py eval-live`, `eval-offline` | Section M11 | Reported, not "passed" |

The evaluation is a measurement. It has no pass mark, and its numbers are reported whatever they are.

---

## 7. Order of work

| Order | Milestone | Needs the real cluster | Can start today |
|---|---|---|---|
| 1 | M0 | No | Yes |
| 2 | M1 | Yes | Yes, after Section 3 |
| 3 | M2 | No | Yes |
| 4 | M8 (probe, budgets, kill switch) | No | Yes |
| 5 | M3 | Yes | Yes |
| 6 | M4 | Yes | Start |
| 7 | M7 | Partly | After M2 |
| 8 | M5 | Yes | After M4 |
| 9 | M6 | Partly | After M4 |
| 10 | M9 | No | Parallel from M1 |
| 11 | M10, M11 | Yes | After M5 to M7 |
| 12 | M13 | No | Parallel from M2 |
| 13 | M12 | Yes | After M11 on Online Boutique |
| 14 | M14 | No | Last |

---

## 8. Risks

| Risk | Response |
|---|---|
| The evaluation costs more than expected | Measure after M1 and M6; caps in D-110; projected cost shown before every large batch |
| Open-weight models write poor patches | Report it as the comparison arm. The central claim is comparative (Ours against B2) |
| Rate limits or free quotas cannot cover 266 runs per model | Resumable runner; measure tokens per incident after M1; cut by decision-log entry in this order: ablations, variant 3, runs per fault, B3 |
| Laptop memory cannot hold the lab, Langfuse and a prober | Measure in M1; run Langfuse on a second machine; drop tracing before dropping the prober |
| Prior work overtakes the claim | Re-run the search before M11 and before submission |
| Faults are flaky | M4's three-in-a-row rule before any agent run |
| The author of a fix also writes its hidden test | Open decision 4 |

---

## 9. Prompts for Claude Code

**Kickoff**

```
Read docs/PLAN.md fully, starting with Section 0.2. Do not write code yet.
Reply with: (1) the project in your own words, (2) anything in the plan that is
ambiguous, contradictory or infeasible, with evidence from the code, (3) the exact
commands you will run for M0, (4) what you will not do. Then wait.
```

**Per milestone**

```
Start milestone <ID> from docs/PLAN.md. Re-read that milestone and Section 0.2.
1. List the tasks and each DoD item with the command you will use to verify it.
2. Implement in small commits. Extend existing modules; do not restructure.
3. Run every DoD check yourself, save raw output to docs/evidence/<ID>/, and run
   the full regression suite.
4. Update docs/STATUS.md and finish with the report format in Section 0.2.
Do not start the next milestone. If a DoD item cannot be met, stop, show the
evidence and propose options.
```

**Challenge (use whenever it reports success)**

```
Prove it. For each claim, show the command, the raw output, whether each component
was real or simulated, and the evidence path. List what you did not verify. Then
name three ways this could fail in a live demonstration and test one of them.
```

---

## 10. Revision 2.1: binding amendments

Claude Code reviewed v2 and found real defects. Each was checked against the code at `3376e81` and confirmed. These amendments override the text above.

### Infeasible items, fixed

**A1. M1 fault was undetectable.** With replicas at 0, desired minus available is 0, so no signal fires. This is also a product bug.
- M1 adds a fourth monitor signal, `scaled_to_zero`: a watched Deployment whose desired replicas is 0. Add a per-service allowlist for deployments that are meant to be at zero (empty by default). Add tests.
- M1 then uses automatic detection as written.

**A2. Run time was underestimated.** The verification window has a 15-minute floor outside simulation. Keep that floor: it is the masking measurement.
- New planning estimate: at least 25 minutes per run, so 266 runs is over 100 hours on one cluster. M1 measures the real figure; record it.
- Ways to fit it, in order: run on several team laptops in parallel, each with its own fork, App installation and cluster; run B0 and B1 (no model calls) unattended overnight; then the cut order in Section 8.

**A3. M4 code faults needed M5's image build.** New order:
- **M4a:** infrastructure faults F01 to F06, F14, and the benign controls.
- **M5a:** the image build workflow in the fork (M5 task 1 only).
- **M4b:** code faults F07 to F13, validated through the build pipeline.
- **M5b:** the rest of M5.
- For faults that pass through an image build, the symptom deadline and the recovery clock start when Argo CD reports the faulty revision synced, not at the commit.

**A4. M2 needed Git history and richer PRs.**
- M2 gains a first task: add read-only `GitHubClient` methods for commits touching a path, a file at a given ref, and a comparison between two refs. Contract-test them on the simulator and on GitHub.
- `set_env` and `set_image_tag` use these to check the value appeared in one of the last 20 commits of that manifest **[PROPOSAL]**.
- `revert_commit` moves wholly to M7. M2 only reserves its name in the policy schema. M7 extends `create_pull_request` to add and delete files, with tests.

**A5. No NetworkPolicy objects exist.**
- `set_netpol_rule` and F04 move to M4a and are done last.
- Add per-service NetworkPolicy objects to the fork's baseline. Use upstream's own network-policy component if the fork has one **[VERIFY]**; otherwise write minimal allow rules.
- The gate's "must be a Deployment" check becomes per action: `set_netpol_rule` accepts only `kind: NetworkPolicy`.
- If no enforcing CNI fits in memory, descope F04 by decision-log entry and propose a replacement infrastructure fault.

### Contradictions, resolved

**A6. Model for M1.** Claude, per D-107. Use a cheap-tier Claude model for the first runs. Provisional caps until M1 measures real usage **[PROPOSAL, owner may change]**: 300,000 tokens per incident, 3,000,000 tokens per day. The owner also sets a spend limit on the key in the provider console if one is offered **[VERIFY]**.

**A7. M3 and M4 ordering.**
- M3's DoD keeps the healthy-run and benign-control checks, and adds one test that a deliberately failed probe opens an incident.
- "Every fault detected" moves to the DoD of M4a and M4b.
- Replace "99th percentile over 5 trials" with: all 5 trials within 90 seconds; report the median and the maximum.

**A8. Fault injection against a protected branch.**
- Create a separate GitHub user, the **harness account [HUMAN]**, as a collaborator on the fork.
- Ruleset on `main`: PR required, required status checks, 1 approval required. The harness account is on the bypass list. The application's GitHub App is not, so it can never merge its own PR.
- Faults and resets go in as PRs opened and merged by the harness account. Faults must be written to pass the fork's CI, as real shipped bugs do.
- Fix PRs are opened by the App and approved and merged by the harness account.
- `setup-fork.py --pin` force-pushes once, before the ruleset is switched on. Never after.

**A9. Harness approval in the dashboard.** Approval sits behind a browser session, which a repository token cannot create.
- Add an evaluation mode, off by default: `EVALUATION_MODE=true` plus `EVALUATION_HARNESS_TOKEN`.
- In that mode a bearer token authenticates as a principal named `harness` with the approver role, for the review endpoints only.
- The API refuses to start in evaluation mode unless the target repository is on `EVALUATION_ALLOWED_REPOSITORIES`.
- Every harness action is written to the audit trail as `harness`. The dashboard shows an `EVALUATION` badge.

**A10. Decision log.** Seed it with D-101 to D-111, then add one entry per amendment here (D-112 onward).

### Ambiguities, settled

| Item | Ruling |
|---|---|
| README archive | Move README sections 1 to 10 (the old plan) to `docs/archive/research-plan-v1.md`. Keep section 11 (the command reference) and section 12 |
| Bootstrap in CI | `tasks.py bootstrap --no-lab` skips the kind, kubectl, Helm and Docker checks. CI uses it |
| Lint bar for M0 | Add ruff and eslint configs and reach zero errors. Add mypy config and reach zero errors in non-strict mode on `backend/app`. Record today's counts (ruff 75, mypy strict 36) as the baseline. Strict mypy is required on every new module from M2 on, and on all of `backend/app` by M13. No blanket ignores |
| "5 per fault" | Per fault, cycling through its variants. Prompts are tuned only on variants 1 and 2. Results on variant 3 are also reported separately |
| Licence | **[HUMAN]** All contributors must agree first. Until they do, add no licence file. This does not block M0 |
| Memory | Docker has 8.16 GB, the minimum. M1 measures peak use with the full lab and records it in `docs/versions.md` |
| Tool invocation | Use `uv run` everywhere. Read every `python scripts/...` in this file as `uv run python scripts/...` |
| Test count | 77 test functions is correct |
| This plan's commit | Push it through a PR before M0 starts |

### Revised order of work

M0, M1, M2, M8, M3, M4a, M5a, M4b, M7, M5b, M6, M10, M11, M13, M12, M14. M9 runs in parallel from M1.
