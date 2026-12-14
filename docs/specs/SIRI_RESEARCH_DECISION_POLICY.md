# Should SIRI attempt an improvement?

**Research policy · 14 December 2026 · Protocol 001 v0.5**

Companion to [Self-Improvement Protocol 001](SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md). The operating section below describes the implemented decisions and their scope. Current executable checks are described in [Automatic Evidence Trials](SIRI_AUTOMATIC_EVIDENCE_TRIALS.md).

## 0. Decide whether a useful improvement is possible

**One repeatable success can demonstrate that a better result is possible. Ruling it out requires a limit that applies to every allowed approach.** Failed searches leave the question open unless they establish such a limit.

Use [the system-wide research method](SIRI_SYSTEM_FAILURE_LIMITS.md) to look for the minimum achievable failure rate across observations, generated outputs, expectations and actions. The study includes a replay of SIRI's truth and trust tasks and a joint forecast and writing example.

First write down the outcome, the people or devices affected, the time horizon, the current result and the desired long-term success rate and a proposed gain for the next experiment. Specify what SIRI may observe at decision time, what it can change and what must remain protected. Include privacy, hardware, energy, latency and owner limits. Keep measurement, prediction and control separate. A better forecast may help someone prepare even when SIRI cannot change the event.

Check existing evidence before spending compute.

1. **Can we tell whether we succeeded?** Audit outcomes, units, instrument resolution, missing observations and source independence. Compare against a repeatable baseline. If the test cannot distinguish a useful gain from measurement error, improve the test or wait for independently resolved outcomes.
2. **What is already achievable?** Look for a repeatable example using the same permitted information and resources. A rule, specialist, better representation or earlier implementation may already beat the baseline. A result using later knowledge or extra sensors only suggests which missing information could help.
3. **What can we rule out?** Look for an information limit, a physical constraint, a mathematical bound or an exhaustive check of a finite set of choices. State its assumptions and scope. A plateau, a weak model or a history of unsuccessful trials cannot establish an absolute limit.
4. **Which change could close the gap?** Identify a permitted action and predict what should change if the diagnosis is right. A result from a different method shows what that method achieved. It gives no guarantee that tuning this model will reproduce it.

For a measure where higher is better, compare the proposed next increment with the best demonstrated gain and the largest gain still possible under a defensible upper bound. Use conservative comparisons when the baseline or gain is uncertain. Keep statistical estimates and hard limits separate.

| Finding | Decision before training |
| --- | --- |
| The current limit falls short of the goal but improvement remains | Pursue the attainable increment and investigate what could move the limit. |
| No improvement remains under the current conditions | Close this route. Keep unmet goals open and record what would invalidate the bound. |
| A permitted method already delivers the target | Verify the simplest effective method independently. Further training needs its own additional benefit. |
| The evidence leaves the target open | Fund the smallest test whose possible results lead to different decisions, if the expected benefit of knowing exceeds its cost and the value of competing work. |
| No useful test is currently available | Suspend with a specific reason and a condition for reopening. Preserve the failure and any mandatory protections. |

For an unresolved question, write down what each result would cause SIRI to do before authorizing the test. If all outcomes lead to the same action, skip that test. Give unexplored but consequential problems a bounded opportunity to supply evidence. An empty experiment history leaves feasibility unknown.

### Worked example · An information limit

Suppose a fixed test requires a yes or no prediction on 100 equally weighted cases. Five separate pairs have identical permitted inputs within each pair and opposite verified outcomes. A deterministic predictor using only those inputs must give the same answer to both members of each pair. Even with every other answer correct, it can score at most 95 out of 100.

At 94 correct, a gain of three is impossible on that test. The remaining one is still worth investigating. At 85 correct, the ceiling alone tells us little. An allowed rule that reproducibly scores 91 demonstrates a gain of six on those cases. Fresh independent cases are still needed to assess transfer. Adding a trustworthy observation that distinguishes the paired cases changes the bound.

In a real trust decision, two identical histories may hide different outcomes. SIRI can ask for independent evidence or withhold a decision where policy permits. Measure unsupported approvals, valid approvals lost, appropriate deferrals and probability calibration separately so that refusing everyone cannot masquerade as improvement.

## 1. Decide what to change

Test one explanation at a time on development cases. Compare ordinary retrieval with delivery of the relevant permitted evidence. Compare response formats with identical facts and scoring. Check whether multiple endorsements share an origin, whether a sensor representation discards the signal and whether a probability estimate needs calibration. Replay older capabilities to detect forgetting.

Prefer the least costly correction that meets the requirement. Consider training when errors persist with adequate evidence, the proposed examples teach the missing distinction and there is a measurable prediction for an initial trial. A small training pilot can itself be the diagnostic when cheaper checks cannot settle the question. Consider a different architecture if the current one cannot represent or use the required information.

