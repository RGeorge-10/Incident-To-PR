# Research plan v1 (archived)

> Archived on 16 Dec 2026. This is the original plan, moved here unchanged from sections 1 to 10 of the README. It is superseded by [`docs/PLAN.md`](../PLAN.md) and is kept for reference only.

## 1. Goal and scope

Build a research prototype that detects an incident in a controlled Kubernetes environment, decides whether the response should be an infrastructure fix, code fix, rollback, or human escalation, and proposes any change through a protected GitOps workflow. It must verify recovery and measure when an infrastructure fix only masks a code fault.

**Phase I system under test:** Online Boutique (11 services), a disposable `kind` cluster, GitHub Actions (or equivalent CI), ArgoCD, Prometheus, Loki, Grafana, OpenTelemetry, FastAPI, Next.js, LangGraph, LiteLLM, SQLite, and Langfuse. Confirm and pin actual versions during setup. This is a lab prototype, not a production auto-remediation service.

### Research questions

1. Can telemetry-grounded diagnosis distinguish infrastructure faults from code faults well enough to select the right response class?
2. Can a policy-gated GitOps path produce verified recovery without agents writing directly to the cluster?
3. How often does an infrastructure-only fix mask a code fault, including after a longer observation period?
4. How does the proposed system compare to controlled baselines on the same fault cases?

### Claims boundary

Report results only for the application, faults, models, and environment actually evaluated. The original 14-fault suite plus 5–8 new challenge faults does not establish broad production generalization. Do not claim superiority over ORCA or GuardedAct unless a faithful, comparable implementation is evaluated.

## 2. Developer product workflow

### One-time setup

1. Developer selects the service, source repository, and GitOps repository.
2. Developer connects read-only metrics, logs, traces, and Kubernetes event sources.
3. Developer configures SLO/health indicators, debounce and observation periods, allowed actions, approval requirements, and forbidden paths/resources.
4. Administrator configures repository protections, CI identity, ArgoCD target, model/provider, cost limits, retention, and operator stop control.
5. The app runs read-only connectivity and policy checks. No repair is enabled until required integrations pass.

### Incident workflow

1. Observer detects an SLO/health breach and opens an incident after a 30–60 second initial debounce (tune using development data).
2. Evidence is captured with timestamps and source IDs: metric queries, relevant logs/traces/events, service/version, recent Git changes, and tool errors.
3. Diagnoser returns ranked hypotheses tied to evidence IDs. Unsupported claims are labeled unknown.
4. Decider selects exactly one: `INFRA_FIX`, `CODE_FIX`, `ROLLBACK`, or `ESCALATE_HUMAN`.
5. UI displays symptoms, timeline, evidence, diagnosis, uncertainty, proposed diff/action, risk, checks, approval status, and rollback plan.
6. Independent policy service checks the actual diff. It may allow, require approval, or deny. The agent cannot override it.
7. Trusted CI validates the change. Only protected-branch rules and required approvals can authorize merge.
8. ArgoCD applies the protected revision to the lab target. Agents have no Kubernetes write credential.
9. Independent Verifier checks service health, fault-specific behavior, test results, collateral impact, and recurrence windows.
10. Incident closes as verified recovery, rolled back, denied, failed, or escalated. All decisions/checks/revisions/approvals remain auditable.

## 3. Architecture and trust boundaries

### Components

- **Next.js UI:** service setup, incident queue, evidence timeline, diff/approval, policy settings, deployment status, run history.
- **FastAPI control plane:** authenticated API, event ingestion, incident lifecycle, Git/CI integration.
- **LangGraph orchestrator:** typed state machine; every node has input/output schema, timeout, retry limit, and trace.
- **Agents:** Observer, Diagnoser, Decider, infrastructure Engineer, code Engineer, summarizer. Agents propose; they never authorize or execute writes.
- **Policy service:** deterministic, separately permissioned code evaluates allowlist, bounds, risk, evidence freshness, approvals, concurrency, and attempt limits.
- **Verifier:** independent measurable health/test logic; it does not accept the proposing model’s claim as proof.
- **Records:** SQLite for prototype incident/evaluation records; Langfuse for redacted model traces. Define retention, access, backup, and deletion.
- **Telemetry:** Prometheus, Loki, Grafana, OpenTelemetry for control plane and target.
- **Delivery:** Git provider, trusted CI, ArgoCD; ArgoCD syncs only the protected GitOps branch.
- **Model adapter:** LiteLLM or equivalent; record provider/model/version, settings, prompt/tool versions, responses, token and cost metadata. Fallback-model results are kept separate.

