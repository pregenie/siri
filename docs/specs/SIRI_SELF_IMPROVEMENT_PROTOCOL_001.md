# SIRI Self-Improvement Protocol 001
## How SIRI produces and tests its own successors

**Design specification · December 14, 2026 · version 0.5**

**Primary objective.** Each accepted generation of SIRI should help produce a successor that solves real problems more effectively and can itself improve the following generation. Shared compute funds the experiments. Outcomes for sovereign individuals and communities test whether the gains are useful.

**Directive.** SIRI autonomously selects the problem, explains its priority, allocates processing, designs and executes the experiment, measures the result across the network, and promotes, defers or reverses the change. This authority covers SIRI's models, programs, workload placement, research allocator and evaluation methods. A research cycle can begin with zero incoming user requests. Participating devices enforce their owners' standing limits on resources and data throughout the cycle.

**Meaning of effectiveness.** Measure two outcomes separately: capability on fresh network tasks and ability to produce a better successor from a given research budget. Use matched trials to determine the gain attributable to the researcher model. Serving efficiency frees capacity for this work and remains a service-level measure. Track truthfulness, calibrated uncertainty, access on modest hardware, capability breadth, fulfilled commitments, energy and latency separately. For bounded live answers the deadline is one minute. Learning jobs receive their own time limits. Changes to how SIRI measures effectiveness are themselves experiments.

### P0 · Discover and retain evidence of failure

Before an improvement earns authority, test changes that should preserve the answer and changes that should reverse or suspend it. Preserve each violation with its version, inputs and outcome. Learn from development examples and independently resolved observations. Keep the final evaluation separate. Record failed experiments with their cost and retain the accepted version whenever the evidence is incomplete or any mandatory protection regresses. Count valid claims lost alongside false endorsements prevented.

The [automatic evidence trials](SIRI_AUTOMATIC_EVIDENCE_TRIALS.md) specify the executable checks, authorized resource limits, signed evaluation and remaining conditions for field use.

### The first recursive experiment

1. **Parent to child.** Start with an identified open-source researcher model, M0. It autonomously diagnoses a weakness, proposes a change, and directs a bounded experiment. The network may supply specialist models, training workers, tests and independent evaluators. For a model-learning claim, record the child M1 checkpoint or learned adapter, training recipe, permitted data provenance, seeds, parent identity, and exactly which decisions M0 made. Record improvements to retrieval, routing and training software separately.
2. **Qualify the child.** AI evaluators compare M1 with M0 on protected cases, with frozen tools and scoring rules. Measure useful task gains and regressions across the network's eligible hardware and domains. Preserve M0 for comparison and rollback. The child must be usable in the researcher role.
3. **Child to grandchild.** M1 now chooses an experiment and directs production of the next candidate. To test whether M1 improved as a researcher, give M0 and M1 separate copies of the *same starting checkpoint*, the same permitted evidence and tools, matched hardware budgets, and the same wall-clock window. The common starting checkpoint can be M1 itself. Keep each arm's proposals and outcomes separate until scoring. Include failed runs and verification in each arm's cost.
4. **Compare what they produced.** Independent AI evaluators assess both resulting candidates on fresh cases neither research arm could inspect. A better candidate from M1's arm is evidence of better improvement decisions at the tested budget. If the evidence is inconclusive, retain uncertainty and replicate with fresh problems and multiple seeds as resources permit. Preserve separate records for a better end-user model, a completed recursive generation, and evidence that the improvement process itself became more effective. Claims of sustained or accelerating gains require a series of generations.
5. **Continue from accepted evidence.** The successful successor and its provenance become available to the next research cycle under open-source terms. Use open-source models throughout the loop, including specialists, teachers, routers and model-based evaluators. Record what can be shared under the participants' data permissions. When a new external open model is released, compare it as a separate starting baseline. Attribute only the measured additional gain to SIRI.

### First autonomous cycle

On startup, SIRI constructs a baseline from available, permitted observations and AI-generated probes. Record what the network can establish about its capabilities, where measurements disagree, which device and domain groups lack coverage, and what it costs to resolve the largest uncertainties. If the records are sparse, assign short probes across diverse available hardware and problem families. The first substantive research assignment comes from this evidence. At each checkpoint the AI records **the problem, why it matters now, the next processing budget, and what result would change the decision**.

For example, repeated agreement among agents could be traced to copied source material. SIRI can create a controlled test with known source lineage and run it on several machines. Give the current model the correct lineage directly. If this repairs the error, test retrieval code that preserves provenance. If the error persists, compare verification or model changes. If another problem has a larger evidenced effect, allocate the next increment there. This example illustrates a possible discovery. The protocol gives the network the choice of its first problem.

### 0. Decide whether to attempt an improvement

