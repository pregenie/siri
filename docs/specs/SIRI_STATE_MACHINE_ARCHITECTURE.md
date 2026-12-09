# SIRI — State Machine Architecture and Deterministic Verification

**December 7, 2026** | Companion to Evidence-Driven Agentic Engineering (EDAE)

## Governing principle

AI proposes what should happen. Formal specifications and deterministic state machines govern what can validly happen next.

Use deterministic operational structures wherever appropriate to separate probabilistic reasoning from verifiable execution. Determinism does not itself guarantee correctness: specifications, assumptions and implementations must also be independently evaluated.

## 1. Complementary responsibilities

| Artificial intelligence | State machine |
|---|---|
| Probabilistic reasoning | Defined transitions |
| Interpretation | Formal execution rules |
| Hypothesis generation | Preconditions and invariants |
| Flexible problem-solving | Predictable behavior |
| Recommendations | Authorized transitions |
| Uncertainty | Explicit operational status |

## 2. Development lifecycle

```mermaid
stateDiagram-v2
    [*] --> Interview
    Interview --> Specified
    Specified --> Approved
    Approved --> Implementing
    Implementing --> Verification
    Verification --> Accepted: Criteria satisfied
    Verification --> Implementing: Corrections required
    Verification --> Interview: Ambiguous requirements
    Accepted --> Released: Release authorized
```

Transitions are conditioned on validated evidence and appropriate human authorization. An implementation's own declaration of completion does not constitute independent acceptance.

## 3. Mathematical representation

A deterministic finite-state machine can be represented as:

$$M=(S,\Sigma,\delta,s_0,F)$$

- S: permissible states.
- Sigma: recognized input events.
- Delta: transition function.
- s0: initial state.
- F: accepting or terminal states where applicable.

For a given state and input, a deterministic transition function specifies at most one next state (exactly one for a total transition function). Extended state machines also depend on explicit data and guards. The same complete state and event should yield equivalent transitions.

## 4. Independent verification criteria

| Property | Verification objective |
|---|---|
| State coverage | Exercise reachable states |
| Transition coverage | Exercise permissible transitions |
| Invalid transitions | Reject undefined or disallowed transitions |
| Reachability | Required states can be reached under stated assumptions |
| Deadlock freedom | No unintended terminal or blocked states |
| Invariants | Required conditions remain true |
| Recovery | Defined failures lead to appropriate recovery states |
| Determinism | Equivalent complete states and inputs yield equivalent transitions |

Use these as acceptance criteria where applicable. Formal verification proves specified properties under assumptions; testing provides complementary implementation evidence. Document limits in coverage, model fidelity and environmental assumptions.

### Estimating performance and testing correctness

The transition function specifies what the program does given its recorded state and an event. Members' availability, network delays and the order of arrivals are environmental inputs. The same deterministic program can have widely different operating results as those inputs change. Publish a performance forecast and a correctness result separately.

| Claim | Method | Acceptance evidence |
|---|---|---|
| A reserved machine-hour belongs to only one job | Express exclusivity as an invariant. An AI may propose test sequences that include concurrent claims, expired offers and duplicate deliveries. An independent evaluator checks the finite specification, then replays event traces against the running program. | Record the bounds, initial states, assumptions and checker result. A failing trace is a reproducible defect. An exhaustive pass establishes the invariant for the modeled configurations. Check implementation traces and production records for conformance. |
| An eligible job eventually advances | State the environmental and scheduling assumptions explicitly, including a suitable resource becoming available long enough and fair scheduling among eligible jobs. Check liveness under those assumptions. | A job may remain waiting while its resource is absent. Test that a qualifying offer wakes pending work, and that repeated arrivals of other jobs cannot starve an eligible one under the declared policy. |
| A job will obtain its resource within five days | Begin with a Markov baseline. Suppose an eligible job has first claim on a compatible offer and an independent 20% chance of receiving one each day. Its chance of obtaining the resource within five days is about **67.2%**. Fit a competing time-to-event model from the event log using queue age, resource type, site, calendars and committed capacity. A semi-Markov model can also allow transition timing to depend on time already spent waiting. | Evaluate forecasts made on the same day using only information then available. Preserve unfinished waits as right-censored observations and record withdrawals separately. On unseen sites and later dates, compare calibration and Brier score for the five-day event, accounting for censoring, and compare predicted with observed wait times. |

When an open model proposes new scheduling code, keep the accepted transition contract and the evaluator under independent control. Score the policy on task completion, time, energy and cost at equal budgets. Test for starvation of small participants. A policy improvement must pass the same invariant and recovery checks. Version and review any proposed change to the contract as a separate specification change.

TLC can check finite TLA+ specifications. PRISM can analyze probabilities under an explicitly supplied stochastic model. A learned time-to-event model can be fitted in an open-source survival-analysis package. Keep the evidence for the environment model alongside the formal assumptions and code revision. [TLC model checker](https://docs.tlapl.us/using:tlc:start) · [PRISM](https://www.prismmodelchecker.org/about/) · [Time-to-event models and censoring](https://scikit-survival.readthedocs.io/en/stable/user_guide/00-introduction.html)

## 5. Applications across SIRI

| Domain | Example state-machine application |
|---|---|
| Truth | Evidence collection, verification, contradiction and unresolved status |
| Trust | Voluntary commitment, fulfillment, dispute and remediation |
| Engineering | Requirements, implementation and acceptance |
| Cooperation | Proposal, mutual agreement and authorized resource contribution |
| Economics | Agreement, delivery, reconciliation and settlement |
| Efficiency | Resource allocation, execution and measurement |
| Evaluation | Baseline, experiment, verification and acceptance |

State machines represent procedural status, not the intrinsic truth of claims or the worth of individuals. Preserve evidence, uncertainty, consent and ownership.

## 6. Additional mathematical structures

| Structure | Purpose |
|---|---|
| Finite-state machines | Defined discrete behavior |
| Extended state machines | Transitions dependent on data and guards |
| Hierarchical statecharts | Complex systems with nested states |
| Petri nets | Modeling concurrent and distributed processes |
| Temporal logic | Expressing properties of behavior over time |
| TLA+ | Formal specification of concurrent and distributed systems |
| Model checking | Evaluating formal properties of a model |

## 7. Architectural layers

1. **Intelligence:** AI interprets approved requirements and proposes solutions.
2. **Mathematical specification:** Formal contracts define permitted behavior.
3. **Execution:** State machines enforce defined transitions and authorization.
4. **Verification:** Independent review and testing assess conformance.

Apply these layers to authorized application workflows with explicit permissions, human oversight of changes, and defensive security. Preserve the independently reviewed specification and the evidence supporting acceptance.

**Intelligence can evolve while the systems it creates retain deterministic behavior, integrity and verifiability.**