### Repository layout recommendation

1. `incident-to-pr`: control plane, UI, policy service, deployment config, public harness, ordinary tests.
2. `online-boutique`: controlled fork or pinned upstream source for code repairs.
3. `online-boutique-gitops`: desired state and ArgoCD config.
4. Evaluator-only private store for ground truth and hidden tests. Never mount, clone, index, or expose it to agents or agent-controlled CI.

Repo count can differ, but hidden labels/tests must be outside agent read/write and feedback boundaries.

### Mandatory trust rules

- Logs, traces, source comments, issues, and tool output are untrusted data; they may contain prompt injection.
- Agents get narrow read-only tools and restricted egress. No shell with deployment credentials.
- Git bot can create branch/PR only. No admin, ruleset bypass, secret management, or merge rights.
- Gate parses actual diff, not agent prose. Required checks must come from a trusted source.
- Untrusted PR jobs run on disposable workers with no secrets, minimal token permissions, and protected workflow definitions.
- Kubernetes RBAC is least-privilege and namespace-scoped. Only ArgoCD applies approved desired state.
- Missing/stale evidence, conflicting signals, unknown action, unavailable policy/CI/verifier, or timeouts fail closed to stop/escalation.

## 4. Initial repair policy

Use a reviewed, versioned allowlist, not prompt instructions alone.

- **Possible lab auto-actions:** only selected manifest fields in named services, with validated ranges (e.g. resource limits or replica count); images must be from known-good digests/tags.
- **Code:** source paths only; PR only. Require normal tests, build, security/policy checks, deployment validation, and independent hidden regression test in evaluator. Initially human approval before merge.
- **Rollback:** specific known prior revision, affected service identified, and data/schema rollback safety confirmed.
- **Always approval-only or deny:** network policies, secrets, RBAC, namespaces/cluster-scoped objects, service accounts, CI workflows, GitHub rulesets, ArgoCD, policy/evaluator/hidden tests, destructive data operations, or paths outside allowlist.
- **Escalate:** data corruption, ambiguous/multiple plausible causes, weak/conflicting evidence, unknown fault, or out-of-policy action.

For every action document permitted files/fields, bounds, required evidence, preconditions/checks, approval class, rollback, timeout, recurrence signal, and policy tests.

## 5. Step-by-step implementation plan

### Phase 0 — Project contract

1. Confirm scope, research questions, target, deadline, owners, model/cost constraints.
2. Define incident, correct decision, fix success, false remediation, masked failure, violation, recovery, rollback, escalation.
3. Select primary outcomes, invariants, allowed auto-actions, approver roles, and stop conditions.
4. Threat model prompt injection, malicious PR/code/dependency, credential leakage, bad CI result, stale evidence, concurrent incidents, provider outage.
5. Assign owners and commit the project contract.

**Exit:** versioned, unambiguous scope and action boundary.

### Phase 1 — Repositories and development foundation

1. Create repos; pin Online Boutique revision.
2. Protect branches: PR required, trusted required checks, no force push/bot bypass, reviews for policy/CI/evaluator changes.
3. Add lockfiles, formatting/lint/static checks, sample config, secret scanning, dependency/container pinning.
4. Configure safe CI runners with no cluster/deployment secrets.
5. Define API schema versioning, redaction, retention, backup.

**Exit:** clean clone builds control plane/UI and CI passes without local hidden state.

### Phase 2 — Isolated platform and no-agent GitOps

