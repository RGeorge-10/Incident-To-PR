# Status

Updated 17 Dec 2026. Status values are defined in [`PLAN.md`](PLAN.md), Section 0.2. `VERIFIED` means the checks were run and their raw output is under `docs/evidence/<milestone>/`.

M0 was verified on the simulator. M1 results are from the real kind cluster, real Argo CD, the owner's fork on GitHub and a real Claude model, unless a line says otherwise.

| Milestone | Status | Note |
|---|---|---|
| M0 Baseline and guardrails | `VERIFIED` | All five tasks are done and all three completion checks pass, with evidence. Caveat: `tasks.py lab-up` itself has not been run; on 17 Dec 2026 `lab-up.ps1` was run directly and succeeded (`evidence/M1/lab-up.txt`). |
| M1 First real repair | `IN_PROGRESS` | Real cluster, real Argo CD, real fork, real model. The monitor detected `currencyservice` scaled to zero 50 s after the fault commit. After three product fixes (D-130, D-131) the analysis proposes the correct one-line fix: 4 of 5 runs on `claude-haiku-5-5`, 5 of 5 on `claude-sonnet-5-5`. RBAC check passed. **Not done:** no fix PR has been approved, merged or verified yet, so the M1 completion checks are not met. Numbers: [`results/real-lab-2026-12-17.md`](../results/real-lab-2026-12-17.md). |
| M2 to M14 | `NOT_STARTED` | |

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

1. Approve, open and merge the waiting `currencyservice` fix so recovery can be verified (the application never merges).
2. Still open from PLAN Section 3: GitHub App, harness account, evaluator repository, branch protection on the fork. Approve D-129 to D-132.
3. Get every contributor's agreement on a licence.

## Risks

- `eslint` 9.39.5 is reported by npm as no longer supported. `eslint-config-next` 16.5.2 installed it; ESLint 10 was not tried.
- `mypy`, `pre-commit` and `pytest` are not version-pinned, so CI can change behaviour when they release.
- Four of the lint suppressions are in the dashboard's polling code and should disappear in M9.
- `bootstrap` creates `.env` from the template when it is missing. It is git-ignored and holds no credentials.