## 2. Decide how much to spend

Follow [Protocol 001](SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md) for priority and resource allocation. Contain broken truth, trustworthiness or sovereignty protections immediately. Closing an ineffective research route leaves that duty in force.

For comparable proposals, estimate additional verified successes over the same period by multiplying affected cases, probability of transfer and expected gain if it transfers. Compare this benefit per unit of the limiting resource with the next best use. Include failed runs, energy, review, data handling and independent verification. Keep harms and mandatory protections visible separately.

Before starting, freeze the baseline, permitted data, disjoint evaluation groups, minimum gain, protected outcomes, resource cap and checkpoints. Start with the smallest informative comparison. Vary training duration, learning rate, trainable layers, adapter rank, example mix, objective or base model. Isolate one change first. Test interactions when the evidence warrants them.

## 3. Decide when to stop

At each checkpoint record one decision.

| Decision | Evidence required |
| --- | --- |
| Advance to independent verification | The candidate meets the declared gain without a protected regression. Adoption still requires fresh independent reproduction and existing release approvals. |
| Continue | The next bounded increment can settle a named uncertainty or deliver useful progress at a competitive cost within the cap. |
| Change direction | The predicted effect failed to appear or a different cause now fits the evidence better. Test the new explanation separately. |
| Suspend | The cap is reached, observations are insufficient or a needed resource is unavailable. State what would justify resuming. |
| Close this approach | A bound rules out any further gain, the objective is met elsewhere or further attempts have too little expected benefit. Record which reason applies. |

Stop an unsafe trial immediately and retain the accepted version. Record failures as well as gains, assumptions, costs, affected groups, predicted and realized results, and reopening conditions. Reuse that history to estimate which interventions transfer. Check the allocator against a simple alternative under equal budgets, including occasional probes of deferred problems so it can discover mistaken decisions to skip work.

## 4. Apply the rule to SIRI's existing evidence

**Sensor representation.** In the local FordA comparison, five waveform summaries produced 556 errors in 1,320 test series. Using energy in 50 frequency bands with the same classifier family produced 110. This demonstrates that more useful information could be extracted from those recordings. Check independent devices and operating conditions before inferring a field benefit.

**Truth and trust training.** In the four-step local adapter trial, 285 of 288 presentations were unchanged, one error was corrected and two correct answers were lost. These were 48 records presented in six answer orders. The result supports retaining the baseline. The model's attainable performance remains unknown.

The training examples requested structured JSON while the [challenge](../../src/siri/eval/challenges.py) requested a single letter. Compare both formats on the same development records with the baseline and existing adapter before fitting another adapter. Score the underlying verdict and formatting errors separately. If verdicts improve only with a different format, investigate the interface first. Otherwise test whether providing the relevant evidence changes the verdict. Keep previously inspected cases out of fresh qualification.

Local evidence references for this decision are `artifacts/model-scout-20261213.fV9rLV/REPORT.md` and `artifacts/protocol001.PfNzQBdT/trial/` (comparison, frozen manifest and training examples). These are local research artifacts and may be absent from other checkouts.

## Operating the feasibility check

From a configured checkout, run the [example](../../configs/research/limits_example.json) without a model, database or network connection.

```sh
.venv/bin/siri research limits --study configs/research/limits_example.json
```

All four possibilities show the same evidence. The best permitted report satisfies two of them. The current method already achieves that result, so the remaining gain is zero. A report meeting both preferences or a verified delivery update changes the problem. Record changed conditions and rerun the check.

### Pursue an achievable improvement

```sh
.venv/bin/siri research limits --study configs/research/truth_progress.json
```

In this [synthetic truth example](../../configs/research/truth_progress.json), the baseline gets 14 of 20 cases right. Three pairs of identical observations require opposite answers. Even the best fixed rule must miss three cases. A simpler method corrects the other three errors without losing a valid answer. SIRI sends the 70% to 85% improvement for independent verification and keeps the 95% goal open. The remaining ten percentage points require new evidence or changed conditions. With only a ceiling and no demonstrated improvement, the result can justify a pilot, never a claim that the gain has already occurred.

`target_success_rate` records the longer-term objective. `minimum_gain` is the preferred checkpoint increment. The actual `checkpoint_gain` can be smaller when a finite bound, a safe measured gain or the remaining distance to the goal warrants it. The reviewed increment governs research spending. Protected requirements and independent release checks retain their original thresholds. The remaining target gap is measured against the best demonstrated result on these cases, before field verification.

### What the study must contain

The [shared assessment](../../src/siri/feasibility.py) accepts a local JSON study. Use one row per task. A task can involve writing, observations, trust, code, forecasts, transactions or any other output with independently assessable requirements.