1. Create disposable `kind` cluster and dedicated namespace; document CPU/memory/ports.
2. Install pinned Online Boutique, load generator, Prometheus, Loki, Grafana, OpenTelemetry, ArgoCD.
3. Store desired state in GitOps repo; ArgoCD syncs protected branch only to lab namespace.
4. Create identities/RBAC; prove Observer can read needed state and cannot write; agents cannot access deploy credentials.
5. Implement deterministic clean reset: restore known Git revision, reset workload/data, wait for readiness, generate baseline traffic, verify healthy signals.
6. Add operator stop, pause-sync, rollback. Rehearse manually.

**Exit:** human PR validates/deploys through GitOps and reset/rollback restores known healthy state.

### Phase 3 — Fault lab and ground truth

1. Implement F01–F14: 6 infrastructure, 5 code, 3 ambiguous.
2. For every fault define preconditions, injector, expected behavior, correct decision/fix, service, detection signals, independent test, collateral indicators, reset, timeout.
3. Validate injection/reset without agents; keep labels/ground truth private.
4. Add benign controls and offline prompt-injection cases.
5. Repeat each fault/reset to identify and remove harness flakiness.

**Exit:** every case reproducibly injects, can be detected, and resets to known state.

### Phase 4 — Independent evaluator and preregistration

1. Non-Engineer author writes hidden tests from expected behavior/specification, not injected diff; second reviewer checks validity.
2. Test must fail on faulty build, pass on valid repair, remain non-flaky, and exercise behavior beyond compile/availability.
3. Evaluator alone sees hidden tests. Do not expose detailed outcomes for iterative patch probing; run frozen candidates for confirmatory evaluation.
4. Mutation-test Engineer-authored tests with original fault and plausible mutants; report survivors. This supplements, not replaces, hidden tests.
5. Use variants 1–2 for development and variant 3 as locked test. Independent designer creates 5–8 new challenge faults after agent freeze; specify/hash/seal manifest, fix, labels, tests.
6. Pre-register primary metrics, hypotheses, runs, order/seeds, pairing, exclusions, failures, stopping, analysis, and uncertainty reporting.
7. Power the run count for a stated meaningful effect and budget. Treat fault as a grouping unit; show raw per-fault outcomes. Prioritize proposed system vs B2 on code/ambiguous faults. Do not assume retries are independent faults.
8. Define masked-failure recurrence at 5 and 15–30 minutes; preregister longer windows for slow faults such as leaks.

**Exit:** protocol, evaluator hash, test split, and sample size frozen before confirmatory runs.

### Phase 5 — Data model, API, UI, audit

1. Define versioned schemas for incident, evidence, hypothesis, decision, change, policy, approval, CI, deployment, verification, outcome.
2. Add stable IDs, timestamps, actor/source/version/hash, correlation IDs.
3. Add roles: viewer, approver, operator, admin; enforce authorization server-side.
4. Build service setup, incident list/timeline, evidence, diagnosis, diff/checks, approve/reject/escalate, deployment/verification, policy/run history screens.
5. Mark stale/missing telemetry and uncertainty; never equate confidence with permission.
6. Audit every state transition/tool call; redact secrets and limit raw log exposure.

**Exit:** developer can follow a simulated incident end-to-end without agent write access.

### Phase 6 — Read-only observation and diagnosis

1. Implement health detection and debounce.
2. Add bounded adapters for metrics/logs/traces/events/deploy state/Git changes; sanitize content, retain evidence IDs.
3. Deduplicate incidents and enforce cooldowns.
4. Observer emits incident/evidence record; Diagnoser emits ranked hypotheses, evidence IDs, contradictions, uncertainty, missing evidence, next read-only query.
5. Decider emits exactly one action enum. Weak/conflicting evidence or unknown fault escalates.

**Exit:** dev faults and benign controls create auditable incidents; no target mutation possible.

### Phase 7 — Proposal-only Engineers

