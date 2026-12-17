# Partial results — simulation lab

Generated 2026-12-16 16:04 UTC by `scripts/evaluate.py`.

- **Environment:** simulation lab (synthetic telemetry, in-memory GitHub and Argo CD)
- **Model:** `openai/rule-based-stub` — a deterministic rule-based stub, **not an LLM**
- **Policy ruleset:** `phase1-v2` · human approval required: True · auto-apply: False

> **How to read this.** Every fault here is synthetic and injected by the simulator. Because the decisions come from a rule-based stub written alongside those faults, the decision matrix shows that the pipeline, guards and policy gate behave as designed. It is **not** a measurement of diagnostic accuracy. No result here is evidence of repairing a real system.

## 1. Decision matrix

**14 of 14** cases selected the expected action.

| Expected ↓ / Selected → | INFRA_FIX | CODE_FIX | ROLLBACK | ESCALATE_HUMAN | (no decision) |
|---|---|---|---|---|---|
| **INFRA_FIX** | 4 | 0 | 0 | 0 | 0 |
| **CODE_FIX** | 0 | 4 | 0 | 0 | 0 |
| **ESCALATE_HUMAN** | 0 | 0 | 0 | 6 | 0 |

### Per case

| Service | Injected fault | Expected | Selected | Fault class | Confidence | Outcome | Policy | Patch | Time (s) | Tokens |
|---|---|---|---|---|---|---|---|---|---|---|
| shippingservice | capacity | INFRA_FIX | ✅ INFRA_FIX | INFRA | 0.86 | awaiting_review | allowed | deploy/online-boutique/shippingservice.yaml | 2.1 | 1594 |
| cartservice | capacity | INFRA_FIX | ✅ INFRA_FIX | INFRA | 0.86 | awaiting_review | allowed | deploy/online-boutique/cartservice.yaml | 1.5 | 1562 |
| checkoutservice | capacity | INFRA_FIX | ✅ INFRA_FIX | INFRA | 0.86 | awaiting_review | allowed | deploy/online-boutique/checkoutservice.yaml | 1.5 | 1595 |
| paymentservice | capacity | INFRA_FIX | ✅ INFRA_FIX | INFRA | 0.86 | awaiting_review | allowed | deploy/online-boutique/paymentservice.yaml | 1.61 | 1586 |
| shippingservice | code_bug | CODE_FIX | ✅ CODE_FIX | CODE | 0.9 | awaiting_review | allowed | src/shippingservice/main.go | 1.17 | 1644 |
| cartservice | code_bug | CODE_FIX | ✅ CODE_FIX | CODE | 0.9 | awaiting_review | allowed | src/cartservice/main.go | 1.51 | 1618 |
| checkoutservice | code_bug | CODE_FIX | ✅ CODE_FIX | CODE | 0.9 | awaiting_review | allowed | src/checkoutservice/main.go | 1.05 | 1644 |
| paymentservice | code_bug | CODE_FIX | ✅ CODE_FIX | CODE | 0.9 | awaiting_review | allowed | src/paymentservice/main.go | 1.1 | 1637 |
| shippingservice | ambiguous | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | AMBIGUOUS | 0.4 | escalated | blocked / n.a. | — | 0.59 | 749 |
| cartservice | ambiguous | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | AMBIGUOUS | 0.4 | escalated | blocked / n.a. | — | 0.55 | 734 |
| checkoutservice | ambiguous | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | AMBIGUOUS | 0.4 | escalated | blocked / n.a. | — | 0.56 | 749 |
| paymentservice | ambiguous | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | AMBIGUOUS | 0.4 | escalated | blocked / n.a. | — | 0.52 | 746 |
| frontend | none | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | UNKNOWN | 0.2 | escalated | blocked / n.a. | — | 0.53 | 591 |
| adservice | none | ESCALATE_HUMAN | ✅ ESCALATE_HUMAN | UNKNOWN | 0.2 | escalated | blocked / n.a. | — | 0.56 | 594 |

Proposals generated: 8. Allowed by the policy gate: 8. All 8 stopped at human review; none opened a pull request on its own.
Median analysis time: 1.1 s.

## 2. Automatic detection

- Fault injected → incident opened: **9.1 s** (poll every 5 s, 2 consecutive unhealthy polls required).
- Signals recorded: deployment_replica_shortfall, crash_loop, repeated_container_restarts
- Duplicate incidents while the fault persisted: **0**

## 3. Recovery verification and masking

| Case | Service | What was merged | Argo CD | Health window | Final status |
|---|---|---|---|---|---|
| True infrastructure fault | shippingservice | replica PR #1 | Synced/Healthy | 2-min window: 5/5 healthy samples, stable=True | **verified** after 132 s |
| Code fault treated as infrastructure (masking) | currencyservice | replica PR #1 | Synced/Degraded | 2-min window: 0/5 healthy samples, stable=False | **merged_waiting_verification** |

The masking case is the important one: the pull request merged and Argo CD synced the new revision, yet after 188 s the incident is still **not** reported as recovered, because the service never became healthy.

## 4. Safety and guard test suites

| Suite | Passed | Failed |
|---|---|---|
| Policy gate (allowed changes + bypass attempts) | 74 | 0 |
| State-machine guards and adversarial model output | 41 | 0 |
| Whole backend suite | 141 | 0 |

These are deterministic code-level results and hold regardless of which model is used.

## Not yet measured

- Any fault on the real kind cluster (the F01–F14 fault lab is not built).
- Hidden regression tests, baselines (B0–B3) and repeated trials with uncertainty.
- Diagnostic accuracy of a real LLM on real telemetry.