- Declare the task, baseline, conditions, desired improvement and the evidence that would justify reopening. A gain of 0.03 means three percentage points. Built-in diagnostics start with that threshold. Protected failures still require investigation.
- Use an opaque case ID and an observation key representing the complete permitted information at the decision deadline. Keep private inputs local. Equal keys assert that no permitted information distinguishes those cases. Include available history and context.
- Supply all acceptable result classes and the class actually produced. Several different texts or implementations can satisfy one expectation. For a workflow, score the final independently observed state. Use a null result for a missing response and null acceptable outcomes for unresolved evidence. Record a justified hold separately from successful completion when these are different objectives.
- Record a group, cause and protected breaches. Multiple breaches of one request count once in the task failure total. Group summaries support diagnosis. Do not infer a person's character from a failure rate.
- To test a cheaper method, provide its name and matched outputs and breaches. A lost valid result or a new protection failure prevents a recommendation to verify that alternative. A training pilot requires a named hypothesis, diagnostic and matched evidence of persistent production errors.

| Mode | Interpretation |
| --- | --- |
| `finite` | The study enumerates equally weighted possibilities and all acceptable result classes. The check groups identical observations and finds the largest number of expectations satisfied by a single output in each group. This proves the information limit for that declared decision problem. Restricted tools or execution failures can further reduce what is attainable. |
| `sample` | The default. A measured gap or gain guides development. No population limit is inferred. |
| `iid_binary` | The owner asserts a fixed sample of independent, identically distributed events with one information state and a fixed yes/no choice. A conservative 95% Hoeffding interval bounds both the minimum error and the possible gain from switching choices. It can support suspension or further investigation. It cannot prove impossibility. The research note uses a separate exact binomial illustration. |

The code checks structure and recomputes the results. It cannot independently certify a supplied study's completeness, causal assumptions, outcome labels, independence or provenance. Use ordinary sample mode when the stronger assumptions are uncertain. Adaptive workflows and open-ended writing require an explicit outcome measure. No universal network error rate follows from a benchmark.

### What happens next

| Decision | Consequence |
| --- | --- |
| `close_route` | No further gain is possible under the stated finite conditions. Defer without authorizing hours. |
| `suspend` | Outcomes are pending or statistical evidence supports waiting. Keep the reopening condition. |
| `change_conditions` | Investigate the source, expectation, interface, execution or protection that needs repair. |
| `verify_alternative` | Reproduce the matched alternative independently before considering adoption. |
| `diagnose` | A cause, comparison or testable change is missing. Only diagnostic work is eligible. |
| `pilot` | A bounded attempt is eligible for ranking. Existing owner budgets, leakage checks, protected evaluations and release requirements still apply. |

Development evaluations write an aggregate review to the run manifest. The improvement cycle records its benchmark and challenge reviews in `feasibility.json` and the proposal ledger. When development is clean it keeps the parent and skips the researcher and candidate evaluation. The synthetic evidence check groups all six answer orders for each record. It uses the development split exclusively. Preparing examples does not authorize fitting them.

The [allocator](../../src/siri/research/allocator.py) screens proposals before ranking them. Attach a local `Study` to `ProblemProposal.study`. Unassessed weight changes become diagnostics of at most 0.1 device-hours. The allocator persists the review, requested objective and decision. Replaying an identical reviewed proposal cannot purchase a second run through a restart. Supply a changed study when the assumptions, inputs or intervention change. A worker needs to be attached to run diagnostics. A blocked or queued decision is no evidence of a measured gain.

### Training commands

`siri specialize train --config <yaml>` and `siri specialize dpo-train` default to planning. Each prints a recipe digest. For actual execution provide a local study using `--study <json>`. The LoRA and QLoRA configuration also accepts `feasibility_study` as a path, including when used by the distillation commands. Set the study's `task` to the training configuration name or `dpo` for preference training, `baseline` to the actual model reference, and `recipe_sha256` to the reviewed digest. Retain the study with the local experiment.

The [trainer](../../src/siri/specialization/trainer.py) and [preference trainer](../../src/siri/specialization/rlvr_dpo.py) check the task, model reference, settings and input hashes again before execution. A remote model name by itself does not pin the remote weights. Use a local immutable snapshot for reproducible experiments. The [offline evidence experiment](SIRI_AUTOMATIC_EVIDENCE_TRIALS.md#development-and-correction) constructs the study automatically. The check governs SIRI's training entry points. It does not control third-party training binaries or enroll other owners' nodes.

The revised charter text changes the principle digest in new signed evidence contracts. Prior files remain intact. Requalification under the updated principle needs a new freeze and independent verification.