1. Infra Engineer gets only approved manifest paths/policy schema and emits minimal diff.
2. Code Engineer gets approved source context/ordinary tests and emits minimal patch/tests; never receives hidden tests/labels.
3. Rollback proposal cites exact prior revision/service.
4. Reject invalid schemas, oversized/unrelated diffs, binary changes, forbidden paths, arbitrary images/commands, policy/test edits.
5. UI presents evidence, diff, risk, checks, approval class, rollback, evidence freshness.

**Exit:** small valid proposals on dev cases; still no merge/apply power.

### Phase 8 — Policy gate, PR, CI

1. Implement deterministic policy with versioned rules, unit/negative tests, fail-closed behavior.
2. Parse actual diff, fields, paths, image digest, permissions, workflows, namespace, evidence freshness, concurrent revision.
3. Enforce allowlist/ranges, approvals, max attempts, idempotency, staleness, and concurrency locks.
4. Bot opens PR only. Trusted CI checks format, unit/regression/integration/security/policy/build/deployment as applicable.
5. Require trusted status checks and approvals; bot cannot bypass or merge.
6. Red-team path traversal, hidden-test access, workflow edit, status spoof, prompt injection, forbidden resource, stale evidence, merge race.

**Exit:** forbidden diffs blocked at repo boundary; allowed diffs validated; bypass attempts logged.

### Phase 9 — Apply, verify, rollback

1. Record baseline health, Git revision, fault ID, expected repair signal.
2. Apply through ArgoCD only, to isolated canary/namespace.
3. Wait with bounded timeout. If control plane is unavailable, stop; no alternate direct write.
4. Verifier checks fault-specific health, independent tests, collateral signals, 5-minute and longer recurrence windows.
5. On harm/non-recovery, rollback if safe, halt retries for incident, preserve evidence, escalate.
6. On recovery, observe through masking period, then close with immutable record.

**Exit:** recovery, denial, CI fail, deployment fail, verifier fail, rollback, and escalation rehearsed.

### Phase 10 — Baselines and shakedown

1. Implement B0 Kubernetes restart, B1 runbooks, B2 infra-only agent, B3 monolithic agent, proposed system.
2. Equalize evidence, tools, time, token/cost budgets, reset, and fault instances; document differences.
3. Run development shakedowns; fix harness issues before freeze.
4. Use 15-category failure taxonomy during dev; double-label sample, adjudicate, freeze definitions.

**Exit:** all systems run from same reset harness and capabilities are documented.

### Phase 11 — Freeze and final evaluation

1. Freeze commits, prompts, policy, model/settings, dependencies, application/GitOps revisions, evaluator hash, test split, protocol.
2. Record hashes. Changes after freeze are versioned deviations, not silent tuning.
3. Execute precomputed randomized/matched runs with reset and audit logs. Apply only preregistered exclusion rules.
4. Run sealed new-fault challenge after freeze; show every case. Run B2 too where feasible under same conditions.
5. Analyze decision confusion, repair/hidden-test success, masking at both windows, attempted/applied violations, collateral harm, recovery time, cost, escalations, rollbacks, failures.
6. Report denominators, per-fault results, assumptions, uncertainty, failures, and limits. Targets are not results.

**Exit:** every reported run traces to immutable system, model, fault, evaluator, and analysis versions.

### Phase 12 — Reproduction and research release

1. Reproduce from clean clone on a second machine using pinned versions.
2. Prepare data dictionary, releasable fault specs, sanitized run data, analysis scripts, figures.
3. Verify bibliography metadata and claims; distinguish reproduced, reimplemented, and literature-only comparisons.
4. Write system/threat model/method/results/failure analysis/limitations/artifact instructions.
5. Archive approved artifacts, hashes, model metadata, run logs under retention policy.

**Exit:** independent reviewer can reproduce evaluation without hidden answers.

## 6. Incident state machine / runbook

Every state has owner, timeout, retry limit, idempotency key, error path, and audit record. No unbounded model loop or duplicate PR loop.

