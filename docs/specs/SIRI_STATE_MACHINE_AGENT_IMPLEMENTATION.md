# SIRI — State Machine and Agent Implementation

**Revised December 8, 2026** | Companion to EDAE and State Machine Architecture

## Objective

Use state machines both to direct software development and to program the stateful behavior of the software SIRI builds, including changes to its own code. The personal inventory example below illustrates the programming method on ordinary hardware.

The development state machine records when a requirement is ready for implementation, verification and acceptance. Each stateful feature has its own behavioral specification, which the running program enforces.

## How the model becomes running code

1. **Specify the behavior.** From the requirement, define the starting state, event, guard, next state, returned value and permitted effects. Record what must always hold and what the caller observes for an invalid event. For concurrent events, specify which outcomes are allowed for each ordering.
2. **Fix independent expectations before coding.** A test-design agent derives expected outcomes from the requirement, checks them against the state model and freezes the acceptance cases. A disagreement here is a specification question.
3. **Implement the transitions.** The coding agent writes or generates transition handlers from the versioned specification. Every entry point that can change the feature's state goes through those handlers. The program applies each accepted change against the current stored state and makes retries safe where effects can repeat.
4. **Test the actual program.** A separately controlled verifier sends event sequences through the real interfaces and compares the responses, persisted state and observable effects with the expected outcomes. A mismatch goes back to the coding agent with the failing sequence. The coding agent has no write access to the protected tests. Each revision reruns those tests and the existing regression suite before acceptance.

For an inventory program, suppose two units are issued from a stock of three. The program must leave one unit and record one movement. Retrying that same request must return the original receipt and leave the stock at one. A fresh request for two more must be refused. The independent verifier exercises the API and inspects the stored balance and movement records.

Use known-answer tests for calculations and held-out evaluations for learned predictions. A proof or model check establishes the properties it covers under its assumptions and bounds. The implementation tests check how the delivered program behaves.

## 1. Agent responsibilities

| Agent | Input | Output |
|---|---|---|
| Interviewer | Human objectives | Structured requirements |
| Architect | Approved requirements | Architecture and interfaces |
| State Modeler | Requirements and architecture | Application states, transitions, effects and invariants |
| Test Designer | Requirements and state model | Independently derived expected outcomes and frozen test cases |
| Implementer | Versioned transition specification and interfaces | Executable handlers used by the application |
| Verifier | Candidate build and independently controlled tests | Observed state, outputs, effects and failing traces |
| Reviewer | Requirements and verification evidence | Acceptance recommendation |
| Evaluator | Experimental records | Quality, efficiency and cost measurements |

Models may differ by role. Keep the interface model-independent and preserve human review and authorization for implementation and release.

## 2. Development lifecycle

```mermaid
flowchart TD
    A[Requirements interview] --> B[Approved specification]
    B --> C[Architecture and state modeling]
    C --> D[Freeze independent tests]
    D --> E[Implement application transitions]
    E --> F[Verify running application]
    F --> G{"Criteria satisfied?"}
    G -->|No| H[Return failing event sequence]
    G -->|Yes| I[Human acceptance]
    H --> E
```

The test designer and implementer work from the same approved specification. Verification evidence supports acceptance; no agent may independently grant itself additional permissions or release authority.

## 3. Standardized agent contract

Assignments should record:

- Agent identity and role, requirements identifiers and current state.
- Versioned functional requirement and input artifacts.
- Expected deliverables and acceptance criteria.
- Resource needs that scheduling agents can meet through standing member contributions.

Results should record:

- Completed deliverables and supporting evidence.
- Requirements addressed and unresolved issues.
- Assumptions, uncertainties and resource consumption.
- Recommended next action for review.

Validate outputs against the approved scope, required artifacts and evidence before recording a transition. Keep execution restricted to ordinary functional development; security review remains defensive and no offensive automation or exploit development is included.

## 4. Suggested technology

| Component | Candidate technology |
|---|---|
| Orchestrator | Python |
| State-machine execution | transitions or equivalent |
| Persistence | PostgreSQL |
| Background processing | Celery |
| Task queue | Redis |
| Communication | Structured JSON |
| Formal modeling | TLA+ and statecharts where appropriate |
| Functional testing | pytest, Playwright |
| Property-based testing | Hypothesis |
| Source control | Git |
| Optional shared hosting | Railway |
| Model providers | Local open-weight models and optional commercial models |

Start with existing consumer hardware and avoid mandatory hosting costs. Keep centralized services replaceable.

## 5. Persistent research records

| Entity | Purpose |
|---|---|
| Project | Overall objectives |
| Requirement | Individual measurable requirements |
| Specification | Approved functional definitions |
| StateMachine | Versioned application or development transition specification |
| Agent | Role and model configuration |
| Assignment | Defined unit of work |
| Artifact | Specification, code or test |
| TestCase | Acceptance criteria |
| TestResult | Observed outcome |
| Evidence | Reproducible supporting records |
| Transition | Recorded state change |
| Evaluation | Quality and resource measurements |

## 6. Agent evaluation

| Metric | Purpose |
|---|---|
| First-pass acceptance rate | Implementation quality |
| Requirements coverage | Completeness |
| Rework cycles | Development efficiency |
| Verification accuracy | Reliability |
| Regression rate | Preservation of existing functionality |
| Tokens consumed | Computational efficiency |
| Energy consumed | Physical resource efficiency |
| Human interventions | Required assistance |

Record actual measurements, versions, uncertainty and failure cases. Do not interpret fewer human interventions as intrinsically better when oversight is necessary.

## 7. Inventory programming exercise

Use a personal inventory management application as a bounded experiment. Interview the user, approve requirements, model its ordinary application states, implement the specified functionality and independently verify behavior. Compare results from different open-weight models under equivalent requirements and resource budgets.

Each accepted code revision links the requirement, state model, executable handlers and independent verification record.
