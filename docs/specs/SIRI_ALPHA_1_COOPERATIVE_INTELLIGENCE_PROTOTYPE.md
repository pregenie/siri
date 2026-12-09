# SIRI Alpha 1 — Cooperative Intelligence Network

**Revised December 8, 2026** | Initial prototype specification

Public research home: [SovereignForLife — SIRI](https://sovereignforlife.com/research/siri/). Technical implementation belongs in the project Git repository.

## Objective

Demonstrate that a community can perform independently verifiable open-model research using existing, voluntarily contributed computing resources. A participant with only a smartphone should be able to submit experiments, inspect progress and access validated results.

A member enrolls a device once and can pause or withdraw it at any time. A person or agent submits an outcome and a completion test. Scheduling agents determine what resources the work needs, enlist compatible devices as they become available, and persist any unfinished work. The job can use successive waves of contributors. Submission requires neither a list of devices nor a human estimate of total compute.

Build the job and model-release state machines and their independent tests first. Use distributed factual evaluation as the first workload. The experiment should show that a phone can submit work larger than it can perform and that the pool can finish it after the phone disconnects.

## 1. Candidate technology integration

| Component | Technology | Purpose |
|---|---|---|
| User interface | React progressive web app | Smartphone and computer accessibility |
| Research coordination | Railway | Initial optional shared services |
| Research workflow | Python state machine, optionally orchestrated with LangGraph | Apply versioned transition rules and record decisions |
| Typed interfaces | Pydantic AI | Structured information exchange |
| Volunteer computing | BOINC / AIs@home | Historical and research reference |
| Local inference | Ollama / llama.cpp | Open-model execution |
| Hardware pooling | EXO | Compatibility and performance research on owned systems |
| Collaborative learning | Hivemind / OpenDiLoCo | Future comparative research |
| Mathematical verification | TLA+ / TLC, Python conformance tests | Check the state model and exercise the implementation against it |
| Persistence | PostgreSQL / SQLite | Research records and measurements |
| Source control | GitHub | Software and research history |

Railway is an optional relay and may incur hosting charges. At enrollment a member can accept a standing contribution policy or choose when their device participates, such as while charging on Wi-Fi. That policy applies across eligible jobs and can be revised or withdrawn locally.

## 2. Conceptual architecture

```mermaid
flowchart TD
    A[Persist eligible job] --> M{"Compatible capacity available?"}
    M -->|Yes| R[Run ready units]
    M -->|No| W[Wait for capacity]
    W -->|Offer changes| M
    R -->|Capacity lost with work pending| M
    R -->|Result received| V[Verify independently]
    V -->|All units accepted| F[Complete job]
    V -->|More work ready| M
```

**Enrollment.** A member's local worker advertises the capacity currently available under their standing policy. Alpha 1 uses reviewed, locally installed software and public evaluation data. Evidence approving a workload version can serve many jobs. The worker automatically checks that the evidence applies to the unit and that the offer is still valid. Offers change as devices become busy or idle and expire when devices disappear. Missing required evidence puts the affected work on hold for verification.

**Enlistment.** A scheduling agent divides the goal into independently verifiable units where possible, identifies dependencies and updates its estimates from completed units. It advertises unmet requirements to enrolled peers and matches their offers for compute, memory, storage or independent verification. More workers can join a running job. If a unit exhausts a worker's memory, the agent revises the estimate, splits the unit if the completion test permits, or queues it for a larger worker. Other ready units can proceed.

**Waiting and recovery.** Save the job and its pending units before dispatch. The phone can save a submission offline and hand it to the pool when a peer is reachable. Once a participating peer has durably acknowledged the job and its required inputs, scheduling can continue while the phone is offline. If no compatible worker is available, the pool records `WaitingForCapacity`. New or changed offers automatically wake the queue. The scheduler gives older eligible work a fair turn.

**Worker turnover.** The scheduler assigns ready units using short, automatically renewable leases. A lease reserves part of a device's offered capacity. Expiry, disconnection or withdrawal returns unfinished units to the pool. Resume from a compatible saved checkpoint when available, otherwise repeat only the interrupted unit. Record one accepted result per stable unit ID, even when a late receipt arrives. Capacity loss leaves the job open. Completion, explicit cancellation and a verified invalid workload have distinct outcomes.

## 3. Initial community experiment: Truth

- Establish the baseline performance of Gemma 4 E2B if it fits the contributed hardware.
- Use independently verified, non-sensitive factual evaluation examples that can be assessed separately.
- Distribute evaluation cases automatically among devices enrolled for this class of work.
- Record accuracy, uncertainty calibration, execution time and resource consumption.
- Independently review and reproduce results.
- Compare human-reviewed proposed improvements against the unchanged baseline on held-out evaluation examples.
- Publish measured findings, including negative results and documented limitations.

## 4. Device participation

| Device | Initial responsibility |
|---|---|
| Smartphone | Submit and inspect jobs, enroll or withdraw resources, run compatible units and verify results |
| Old computer | Lightweight evaluation and local storage |
| Modern laptop | Small and medium model evaluation |
| GPU workstation | Larger model comparisons and reviewed research experiments |
| Railway | Optional initial coordination and results presentation |

Test a phone as submitter, worker and verifier wherever its hardware permits. It can originate a job whose compute or memory requirements exceed its own.

## 5. Distinctive SIRI components

| Component | Responsibility |
|---|---|
| Research registry | Models, attributes, experiments and versions |
| Resource inventory | Standing contribution policies and changing offers from enrolled devices |
| Scheduler and durable queue | Decompose jobs, match offers, preserve progress, wake waiting work and reassign interrupted units |
| Participant interface | Enrollment, availability controls, withdrawal and job progress |
| Evidence records | Independent verification and result provenance |
| Evaluation | Attribute scoring and comparison |
| Improvement registry | Baselines, reviewed candidates and validated research findings |

Existing tools should provide general infrastructure where suitable. Preserve individual ownership, portability and transparent review.

## 6. Development sequence

| Phase | Build | Required evidence to advance |
|---:|---|---|
| 1 | Specify the job and release state machines, standing participation policies, resource offers and independent evidence requirements. | Reviewed transition tables distinguish capacity waits, evidence holds, cancellation and verified completion. Model-check the specified bounds. |
| 2 | An independent test author freezes expected outcomes and protected cases before implementation. | Test admission with zero workers, automatic resumption, withdrawal of one worker, replay of a late receipt and a candidate that reports a false pass. |
| 3 | Implement the durable queue, automatic matching, local worker and release controller. | Reproduce the required cases through the CLI and phone interface. Restart the scheduler during a capacity wait and recover the pending units. |
| 4 | From a phone submit 100 public claims with zero available compute workers. Bring one worker online, accept 30 results, then withdraw it. Two already-enrolled devices become idle and advertise capacity. | The same job resumes automatically, the remaining 70 claims are verified and the final count is 100 distinct accepted results. A second eligible job uses the same enrollments. Both require zero per-job human resource approvals. |
| 5 | Have the model propose one change from development cases. Freeze that candidate and compare it with the accepted baseline on protected cases. | Independent evaluation, separate reproduction and designated human release approval. Any failed mandatory test retains the baseline. Inconclusive evidence also keeps it in use. |
| 6 | Give the accepted successor a fresh development set from which to propose the next change. | Record the lineage and repeat under fresh protected cases. Broader collaborative learning and Trust specialization follow the measured pilot. |

The local worker enforces the member's standing policy. The scheduler may expand a job across all compatible offers. The release controller alone can promote a model version. The proposing agent cannot modify the protected tests, scorer, standing policy or accepted-model pointer. Run the independent suite on each proposed change and require a matching verification record before adoption. A change to a controller is evaluated under the previously accepted rules. The dated milestones and acceptance cases appear in the [90-day roadmap](SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md).

## 7. Proposed measurable targets

| Measurement | Target |
|---|---:|
| Participating devices | 10 |
| Hardware categories | At least 3 |
| Open models evaluated | 2 |
| Evaluation examples | 1,000 |
| Mandatory hardware purchases | $0 |
| Smartphone research accessibility | 100% of supported interface workflows |
| Independently demonstrated improvements | At least 1, if evidence supports it |
| Resource usage | Measured per device |
| Participation | One revocable enrollment per device, zero per-job human resource approvals |
| Continuation through scarcity | Zero job failures caused solely by unavailable capacity, with automatic resumption for every waiting unit that receives a suitable offer in the test |
| Mandatory job and release invariants | All cases pass before cross-owner operation, with pass and failure controls independently reproduced |
| Evidence-based authorization | Report prohibited starts, evidence holds and stop delay separately from time spent waiting for capacity |
| Scaling | Verified cases per hour, queue wait and energy per verified case as additional devices join the same workload |

These are proposed targets, not achieved results. Do not claim an improvement unless it survives independent evaluation and regression review. Report coordination costs, energy and bandwidth as well as inference performance.

## Governing architectural decision

**A job can draw on the community over time.** The ten-device pilot is a measurement point. Membership and the number of contributors to an eligible job can grow beyond it. Measure how much verified work each added device makes possible, which units can run in parallel and which still wait for particular hardware.