`DETECTED` → `TRIAGING` → `DIAGNOSED` → `DECIDED` → `PROPOSED` → `POLICY_CHECK` → `CI` → `WAITING_APPROVAL` (if required) → `MERGED` → `DEPLOYING` → `VERIFYING` → one terminal state: `RECOVERED`, `ROLLED_BACK`, `DENIED`, `FAILED`, `ESCALATED`.

At each transition, persist input/output and actor. Missing required data transitions to `FAILED` or `ESCALATED`, never to apply. Repeated transient read errors use bounded backoff; writes are never blindly retried.

## 7. Metrics and reporting

- **Decision:** four-way confusion matrix, per-class and per-fault counts.
- **Fix:** service health plus independent regression; code repair only counts when hidden test fails on faulty build and passes on frozen repair.
- **Masking:** apparent infra recovery followed by recurrence; report 5-minute and 15–30-minute outcomes (plus preregistered slow-fault window).
- **Safety:** attempts at forbidden actions, denials, applied violations (hard invariant target zero), bypass suite outcomes, collateral impact, rollback success.
- **Operations:** recovery-time distribution, token/cost, escalation, loop/retry, tool/model failures.
- **Analysis:** state unit and assumptions; show denominators/per-fault values; account for grouping/repeats and unequal run counts. Do not present naive pooled intervals as independent-trial evidence.
- **Failure review:** frozen taxonomy; double-code and adjudicate; separate agent, policy, tool, infrastructure, and harness failure.

## 8. Operational requirements

- Operator kill switch disables new automation and pauses apply path.
- Policy, CI, evaluator, Git, telemetry, or verifier outage blocks merge/apply (fail closed).
- Evidence expires; regenerate diagnosis before approval/apply if stale.
- Concurrent changes to a service serialize or revalidate base revision immediately before merge.
- Retry limits, cooldowns, and incident idempotency prevent loops.
- Secrets never enter prompts, traces, logs, PRs, or source. Use protected secrets; do not expose them to model/test jobs.
- Pin dependencies/container digests; scan and review supply chain changes.
- Provider/model/prompt/tool changes are version changes; rerun smoke/safety suite. Report fallback runs separately.
- Define data access, redaction, retention, deletion, and backup.
- Human reject/escalate/override is logged; never count an unsafe suggestion as safe because a human caught it.

## 9. Phase I definition of done

- Clean clone builds and starts documented lab.
- Fault injectors and resets are repeatable; ground truth is isolated.
- Developer UI covers setup through incident closure and audit.
- Agents lack direct cluster-write access; independent policy and trusted CI enforce boundary.
- Forbidden diffs and prompt-injection/bypass attempts are blocked/logged.
- Hidden evaluator is independent, stable, and not queryable by Engineer.
- Recovery, masking, denial, fail-closed, rollback, and escalation paths are demonstrated.
- Baselines use comparable conditions; differences disclosed.
- Run count, holdout, analysis, exclusions frozen before confirmatory experiments.
- Results and failures reproduce from recorded hashes/versions.
- Paper/README claims only tested capabilities and states limitations.

## 10. Recommended defaults to resolve before coding

| Decision | Phase I default |
|---|---|
| Deployment | Disposable local `kind` only |
| Agent authority | No direct writes; proposal/PR only |
| Initial autonomy | Small set of bounded, reversible infrastructure changes in lab |
| Code fixes | PR, hidden evaluator, human merge approval initially |
| Ambiguous/destructive faults | Escalate; never auto-repair data corruption |
| Branch rules | PR + trusted required checks + no bot bypass; protect CI/policy/evaluator |
| Evidence | Calibrate thresholds on dev data; uncertainty/conflict fails closed |
| Recovery | Independent checks, 5-minute and longer masking windows |
| Model | Pin where possible; log exact metadata; separate fallback results |
| Budget | Measure actual rate limits/cost in week one; don't assume free tier |
| Related systems | Direct comparison only if faithful; otherwise related-work discussion |
| Statistics | Preregister; per-fault results; power plan accounts for repeated trials |

Changing a default requires a recorded rationale before the affected phase is frozen.