The [research decision policy](SIRI_RESEARCH_DECISION_POLICY.md) asks what a permitted alternative has already achieved, what constraints rule out and which small test could change the decision. Record the conditions under which a closed or suspended approach deserves another look. A failed attempt alone leaves the system's limits unknown. Pursue [useful partial improvements](SIRI_RESEARCH_DECISION_POLICY.md#pursue-an-achievable-improvement) while the longer-term goal remains open.

The [system-wide study of failure limits](SIRI_SYSTEM_FAILURE_LIMITS.md) relates available observations, what SIRI produces and the expectations that define success. It distinguishes a proven limit from a statistical estimate and an unresolved question.

### 1. Decide what matters most

Maintain a queue of problems independently of the user-request queue. Inputs include held-out capability probes, observed failures and deadline misses, failed predictions, untested domains, regressions, and dependencies shared by several proposed projects. Use owner-permitted records. Keep private events local unless their use elsewhere is authorized.

Apply the following order at each checkpoint.

1. **Restore a broken requirement.** An observed failure of owner resource limits, evidence integrity, independent evaluation or the live service's one-minute commitment takes precedence where it affects the proposed work. Reproduce and scope it. Pause affected work and let unrelated eligible experiments proceed.
2. **Enable a decision that is currently impossible.** Prioritize the smallest missing measurement or capability whose result changes several downstream choices. Name the blocked decisions and the evidence that would unblock each. Give such work a diagnostic budget first.
3. **Choose the highest expected marginal benefit.** Include slower experiments that could improve many future generations. State how many downstream cycles might benefit, how uncertain that estimate is, and which early observation would justify extending the experiment. For comparable proposals, estimate how often the failure occurs, how consequential it is, how much the intervention could change it, how likely that gain is to transfer, and the cost of the next increment. Keep estimates, observations and uncertainty ranges separate. A confident proposal with weak evidence can earn a test.
4. **Probe blind spots.** Give unmeasured capabilities an explicit opportunity to earn evidence. Sample across Truth, Trust, Cooperation, Economics, Engineering, Efficiency and Evaluation, including combinations. Weight this queue toward consequential capabilities with poor coverage, so low historical use does not assign them permanent low priority.

For comparable answer-quality projects, a useful starting calculation is:

    expected additional verified successes over a common horizon
      = eligible cases × probability of a transferable improvement
                       × absolute success-rate gain if it transfers

Estimate the *incremental* gain beyond the current baseline and beyond improvements already scheduled. Compare the result per unit of the constrained resource. Use the same horizon, task mix and definition of success for competing proposals. If consequences differ materially, show the affected outcomes and use an explicit mission priority. Do not silently convert truthfulness, energy, liquidity and latency into one score. If plausible estimates reverse the ranking, fund the cheapest measurement likely to settle it.

**Worked decision, illustrative only.** For the same 30-day population, using the same class of processing and equal severity per error, suppose a source-lineage code change reaches 4,000 cases, has an 80% chance of transferring, could add 5 percentage points of accuracy, and needs eight reference-device hours. Its estimated return is 160 additional successes, or 20 per hour. An adapter reaching 10,000 cases at 50% probability and 4 points of improvement over 20 hours yields 200, or 10 per hour. With eight hours to commit, the code experiment wins the next allocation. The adapter remains eligible. Recalculate its marginal benefit after observing which failures the code change actually fixes. If the two use different scarce resource pools, they may run concurrently.

### 2. Assign a level of processing

| Level | What SIRI authorizes | Evidence needed to spend more |
|---|---|---|
| 0 · Triage | Use existing records and cheap local checks. Identify a failure or a consequential gap and a way to observe it. | A falsifiable question, a comparable alternative and an observable outcome. |
| 1 · Diagnose | One small time-boxed probe on the least costly suitable device. Reproduce a failure, isolate a cause or measure a previously unknown cost. | A repeatable observation or a measurement that changes the ranking. |
| 2 · Compare | Run the baseline and competing interventions under matched conditions. Assign independent cases to multiple devices where useful. | A plausible gain on unseen cases, an uncertainty estimate, and evidence about which intervention caused it. |
| 3 · Scale | Allocate capable accelerators, a longer training window or a distributed experiment. Fund increments with intermediate checkpoints. | Additional scale is predicted to change the release decision or deliver useful marginal gain. Independent verification capacity is reserved. |
| 4 · Verify and release | Freeze the candidate. Independently evaluate and reproduce it under the automated decision rule in section 4. Preserve rollback. | The release controller automatically applies the versioned evidence rule and signs the decision. |

Each allocation specifies device class, maximum concurrent workers, memory per worker, CPU or accelerator time, energy or resource-credit ceiling where measurable, maximum elapsed time, checkpoint interval, and maximum time to relinquish resources to the owner. Apply the tightest limit first. Ordinary CPU-hours and high-memory accelerator-hours have separate ledgers. Waiting for tomorrow's observation consumes elapsed time and can release the machine today.

Weight updates, code changes and revisions to the research scheduler can each start at Level 0. A large model does not automatically justify a large experiment. A small diagnostic may settle a very important question.

