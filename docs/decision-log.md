# Decision log

Every change to scope, thresholds, fault definitions or the order of work in [`PLAN.md`](PLAN.md) is recorded here. An entry is **Approved** only when the owner has agreed to it; **Proposed** entries are not binding yet.

## Decisions from the plan (Section 2)

| ID | Date | Status | Decision |
|---|---|---|---|
| D-101 | 16 Dec 2026 | Approved | Keep the single-repository layout. |
| D-102 | 16 Dec 2026 | Approved | The application never merges. In evaluation, a separate harness identity approves and merges through its own credentials. |
| D-103 | 16 Dec 2026 | Approved | Infrastructure fixes are typed actions, not free YAML rewrites. |
| D-104 | 16 Dec 2026 | Approved | Policy lives in a versioned `policy/policy.yaml`, enforced in code, on a protected path. |
| D-105 | 16 Dec 2026 | Approved | Faults are injected as Git commits to the fork. Chaos Mesh is used only for benign controls. |
| D-106 | 16 Dec 2026 | Approved | Ground truth and hidden tests live in a private repository the application's GitHub App is never installed on. |
| D-107 | 16 Dec 2026 | Approved | Primary model: a Claude model through the owner's API key, via LiteLLM. Open-weight models are the comparison arm, not an in-run fallback. |
| D-108 | 16 Dec 2026 | Approved | Add Python equivalents for every PowerShell script. |
| D-109 | 16 Dec 2026 | Approved | Generalisation is tested on at least two more applications (M12). |
| D-110 | 16 Dec 2026 | Approved | Spend caps are enforced in code: per incident, per day and per evaluation. A breached cap halts the run. |
| D-111 | 16 Dec 2026 | Approved | Model identifiers are pinned per evaluation batch and recorded with the date. The judge model is from a different provider than the model under test. |

## Revision 2.1 amendments (Section 10)

| ID | Date | Status | Amendment | Decision |
|---|---|---|---|---|
| D-112 | 16 Dec 2026 | Approved | A1 | M1 adds a `scaled_to_zero` monitor signal with a per-service allowlist (empty by default), then uses automatic detection. |
| D-113 | 16 Dec 2026 | Approved | A2 | Planning estimate is at least 25 minutes per run, over 100 hours for 266 runs. The 15-minute verification floor stays. M1 measures the real figure. |
| D-114 | 16 Dec 2026 | Approved | A3 | M4 and M5 are split: M4a (infrastructure faults, F14, controls), M5a (image build), M4b (code faults), M5b (rest of M5). For faults that pass through an image build, clocks start when Argo CD reports the faulty revision synced. |
| D-115 | 16 Dec 2026 | Approved | A4 | M2 first adds read-only `GitHubClient` history methods. `set_env` and `set_image_tag` check the last 20 commits of the manifest. `revert_commit` moves to M7. |
| D-116 | 16 Dec 2026 | Approved | A5 | `set_netpol_rule` and F04 move to M4a and are done last. NetworkPolicy objects are added to the fork's baseline. The Deployment-only check becomes per action. F04 is descoped by log entry if no enforcing CNI fits in memory. |
| D-117 | 16 Dec 2026 | Approved | A6 | M1 uses a cheap-tier Claude model. Provisional caps: 300,000 tokens per incident and 3,000,000 per day. **The API key is not used until the owner confirms the caps.** |
| D-118 | 16 Dec 2026 | Approved | A7 | M3's completion checks keep the healthy-run and benign-control checks and add a failed-probe test. "Every fault detected" moves to M4a and M4b: all 5 trials within 90 seconds, reporting the median and the maximum. |
| D-119 | 16 Dec 2026 | Approved | A8 | A separate harness GitHub account is on the fork ruleset's bypass list; the application's App is not. Faults, resets and merges go through that account. `setup-fork.py --pin` force-pushes once, before the ruleset is switched on. |
| D-120 | 16 Dec 2026 | Approved | A9 | An evaluation mode, off by default, lets a bearer token act as the `harness` approver on the review endpoints only, restricted to allowlisted repositories and written to the audit trail. |
| D-121 | 16 Dec 2026 | Approved | A10 | This log is seeded with D-101 to D-111 and one entry per amendment. |
| D-122 | 16 Dec 2026 | Approved | Rulings table | Archive README sections 1 to 10; `bootstrap --no-lab` for CI; zero ruff, eslint and non-strict mypy errors in M0, with strict mypy on new modules from M2 and on all of `backend/app` by M13; "5 per fault" cycles through variants; no licence file until all contributors agree; `uv run` everywhere; revised order of work. |

