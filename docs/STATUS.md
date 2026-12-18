# Status

Updated 17 Dec 2026. Status values are defined in [`PLAN.md`](PLAN.md), Section 0.2. `VERIFIED` means the checks were run and their raw output is under `docs/evidence/<milestone>/`.

M0 was verified on the simulator. M1 results are from the real kind cluster, real Argo CD, the owner's fork on GitHub and a real Claude model, unless a line says otherwise.

| Milestone | Status | Note |
|---|---|---|
| M0 Baseline and guardrails | `VERIFIED` | All five tasks are done and all three completion checks pass, with evidence. Caveat: `tasks.py lab-up` itself has not been run; on 17 Dec 2026 `lab-up.ps1` was run directly and succeeded (`evidence/M1/lab-up.txt`). |
| M1 First real repair | `IN_PROGRESS` | Real cluster, real Argo CD, real fork, real model. The monitor detected `currencyservice` scaled to zero 50 s after the fault commit. After three product fixes (D-130, D-131) the analysis proposes the correct one-line fix: 4 of 5 runs on `claude-haiku-5-5`, 5 of 5 on `claude-sonnet-5-5`. RBAC check passed. On 18 Dec `tasks.py reset` and `tasks.py smoke` were added and run twice. Run 1 was escalated (fixed, D-133). In run 2 the application opened fix PR #1 on the fork, the harness merged it, Argo CD deployed it and the service recovered. **Not done:** no incident has reached `verified`. The fork has no CI for manifest changes, so the verifier's CI gate blocks; adding that workflow to the fork and its `baseline` tag is waiting for the owner. The completion check (three verified runs in a row) is not met. Numbers: [`results/real-lab-2026-12-17.md`](../results/real-lab-2026-12-17.md). |
| M2 Typed actions and policy v3 | `VERIFIED` | Simulator and unit level, which is all M2 asks for. Five typed actions (`set_replicas`, `set_memory_limit`, `set_cpu_limit`, `set_env`, `set_image_tag`); the model names an action and the code edits the manifest. Gate `v3` reads `policy/policy.yaml`, re-derives the changed fields and denies anything undeclared. 100% branch coverage on `policy.py` and `actions.py`; 10,000 property-test examples without a counterexample; 67 adversarial change sets, all denied; the Git-history contract passes on the simulator and on the real fork. On 18 Dec a real run confirmed it end to end up to review: `claude-haiku-5-5` declared `set_replicas: 1`, the code produced the one-line patch and gate `v3` passed it (`evidence/M2/real-replicas-demo.json`). **Not verified:** the other four actions on the real cluster with a real model (harness ready: `tasks.py smoke -- --fault memory|cpu|env|image`); mutation testing (test matrix, later). `set_netpol_rule` moves to M4a (A5) and `revert_commit` to M7 (A4); both names are reserved and refused. Evidence: `evidence/M2/`. |
| M8 Cost, quota and operations | `IMPLEMENTED_UNVERIFIED` | Done, tested on the simulator: every model call recorded with the provider's token counts; caps per incident and per day (D-128) halt the analysis; a rate-limited provider falls back or escalates; local per-minute quota tracker; kill switch (API and a dashboard card) that refuses new work and stops a running analysis in under 5 s; `tasks.py probe` wrote `docs/provider-limits.md` from the real Anthropic API. **Not done:** Langfuse (deferred, D-137); the per-evaluation cap and projected-cost prompt (M11); the kill switch has not been used during a real incident or clicked in a browser. Measured tokens per real incident so far: 7,233 to 13,627 (`results/real-lab-2026-12-17.md`). |
| M7 Rollback and escalation | `IMPLEMENTED_UNVERIFIED` | On the simulator: ROLLBACK builds a revert of one named commit in code and sends it through the gate, review and pull-request path; every escalation stores a briefing (shown on the incident page); a merged fix that is still unhealthy after twice the window gets exactly one revert proposal, then escalation. Gate coverage stays 100%. **Not done:** the completion checks need faults F13 and F14 on the real cluster (M4, M5); reverting commits that add or delete files (D-139). |
| M6 Diagnoser with change history | `IN_PROGRESS` | Done on the simulator: prompts live in `prompts/<name>_v1.txt` with a changelog, the version is recorded on every model call, released prompt files are pinned by hash, and a malformed model reply gets one repair request and then fails closed. Brought forward earlier: the last three commits of the service manifest as evidence (D-130). **Not done:** the read-only tools and the 12-call tool loop (tasks 1 and 2), the provider's structured-output mode, and every completion check (offline replay, the 80% gate, 15 injection cases), which need the fault lab. |
| M3 Detection of errors and slowness | `IN_PROGRESS` | Built and deployed on the real cluster: the journey prober (six journeys, scraped every 10 s), `config/slo.yaml`, monitor signals `slo_success_breach`, `slo_latency_breach` and `image_pull_failure`, and a verifier that also requires the journey to stay inside its objective. Simulator tests pass, including the deliberately failed probe (A7). **Not done:** the completion checks (three 60-minute healthy runs with zero incidents, the benign controls); OpenTelemetry was not evaluated (D-141). |
| M4, M5, M9 to M14 | `NOT_STARTED` | |