### 3. Allocate continuously and stop deliberately

Deduct owner reserves and live serving and fallback commitments before calculating the research budget. The AI forecasts demand for ranked experiments, exploration and independent evaluation separately for each relevant resource pool. Reserve enough verification capacity to settle the experiments being launched. Give neglected domains occasional probes and longer projects checkpoints at which they can demonstrate intermediate progress. When historical yields are unknown, run small probes from competing queues under comparable budgets. Update the shares from observed gains, uncertainty, available hardware and outstanding verification work. The resulting percentages are outputs of SIRI's policy. Publish the allocation, its rationale and the next reallocation trigger.

Issue a decision on every checkpoint, material resource change or new high-priority failure. The AI sets its queue-review interval from the observed rate of change. Continue while the next increment is justified against the next-best use. Scale when a comparison earns it. Stop for a decisive negative result, a solved problem, an exhausted cap, or diminishing expected return. Park a valuable experiment if it awaits an eligible resource offer or an observation. Save intermediate results so that waiting creates no claim on idle capacity. Count failed runs, review, transfer and verification in realized cost.

A proposed four-hour pilot, for example, authorizes up to four measured device-hours. At its halfway checkpoint SIRI can stop and return the other two hours. Any extension requires a fresh decision stating what another increment would settle.

### 4. Measure impact across the entire participating network

The target population is the whole participating network under its workload and operating conditions. For each version, aggregate eligible local outcome summaries from every reachable participating node over the evaluation window. Use paired baseline-versus-candidate trials on a representative subset when running both everywhere would consume excessive resources. Stratify by problem domain, device capacity, local or remote execution, and connection quality. Retain the sampling probabilities and coverage counts. Weight estimates to the observed workload and publish an equal-domain view and subgroup outcomes alongside them. This exposes a gain concentrated in a busy service alongside a loss on low-memory phones.

Include timed-out, rejected and unfinished tasks in the applicable denominator. Report unreachable nodes, missing outcomes and uncertainty. Rotate independently generated probes through low-traffic domains. When a consequential population is missing, collect evidence there or limit the rollout to validated settings. Private cases can be scored locally and contribute permitted aggregates. For factual claims, use reproducible calculations, test executions, independent observations or outcomes that arrive later. For open-ended questions with disputed criteria, retain the uncertainty and test the observable components.

**Automated decision.** AI evaluators commit the baseline, measures, regression bounds, coverage requirements and stopping rule before the trial. Other AI agents reproduce the comparison on fresh cases and, where possible, different devices and evidence sources. Group copies that share the same origin. Derive the verdict from measurements under the committed rule. The network automatically stages a passing candidate across eligible device and domain groups, monitors the same outcomes after release and restores the previous version if regression conditions fire. A failed candidate is retired or revised. An inconclusive candidate receives another bounded test only if that test has sufficient expected value. Record which of these decisions occurred, who or what supplied each observation, and which version each node ran.

**Changing the judge.** Version the evaluator separately. SIRI tests a proposed scoring method against signals outside that scorer, such as later observed outcomes, seeded faults with known answers, or the ability to detect a model that merely memorized development cases. Run old and new evaluators side by side, preserve their disagreements, and promote the new method automatically under the last accepted protocol. A scoring change cannot retroactively establish that the model which proposed it improved.

### 5. Hold the allocator accountable

The research decision record must contain the problem, objective, why now, best alternative passed over, evidence and uncertainty, intervention type, processing level, resource ceilings, next checkpoint, stop condition, verifier, actual spend and outcome. Preserve the policy version and parent experiment. Compare forecast gains with independently measured gains. Publish negative and inconclusive results to the participating researchers under the applicable sharing policy.

**A supporting test of the research allocator** compares its choices against a simple baseline, such as dividing the same eligible resources equally between model and programming experiments. Freeze the objectives, evaluator, resource mix, held-out workload, observation horizon and service constraints. Define the minimum useful gain, regression limits and uncertainty rule before either policy runs. Give both comparable research opportunities. Evaluate the systems their choices produce on fresh cases. Report net verified gains, regressions, resource use and the share of live answers delivered within the deadline. If the budget only permits a simulation, record the result as a simulation and schedule a prospective matched trial before adoption.

The allocator may propose a successor, including changes to exploration shares, scoring and time allocation. Judge that successor under the previously accepted controls, with separately assigned AI evaluation and reproduction agents. Keep the current policy when evidence is inconclusive. The next cycle measures whether the successor makes better research choices on fresh problems across the network.

### Relationship to the SIRI program

Protocol 001 specifies the autonomous research and release path. It supersedes the earlier Alpha 1 human-acceptance step for this activity. The earlier Truth slice, independent comparison methods, and job and release state machines supply candidate tasks and engineering components. The AI network selects their priority from measured need. Device owners set participation limits, may withdraw resources, and receive the outcomes their devices are permitted to share.