## Raised during M0

| ID | Date | Status | Decision | Reason |
|---|---|---|---|---|
| D-123 | 17 Dec 2026 | Approved | Format the existing ts, tsx, css, json and yaml files with prettier in one dedicated commit after M0's pull request merges, then enforce prettier in pre-commit and in the `lint` task. Vendored, generated and evidence files are excluded. | M0 lists prettier. One dedicated commit keeps the reformat out of every other diff. With `endOfLine: auto` it touched 39 files; every YAML and JSON file parses to identical data before and after. |
| D-124 | 17 Dec 2026 | Approved | Accept 21 per-line lint suppressions, each with a stated reason. | 14 `BLE001` (deliberate fail-closed `except Exception` around external reads), 1 `TRY004` (pydantic turns `ValueError` into a 422; `TypeError` would be a 500), 4 `react-hooks/set-state-in-effect` (the dashboard's polling loads, replaced by the event stream in M9), 2 Next.js navigation rules (links to API routes that redirect to GitHub). No rule is disabled globally and no file is excluded. Narrowing the catches or rewriting the polling would change behaviour, which is outside M0. |
| D-125 | 17 Dec 2026 | Approved | CI is one job on an Ubuntu and Windows matrix, driven by `scripts/tasks.py`, replacing the separate `backend` and `frontend` jobs. | Needed for the M0 completion check. Any branch-protection rule that names the old job names must be updated. `main` is not protected today. |
| D-126 | 17 Dec 2026 | Approved | `k8s-connected-up.ps1` copies `LLM_API_KEY` and `LLM_MODEL` from the environment or `.env` into the `incident-to-pr-secrets` Kubernetes Secret of the project's kind cluster, as it already does for `DASHBOARD_SETUP_TOKEN`. | The owner keeps the key in `.env`, not in the dashboard. PLAN Section 3 allows either. The key stays on the owner's machine; the script prints only the names it stored, never a value. |
| D-127 | 17 Dec 2026 | Approved | Add a startup probe (5 s period, 30 failures) to `emailservice` in the fork baseline and in `lab/gitops/online-boutique/`. Limits and the liveness probe are unchanged. | On the owner's machine the pod was CPU-throttled in 1,842 of 1,996 periods at its 200m limit and killed by the liveness probe at about 19 s, before it listened; 0 OOM kills. Pushed to the fork as `a1ec58a` on the owner's instruction. Recovery on the cluster is UNVERIFIED: Docker stopped before the check finished. `scripts/prepare-gitops.py` regenerates this file from the vendored manifest and would drop the probe. |
| D-128 | 17 Dec 2026 | Approved | The owner confirmed the provisional caps in D-117: 300,000 tokens per incident, 3,000,000 per day. | Confirmed in session before the first model call. The caps are not yet enforced in code (M8); until then model calls are made by hand, one incident at a time. |
| D-129 | 17 Dec 2026 | Proposed | `frontend-external` is a NodePort Service, not a LoadBalancer, in the fork baseline (`c72b4ae`) and in `lab/gitops/`. | kind has no load balancer, so the Service stayed pending and Argo CD reported the application as Progressing forever. Verification requires Healthy, so no repair could have been verified. After the change Argo CD reports Synced and Healthy. |
| D-130 | 17 Dec 2026 | Proposed | Evidence gains a `gitops_history` source: the last three commits that changed the service's manifest, each with its patch, read through a new read-only `GitHubClient.recent_changes` (part of A4 and M6, brought forward). Kubernetes events now carry `last_seen` and `count`. | On the first real run the model saw the scale-to-zero but could not say what caused it and asked for Git history; untimestamped events also made old probe failures look related. Commit messages and patches are untrusted data, like all evidence. |
| D-131 | 17 Dec 2026 | Proposed | The diagnoser prompt defines INFRA and CODE; the decider prompt says what each action does. | The terms were undefined. On the real run the model labelled a manifest change CODE and chose ROLLBACK, which is not implemented until M7. Tuned on one fault (replicas set to 0); no threshold or guard changed. |
| D-132 | 17 Dec 2026 | Proposed | The first-run GitHub App screen is not shown when the dashboard is on loopback, sign-in is not required and `GITHUB_TOKEN` is set. `scripts/dev.py` and `tasks.py dev` run the API and dashboard against the real lab through `uv`. | The API already honoured the token in that case, but the dashboard still blocked on GitHub App setup. `dev.ps1` needs a `.venv` this project no longer creates. |