## M0 in detail

| Item | Result | Evidence |
|---|---|---|
| Regression baseline before any change: 143 backend tests, typecheck, build, browser smoke test | Passed | `evidence/M0/baseline-*.txt` |
| `scripts/tasks.py`: bootstrap, test, lint, typecheck, sim, e2e, evidence, lab-up, lab-down | Implemented; `lab-up` delegates to the PowerShell script and was not run | `evidence/M0/final-*.txt` |
| `tasks.py reset` and `smoke` | Stubs that refuse: they are M1 work | |
| ruff: 75 findings at the start, 0 now | Passed | `evidence/M0/final-lint.txt` |
| mypy non-strict on `backend/app`: 24 at the start, 0 now (strict: 36 at the start, not required yet) | Passed | `evidence/M0/final-typecheck.txt` |
| eslint: 9 findings at the start, 0 now | Passed | `evidence/M0/final-lint.txt` |
| Pre-commit: gitleaks, ruff, mypy and tsc, eslint, prettier | Passed on all files | |
| Prettier (D-123): 39 files formatted in one commit, then enforced in pre-commit, `tasks.py lint` and CI. Every YAML and JSON file parses to identical data before and after | Passed | `evidence/M0/prettier-*.txt` |
| A commit containing a fake key is blocked | Passed | `evidence/M0/dod-fake-key-blocked.txt` |
| The context guard refuses a wrong kube context | Passed (exit 2 is the refusal) | `evidence/M0/dod-context-guard-refuses-fake-context.txt` |
| `bootstrap --no-lab` and `test` on Windows | Passed locally | `evidence/M0/final-bootstrap.txt`, `final-backend-tests.txt` |
| `bootstrap --no-lab`, `lint`, `typecheck`, `test` and the dashboard build on Linux and Windows in CI | Passed on the second run. The first Linux run failed: ruff's `EXE001` (shebang without the executable bit) is only checked on POSIX; fixed by marking the five scripts executable in git | `evidence/M0/ci-matrix.txt` |
| Full regression after all changes, and again after formatting: 143 backend tests, browser smoke test | Passed | `evidence/M0/final-*.txt`, `prettier-*.txt` |
| README sections 1 to 10 archived | Done | `docs/archive/research-plan-v1.md` |
| `LICENSE` | Not added, by ruling (D-122) | |

## Open items for the owner

1. Allow a CI workflow for `deploy/online-boutique/` to be pushed to the fork and the `baseline` tag moved onto it. Without it no run can reach `verified`.
2. Still open from PLAN Section 3: GitHub App, harness account, evaluator repository, branch protection on the fork. Approve D-129 to D-135.
3. Get every contributor's agreement on a licence.

## Risks

- `eslint` 9.39.5 is reported by npm as no longer supported. `eslint-config-next` 16.5.2 installed it; ESLint 10 was not tried.
- `mypy`, `pre-commit` and `pytest` are not version-pinned, so CI can change behaviour when they release.
- Four of the lint suppressions are in the dashboard's polling code and should disappear in M9.
- `bootstrap` creates `.env` from the template when it is missing. It is git-ignored and holds no credentials.
