# SIRI | Learning from outcomes and improving system decisions

**Development specification 1.1 · 12 December 2026**  
Sovereign Intelligence Research Initiative · Proposed extension to Self-Improvement Protocol 001  
Code reference [pregenie/siri at 70c28f9](https://github.com/pregenie/siri/tree/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803) · Ten runnable programs in Appendices A through J · Python 3.12

**Development priority** · Make SIRI learn from the outcome of each decision. The first test measures whether it can choose better evidence. The next test asks whether it can improve the way it chooses.

[Measured result](#a-measured-test-of-the-improvement-cycle) · [Next training cycle](#how-to-train-the-next-generation) · [Recursive improvement](#learning-how-to-improve) · [System models](#6a-reconstructing-failure-chains-from-a-system-model) · [Car](#example-1-the-car) · [Human body](#example-2-the-human-body) · [Run the code](#running-all-ten-programs)

## How SIRI improves its own decisions

**The unit of learning is a decision that can be checked later.** For each claim, save the evidence available when it was made, competing explanations, predicted observations, the decision and how its consequences will be measured. When new evidence arrives, SIRI can discover which part of its reasoning to change. The most useful outcome of a failed forecast may be learning which measurement should have been requested earlier.

There are three different achievements. New evidence can change the answer for the current system. Training can change the rule used on future systems. A further level of improvement is possible when SIRI learns how to find better rules with a fixed research budget. Record each separately.

### The improvement cycle

| Step | What SIRI does | What it saves or tests |
|---|---|---|
| 1. Describe the system | Load its design, installed configuration, service or health history, normal behavior and operating conditions | Which observations belong to which physical parts, on what dates, with what shared sources of error |
| 2. Make competing predictions | Include ordinary variation, measurement error, external influence, single and simultaneous faults and an unknown mechanism | For each explanation, predict the direction, size, ordering and timing of changes and at least one observation that could weaken it |
| 3. Choose evidence | Compare the usefulness of existing readings, independent checks, waiting for a later outcome and gathering an additional allowed measurement | Anticipated reduction in decision loss, cost, delay and what action each possible result would change |
| 4. Commit before seeing the answer | Publish a versioned estimate of present state, a forecast and a separate account of the possible cause | Evidence cutoff, model version, denied or missing observations, decision and uncertainty. Preserve the first version even after revision |
| 5. Resolve only supported claims | Compare each prediction with a reference having the right target, time and provenance | Which links were verified, contradicted or remain unresolved. An accurate forecast alone earns no credit for identifying the cause |
| 6. Locate the error | Replay the same cases while changing one decision at a time, then test important combinations | Compare signal binding, observation selection, window, model, probability calibration, decision threshold and reference quality |
| 7. Test the proposed change | Freeze the candidate and compare it with the incumbent on new cases under the same resource rules | Corrected errors, introduced errors, coverage, unresolved cases, independent replication and total cost |
| 8. Change the research policy | Learn which experiments delivered transferable gains in similar circumstances | Compare the old and new research strategies from identical starting models on new problems with matched budgets |

The first five steps can operate continuously on a local device. Research workers can evaluate alternative windows, models and sensor combinations in parallel against permitted replays. The independent evaluator controls the reserved outcomes and release criteria. The network can automate the research decision without accepting a model's own explanation as evidence.

### A measured test of the improvement cycle

I tested a narrow question using the [UCI hydraulic test rig](https://doi.org/10.24432/C5CW21). Can a learner select more useful evidence when pressure and temperature perform poorly, and can it detect when its choice still sacrifices an important result?

The rig has known component settings, including weak and severe internal pump leakage. The task was to detect **any leakage after a recorded 60-second load cycle**. This is a condition classification test. It supplies no ground truth about the initiating event of an unobserved failure chain. The 60 seconds come from the recording protocol and impose no service deadline.

- **Training** used cycles 1–732. **Selection** used 733–1,464. **Evaluation** used 1,465–2,205. The three consecutive blocks have different cooler settings. The block structure and label counts were inspected to design the comparison. The search received only the first two blocks. It froze its choice before computing any final-block predictions.
- **Search** required one pressure channel, PS1. The second could be temperature, another pressure channel, motor power, either of two flow channels or vibration. The learner tried 1, 10 and 60-second bins for each pair. Each bin supplied a mean and standard deviation. All 18 options used the same random forest recipe. The target, row index, operating profile and stability flag were excluded from the predictors.
- **Selection rule** minimized Brier loss, the average squared error of the leakage probability, on the selection block. The selected pair was pressure PS1 and flow FS1 using one-second bins. The search assigned FS1 a loss of 0.028183 and FS2 a loss of 0.422851 at that width. Both instruments measure flow. Their predictive value in context differed substantially. The dataset's channel IDs alone do not explain the difference.
- **Comparison** refit the selected model and controls on the same first 1,464 cycles. The original, unrefreshed control retained its first 732 cycles. Every result below uses the same final 741 cycles, a fixed 0.5 decision threshold, 413 no-leak cycles, 164 weak-leak cycles and 164 severe-leak cycles. A shorter bin still uses the full cycle. Matching channel count does not equalize hardware costs or feature counts.

| Model or change | Bin width | Brier loss ↓ | False alarms | Weak leaks missed | Severe leaks missed |
|---|---:|---:|---:|---:|---:|
| Original pressure and temperature | 60 s | 0.425133 | 0 | 164 | 164 |
| Same inputs, more training data | 60 s | 0.292191 | 0 | 164 | 164 |
| Change only the time bins after retraining | 1 s | 0.415319 | 0 | 164 | 164 |
| Change only the second sensor after retraining | 60 s | 0.079760 | 0 | **89** | **0** |
| Automatically selected pair and bins | 1 s | 0.073832 | 0 | **124** | **0** |
| Selected flow channel alone | 1 s | 0.062805 | 0 | 98 | 0 |
| All seven candidate channels | 1 s | 0.057112 | 0 | 86 | 0 |

**What improved?** Relative to the retrained pressure and temperature baseline, the selected policy corrected 204 cycle decisions, introduced zero new errors and still missed 124 weak-leak cycles. It detected 40 of 164 weak cases and every severe case. Simply giving the baseline more data improved its probability score while leaving every classification unchanged.

**What should SIRI investigate next?** Changing the second sensor accounted for the useful gain in this comparison. Finer time bins improved probability loss with the new pair, yet increased the missed weak-leak count by 35 compared with using 60-second bins. Among the 489 cycles marked stable, the corresponding counts were 122 and 87. The one-channel control also challenges the requirement to always include pressure. Test whether to drop that requirement. Do not declare that either candidate sensor physically caused the fault.

**Decision.** Keep this as research evidence. The same rig repeats a scripted sequence, the cooler setting changes with block order, and successive cycles are dependent. The weak baseline performed particularly poorly. Results measure neither independent incidents nor transfer to new equipment. The final block is now development evidence. Picking the best row afterward and calling it a new independent win would be misleading.

The [executable search](#appendix-i-learning-which-evidence-to-use) reproduces all counts. The [follow-up checker](#appendix-j-finding-the-next-experiment) reads the report, detects the tradeoff and proposes comparing objectives, calibration and thresholds while holding the sensor pair fixed. That deterministic check was written after seeing this discrepancy. It automates a diagnostic step. It has yet to demonstrate autonomous improvement of the research strategy.

### How to train the next generation

**Separate three targets.** Let $D$ be the observations available at decision time. Estimate the physical state $p(X_t|D)$, forecast a later observation $p(Y_{t+h}|D)$ and maintain a distribution over possible mechanisms $p(H|D)$. A verified outcome for one head can train that head while others remain unresolved. The following policy distinguishes the training signals.

| Evidence obtained later | What SIRI can change | What would overstate the evidence |
|---|---|---|
| A matching independent state measurement | Sensor bias, state filter, noise and calibration for the supported conditions | Inferring the cause from the corrected state |
| A future signal at a registered horizon | Dynamics, Markov transitions, response lag, window selection and uncertainty | Rewarding a causal story simply because it forecast the symptom |
| A discriminating inspection, intervention or other identified comparison | The supported mechanism or individual link and its operating range | Assigning that label to all upstream and downstream links |
| A replay where the same cases have alternate observations | The estimated value of choosing each observation in that context | Assuming all unrequested field observations are missing at random |
| An independently measured gain from a new algorithm | The predicted return on similar research projects | Treating repeated runs on one benchmark as independent discoveries |

**Learn which measurement to request.** On permitted fully observed historical episodes, hide the candidate measurement $z$. Fit a predictor on earlier cases. On separate development episodes calculate the loss without and with the measurement using the same target and cutoff. Compute both predictions before revealing the outcome. Train a small estimator of the paired difference using only information known before the request.

$$
g_{i,z}=L(a_i^-,y_i)-L(a_{i,z}^+,y_i),\qquad
z^*=\arg\max_{z\in\mathcal{A}(D)}\left[\widehat E(g_{i,z}\mid D)-C(z,D)\right].
$$

Here $a^-$ is the current decision and $a^+$ is the decision after incorporating the measurement. Include a stop option with zero incremental value. Choose the best eligible positive net improvement when units are comparable. Otherwise enforce cost and time ceilings separately. Compare groups of readings when two individually weak observations become informative together. Wait only when delay is permitted. Section 10 gives the corresponding expected value calculation under a model.

A log that records only the test SIRI chose cannot directly reveal the value of every alternative. Track why a measurement was available and how likely the policy was to select it. Use full recorded panels, permitted low-risk randomized replays or justified statistical corrections with overlap checks. Keep cases with inadequate overlap unresolved. Avoid experimental actions on people or live equipment. Observe allowed records and existing independent evaluations.

**Optimize the actual decision.** For the next leakage experiment, preserve probability scoring and record a separate operational loss. With $N$ eligible cycles, write

$$
R=\frac{c_w FN_w+c_s FN_s+c_f FP+c_u U+C_{\rm observation}+C_{\rm delay}+C_{\rm compute}}{N}.
$$

$FN_w$ and $FN_s$ count missed weak and severe events. $FP$ counts false alarms. $U$ counts abstentions when their cost is modeled separately. Keep categories disjoint. Use common units or report separate criteria. In a field deployment define the episode once so that an hour of repeated alarms cannot inflate the benefit. Enforce hard limits on critical misses and minimum coverage independently. SIRI can estimate consequences from measured outcomes and test sensitivity to unknown costs. Never let a candidate lower the penalty on its own failures.

**The next controlled experiment.** Freeze one policy selected by probability loss and another selected by decision cost subject to limits on severe misses and false alarms. Give both the same sensor options, including single channels, and the same compute budget. Fit probability calibration and decision thresholds on earlier, separate data. Evaluate both on new machines with varied fault order, include concurrent faults, score per independent episode and check for regressions when a sensor fails. Replicate before promotion. No new machine data were available in this replay.

### Learning how to improve

Use two nested comparisons. In the inner comparison, each research policy proposes a model or a change to signal handling. In the outer comparison, judge the **research policies** by the results their selected models achieve on unseen systems. Freeze the starting model, permitted data and compute allowance. Charge each strategy for failed trials and verification. Repeat with new task families and independent systems. The research policy earns credit only for gains that survive this second evaluation.

A practical allocator estimates how much decision loss the next experiment might avoid across future uses, discounts by its estimated probability of transferring and subtracts research, deployment and verification costs. Spend the next increment on the most valuable feasible test, reserving capacity to investigate poorly measured regimes. Learning that an apparently better policy should be rejected saves deployment cost. Record that outcome separately from improvements in prediction accuracy.

**Build sequence for SIRI.** Begin with the claim ledger, reference matching and paired replay. Add an experiment proposer that reads the error breakdown and chooses among registered changes. Then train the proposer from many completed trials. Finally compare its successors under matched budgets. Preserve the incumbent and rollback records at every step. Sections 8–11 specify integration, budgets, acceptance and release.

## Engineering decision

Give each testable AI answer a record of **what SIRI believed at the time, what it expected to happen next, what would disprove the claim and what was eventually observed**. Preserve every issued version. Evaluate the present estimate against a reference for that instant and the future estimate against a reference for its own target. Update model trust only from eligible, independently checked outcomes.

**Learn how much history the decision needs.** Estimate each process’s speed, persistence and regime. Maintain fast and slow views simultaneously. Let measured performance by horizon decide when a window is useful and when to replace it. Each claim records the reason for the choice. [Adaptive window design and experiments](#how-siri-learns-the-relevant-time-scales) · [How the AI improves the selection method](#9-improving-how-siri-chooses-windows)

Implement the first version as a numerical service that any local open model can call. Run signal processing, filtering and small exact forecasts on the owner's device when feasible. Distribute independent simulation batches, training and replay where the owner permits. A language model can propose hypotheses, select a registered analysis and explain results. Reproducible numerical code owns time alignment, probability calculations, scoring and release decisions.

**What to implement first.** Keep an unaveraged signal path, a slower trend and the signed difference. Time a temporary increase in the fast path's weight using deviations from the expected signal. Compare independent sensor groups, investigate outside influences and confirm the resulting claims as new evidence arrives. In one recorded room, the model grouping all inputs together missed 142 occupied samples. Combining the five separate group estimates by their median missed 11 and added six false positives. The result applies to this historical replay.

[Multiple sensors](#correlating-multiple-sensors-across-different-time-scales) · [Signal preservation](#prevent-moving-averages-from-erasing-events) · [Timing the boost](#time-the-boost-from-deviation) · [Causal investigation](#train-siri-to-investigate-unexpected-effects) · [Run the examples](#running-all-ten-programs)

**How a separate window search performed.** A search across 403 policy and horizon combinations improved all four development scores and then lost all four comparisons on later data. The decision is to retain the parent. A successful research loop must be able to discover and reject its own apparent improvements. See [the policy experiment](#executed-policy-search-experiment) and [its code](#appendix-c-policy-search).

**First field build.** Reproduce the worked examples, close the three evaluation defects below, then run a pump in observation-only mode. The pilot question is whether a named outlet delivers at least 1.00 L in a specified 30-second trial. The 30 seconds define the physical measurement. Each application chooses its own horizons, delay costs and evidence requirements.

### How to use this specification

| If you are building | Start with |
|---|---|
| The estimator or device software | [Signal capture](#3-signal-capture-and-moving-windows), [Markov filtering](#4-current-state-and-markov-transitions) |
| The simulator or compute scheduler | [Forecasting](#5-forecasting-with-exact-methods-and-monte-carlo), [Distribution](#10-distributed-execution-and-compression) |
| The claim evaluator or automatic release system | [Confirmation](#6-how-siri-confirms-or-challenges-an-ai-answer), [Learning](#9-improving-how-siri-chooses-windows) |
| The SIRI repository integration | [Code audit](#2-current-siri-code-and-corrections), [Data contracts](#8-data-contracts-and-runtime-integration), [Acceptance tests](#11-delivery-plan-and-acceptance-tests) |
| A reproducible experiment | [Measured results](#1-what-the-experiments-show), [Pump calculation](#7-worked-pump-trial), [Runnable code](#appendix-a-runnable-reference) |

**Evidence status.** The hydraulic replay used labeled cycles from one rig. The car and human histories are hypothetical. The references and release procedure for individual causal links are proposed. The accelerometer results are from the earlier SIRI sensor study. The two office studies are historical replays using measured signals and separately recorded labels. The pump calculation is synthetic. The code audit used constructed records. All proposed interfaces, deployment rules and pilot settings are design choices. No trained SIRI weights, live pump, network deployment or model promotion were tested in this study.

## 1. What the experiments show

### A forecast that changed as evidence arrived

The [UCI Occupancy Detection data](https://archive.ics.uci.edu/dataset/357/occupancy-detection) contain room measurements and occupancy labels derived from timestamped photographs. The replay used light alone at prediction time. The photograph labels were held apart for scoring. The following readings all address the same question, whether the room would be occupied at 16:32 on 12 February 2015. Times are the source clock rounded to its nominal minute.

| Estimate issued | Estimated occupancy now | Reference for that instant, inspected later | Probability of occupancy at 16:32 | Loss on the 16:32 outcome |
|---|---:|---|---:|---:|
| 16:02 | 0.0012% | Empty | 7.91% | 0.848040 |
| 16:07 | 0.0012% | Empty | 6.83% | 0.867977 |
| 16:12 | 72.15% | Occupied | 58.55% | 0.171783 |
| 16:17 | 99.95% | Occupied | 83.59% | 0.026914 |
| 16:22 | 99.95% | Occupied | 88.63% | 0.012928 |
| 16:27 | 99.95% | Occupied | 94.07% | 0.003514 |
| 16:32 | 99.95% | Occupied | Current estimate only | Score in the current-state series |

**At 16:02 the current estimate was accurate and the 30-minute forecast was poor.** Later evidence improved the answer. Store the original forecast, the revisions and the outcome separately. An AI that only keeps the latest answer erases the very error it needs to learn from. This example was selected after replay to illustrate the mechanism. Use the full cohort for comparisons.

The loss in the table is the binary Brier score, $(p-y)^2$, with $y=1$ for occupancy and $0$ for vacancy. Lower is better. Six forecasts of the same target constitute six forecast records and one physical outcome. In a comparison of 30-minute forecasts, only the 16:02 forecast belongs in that row.

### How far ahead was the model useful?

Train on 8,143 observations in `datatraining.txt` and evaluate on 9,752 chronologically later observations in `datatest2.txt`. Exclude the earlier `datatest.txt`. Fit a two-state hidden Markov model using labeled training transitions and a binary light feature at 300 lux. Add one count to each binary outcome for transitions and emissions. Initialize each 15-reading trailing window from the training occupancy rate and recompute its posterior once. Predict every minute after warm-up. Withhold test occupancy from the estimator throughout.

| Horizon | Eligible estimates | Accuracy at 0.5 | Markov Brier | Carry current probability forward | Constant training rate |
|---|---:|---:|---:|---:|---:|
| Current | 9,738 | 98.73% | 0.011576 | Same | 0.165316 |
| 5 min | 9,733 | 98.23% | **0.016349** | 0.016980 | 0.165082 |
| 30 min | 9,708 | 94.21% | 0.057361 | **0.057122** | 0.164087 |
| 60 min | 9,678 | 90.57% | 0.095260 | **0.094430** | 0.162673 |

The Markov model improved the five-minute score slightly. Persistence performed slightly better at 30 and 60 minutes. Record these as descriptive differences. The trial spans one room, roughly one week of test data and many overlapping windows. Neither model has established superiority across sites. This is a reason to select a forecasting method separately for each horizon.

**A question about a whole interval.** At 324 origins spaced 30 samples apart, predict whether at least 15 of the next 30 sampled minutes will be occupied. The reference showed 68 positive intervals. The exact Markov calculation scored **0.035592**. A Monte Carlo calculation using 2,048 paths per origin scored **0.035752**. Holding the current state probability fixed as a simple proxy scored **0.037253**. Mean absolute probability difference between simulation and exact computation was 0.004308. This measures numerical approximation. Only the comparison to observed labels measures forecasting quality.

The historical archive records observation times but lacks actual delivery and commitment times. The replay assumes immediate availability, uses the nominal sample grid and cannot establish field latency. The result concerns sampled occupancy, with no interpolation between photographs. Overlapping histories, common schedules and one site limit independence even for disjoint target blocks.

### Earlier accelerometer study

Six random forests with identical settings used 7,352 windows from 21 people for training and 2,947 from nine different people for testing. Each window contained 128 samples per axis at 50 Hz, including gravity. Subjects performed six activities. The stress test rotated only the test coordinates to $(-y,x,z)$, without retraining. The table reproduces the earlier measured results.

| Representation | Features | Original accuracy | Rotated accuracy |
|---|---:|---:|---:|
| Squared magnitude, time and frequency | 15 | 80.69% | 80.69% |
| Signed XYZ, time | 30 | 86.83% | 19.44% |
| Signed XYZ, time and frequency | 45 | 87.82% | 20.97% |
| Signed XYZ plus squared magnitude | 60 | 89.41% | 41.43% |
| Previous row plus cross-axis correlations | 75 | **92.16%** | 46.79% |
| Squared magnitude, projection on the window mean and transverse magnitude | 45 | 84.46% | **84.46%** |

The last row follows a fixed change of axes. It loses some directional information. A physical remount may also change coupling or vibration transmission. The data do not validate arbitrary mounting conditions. The classifiers used total acceleration, one split, 128 trees, a minimum of three samples per leaf, square-root feature selection and seed 2026. Different feature counts prevent isolating a single mathematical cause for the performance differences. The [UCI smartphone dataset](https://archive.ics.uci.edu/dataset/240/humanactivityrecognitionusingsmartphones) uses 50% window overlap. Use it for activity classification. Use time-ordered records with known intervals for forecasting.

**Development consequence.** Keep both frame-dependent and frame-invariant views. Test whether each feature improves the intended decision on new subjects, devices and sites. The most accurate current classifier can still be an unreliable forecaster.

## 2. Current SIRI code and corrections

The [physical observation specification](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/docs/specs/SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md) already describes the prediction and independent reveal. The following integration points were inspected at the pinned revision.

| Existing component | Existing behavior | Required extension |
|---|---|---|
| [Observation schema](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/observations/schema.py#L16-L108) | Scalar value, calibration, coordinate frame, time, source lineage, phase and frequency fields | Add references to timestamped multichannel blocks, transforms, masks and state probabilities |
| [Trial controller](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/observations/trials.py#L188-L303) | Commit, independent contributor check, threshold uncertainty and Brier logic | Validate clocks, units, roots and probabilities. Support multiple claims and immutable revisions |
| [Pump CLI](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/cli.py#L2804-L2921) | Convenient manual entry | It accepts supplied scalar values and a supplied decision, and constructs time offsets. Separate bench fixtures from measured acquisition and actual arrival timestamps |
| [Queue forecast](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/pool/verification.py#L196-L225) | Separation of stochastic estimates from formal checks | Its constant offer probability describes queue waits. Implement a distinct physical-state filter |
| [Economic simulation](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/economics/uncertainty.py#L116-L209) | Correlated scenario and value-of-information concepts | Add a trajectory simulator with state, dwell time, action and observation models |
| [Storage](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/storage/models.py#L398-L424) | Trial identity, site and threshold | Keep the trial row as a compatibility view. Add an append-only evidence and forecast history |

### Three failures reproduced in isolated SQLite trials

Each case used a synthetic positive prediction, distinct contributors, a 1 L threshold and a reveal after commitment. These are controller tests. No inference model participated. They show what inputs the code accepts, without establishing that any previous field result was affected.

| Submitted case | Observed at 70c28f9 | Required behavior |
|---|---|---|
| Prediction committed at 30.0 s cites a measurement available at 30.5 s | Accepted as correct, Brier 0.0225 | Reject before commitment and record the time-order error |
| Positive prediction with explicit confidence 0.0, event occurred | Replaced by 0.5, Brier 0.25 | Preserve zero. Legacy probability score must be 1.0. Flag the inconsistent categorical choice separately |
| Independent outcome 1.15 ± 0.03 mL against 1 L | Reported as meeting the threshold | Convert to 0.00115 ± 0.00003 L and resolve below, or reject unsupported units before scoring |

The earlier timing patch still passes `git apply --check` at this revision. It covers time ordering and pending reveals. It does not correct the other two defects. Keep the following rules in the new implementation even if the patch is unavailable.

1. Reject invalid source chronology before writing. The delivery verifier must exclude future inputs and withhold a future outcome. Use measured source and receipt clocks. Preserve and compare timezone-aware UTC timestamps and retain clock uncertainty.
2. Distinguish null from zero. A legacy confidence represents the probability assigned to the chosen label. Convert to event probability using $p=c$ for a positive choice and $p=1-c$ for a negative choice. Reject missing, nonfinite or out-of-range values. New records carry `p_event` directly.
3. Validate quantity, unit, location, interval, action and outcome identity. Use a versioned unit registry and convert uncertainty with the scale factor. Reject dimension mismatches. Use explicit instrument bounds or a declared uncertainty model.
4. Check contributors, original sensor roots, calibration groups and transformation lineage. Reject cyclic provenance, duplicate IDs and missing parents when independence is required. An owner copying another owner's recording provides one source.
5. Interpret legacy `Verified` as a resolved trial. Inspect `outcome_status` for actual delivery and `is_correct` for binary correctness. Neither field measures the long-run reliability of a probability.

## 3. Signal capture and moving windows

### Data flow

```mermaid
flowchart TD
    A[Timestamped sensor blocks] --> B[Clock and quality checks]
    B --> C[Signed and invariant features]
    B --> D[Temporal encoder]
    C --> E[Joint state estimator]
    D --> E
    E --> F[Current state distribution]
    F --> G[Exact or simulated futures]
    F --> H[Commit current claim]
    G --> I[Commit forecast claims]
    H --> J[Match independent observations]
    I --> J
    K[Withheld reference stream] --> J
    J --> L[Score by target and horizon]
    L --> M[Train and test a candidate]
    M --> N[Independent replay and release]
```

The reference stream must stay inaccessible to estimators, training jobs and answer generators until the registered evidence is eligible for release. Upstream derived features inherit the latest availability of their parents plus actual processing time. The same observation can legitimately update multiple forecasts at different origins. Count its information only once within each update.

### Clock contract

Let $t$ denote an estimate's event-time boundary, $c$ the decision's information cutoff, $a$ the actual commitment time and $T$ the target time. Keep the four fields explicit. A network can make a decision at 10:02 about conditions at 10:00 using information delivered by 10:01. It cannot claim the result was known at 10:00.

| Time or identifier | Required use |
|---|---|
| Sample start and end | Instrument observation interval, local monotonic tick, boot ID and UTC mapping |
| Source release and receiving node arrival | Capture device and transport delay. Record clock error bounds and sequence gaps |
| Available time | First instant the deciding process could use the validated value or derived feature |
| Information cutoff | Maximum permitted availability in this decision, shared by baseline and candidate |
| Commitment | Append-only receipt from the decision service, bound to the input manifest, answer and model |
| Target interval and reveal | Time and place described by the claim, interval actually measured by the verifier, and earliest exposure to the decision service |

For a complete input block require

$$
t_{\rm start}\le t_{\rm end}\le t,\qquad
t_{\rm end}\le t_{\rm available}\le c\le a.
$$

For a live endpoint forecast require $a<T$ and a protected outcome. Report both the event horizon $T-t$ and the available lead $T-a$. For a wholly future interval, commit before the interval starts. A partially elapsed cumulative trial has already observed a prefix. Label it as a remaining-horizon forecast and keep the prefix in the state.

Where timestamps represent intervals, require the latest plausible availability to precede or equal the earliest permitted cutoff. Use trusted sequence ordering for ties. Mark ambiguous order unresolved when the distinction determines eligibility. A delayed label about time $t$ can validate a current estimate after commitment even though its measurement preceded the commitment. It must have been inaccessible to the predictor. Replaying historical data establishes an as-of estimate only under the recorded or declared availability assumptions.

### Multiscale signal processing

Use timestamp-ordered ring buffers. Each device profile specifies sample rate, usable bandwidth, units, gain, frame, calibration, sensor latency, quality limits and allowed sharing. Choose duration $W$ and hop $\Delta$ from signal bandwidth, expected event duration and downstream decision value. Example starting points follow.

| Signal | Trailing window | Hop | Function |
|---|---:|---:|---|
| Pump audio at 16 kHz | 0.5 s | 0.1 s | Onset, changing tones, harmonics, band power |
| Vibration at an illustrative 400 Hz | 2 s | 0.25 s | RMS, direction, resonance, harmonics within measured passband |
| Pressure at 20 Hz | 5 s | 1 s | Rise, slope, spread, delay and transient shape |
| Aligned pump observations | 15 s | 1 s | Mode, dwell duration, accumulated volume uncertainty |
| Office replay at one observation per minute | 15 samples | 1 sample | Current occupancy and forecasts |
| Model or network quality | Last 100 resolved episodes plus 7-day calendar view | Each mature outcome | Calibration, drift, missing labels and resource use |

These are pilot parameters. A 20 Hz channel cannot resolve a 58 Hz motor tone. Compare time-aligned envelopes or a shared band when instruments have different bandwidths. Apply anti-alias filtering before decimation. Record filter phase and group delay. Never use a centered filter, whole-trial normalization or future interpolation in an online estimate. Recompute the same prefix after changing all future samples and require the same result.

For end-stamped samples use $(t-W,t]$. No sample with a later event time or later availability enters the window. Persist expected and observed sample counts, largest gap, clipping, dropped packets, noise floor, orientation and calibration. Empty is a quality state. Substituting zero fabricates a measurement. Use a gap mask, omit unsupported features, propagate uncertainty or abstain. Deliver a degraded result only within the calibration domain of the available channels.

### How SIRI learns the relevant time scales

**Make time scale a learned property of the system, operating regime, sensor, task and forecast horizon.** A single machine can need milliseconds of history for vibration, seconds for flow, minutes for thermal response and weeks for wear. Two systems can share a frequency while storing very different amounts of energy. A fast disturbance may ride on a slow trend. Keep several simultaneous views when the answer requires them.

Keep these time quantities separate in code and in the AI's explanation.

| Quantity | What determines it |
|---|---|
| Sampling interval $1/f_s$ | Fastest relevant dynamics, passband, sensor response and acquisition constraints |
| Analysis window $W$ | Number of cycles, resolution, memory of earlier conditions, noise and regime duration |
| Update hop $\Delta$ | How quickly meaningful changes can occur and how much delay matters |
| Estimator memory | How far past evidence affects the state, including any carried latent state or decay |
| Forecast horizon $h$ | The decision being made and the remaining time in which an action has value |
| Verification delay | When an independent outcome becomes observable, accessible and reliable |
| Performance history | How many independent episodes and operating regimes support a trust or release decision |

**What momentum means.** When mass and velocity are available, physical momentum is $\mathbf p=m\mathbf v$. For an axis of rotation with fixed inertia, angular momentum is $I\omega$. Estimate these only with the necessary units, calibration, initial conditions and uncertainty. To recover velocity from acceleration, account for gravity, orientation, bias and integration drift. A temperature, workload or probability has no mechanical momentum. Describe its persistence through trend, rate of change, response lag, decay time and dwell probability. Even true momentum alone cannot determine stopping time without a force or damping model.

#### Step 1. Estimate the dynamics from information available now

- **Periodicity.** Estimate stable peaks and their uncertainty from spectra, autocorrelation, zero crossings or time-frequency ridges. Track fundamental versus harmonic, the slowest relevant frequency $f_{\rm low}$, fastest relevant frequency, frequency drift and competing modes. Verify them against longer retained context. A window too short to see a slow process cannot rule it out.
- **Persistence.** Estimate response to a known input, decay of an oscillation envelope, slow trend, time since transition, autocorrelation of detrended residuals and dwell-time distribution. When an exponential decay $A(t)=A_0 e^{-t/\tau}$ fits, $\tau$ is its e-folding time. For a stable positive AR(1) coefficient $0<\phi<1$, a corresponding time scale is $-\Delta/\log\phi$. Do not apply that shortcut to raw oscillations, trends or negative coefficients.
- **Regime.** Estimate whether the machine is starting up, stable, changing load or winding down. Detect abrupt deviations using a fast channel and changes in forecast residuals. Keep recent and long references. A changed mounting, gain or clock must be checked before attributing a change to the process.
- **No clear cycle.** Use onset, event boundaries, residence time, physical response and delayed downstream effects. Represent an unknown frequency with null and uncertainty. A controller must be capable of deciding that a frequency-derived window is inapplicable.

Maintain a bounded multirate history for discovery. Retain a high-rate ring for fast events, anti-aliased decimated buffers for slower motion and summaries of long-term cycles. During cold start, run several feasible scales in parallel and report insufficient history where appropriate. Never reconstruct a high-frequency phase from a slow summary.

#### Step 2. Propose several feasible windows

For a periodic component propose $W_{\rm cycles}=K/f_{\rm low}$. For a desired frequency-bin spacing $\delta f$, propose $W_{\rm bins}=1/\delta f$. For exponential persistence propose $W_{\rm memory}=-\tau\log r$, where $r$ is the residual fraction to retain at the boundary. $3\tau$ leaves about 5% of the original excursion. For an exponential memory kernel with half-life $T_{1/2}$, weight a past value of age $a$ by $2^{-a/T_{1/2}}$.

These are **candidate generators**. A tapered spectrum may require more data to resolve two nearby peaks. For a feature requiring both $K$ cycles and a given bin spacing, begin with the larger of the two durations. Preserve a separate short onset detector and a slower memory channel. Consider windows around each scale, for example half, once and twice its proposed duration. Convert to whole samples with $N=\lceil f_s W\rceil$. Include an event-aligned option. Reject an option that violates its physical requirements, data retention limit or useful response time. If the required cycles do not fit within a stable regime, declare the feature unreliable, use a time-varying method or obtain a better observation.

**Synthetic calibration check.** Appendix B estimates frequency and decay from consecutive positive peaks of clean damped signals sampled at 400 Hz. The choices of eight cycles and three time constants are illustrative. Both durations are generated concurrently.

| Measured oscillation | Measured decay time | Candidate for eight cycles | Candidate for response memory |
|---:|---:|---:|---:|
| 50 Hz | 0.2 s | 0.16 s | 0.60 s |
| 50 Hz | 4.0 s | 0.16 s | 12.00 s |
| 5 Hz | 4.0 s | 1.60 s | 12.00 s |

The first two machines sound at the same frequency. The second retains its response twenty times longer. The third has the same decay as the second but needs ten times more history for eight cycles. Under a speed change, an angle-based window spanning a fixed number of revolutions can be useful if reliable shaft position is available. Preserve the actual elapsed seconds for integration and forecast verification.

#### Step 3. Learn which view is useful

For each origin and horizon, let $a$ denote a candidate combination of windows, update hop, estimator and simulation budget. Compute a context $g_t$ from past evidence, including frequency, decay, motion, sensor quality, regime, time since a change, data volume and device capacity. Estimate the following costs from matured, paired cases in comparable contexts.

$$
a^*(g_t,h)=\arg\min_{a\in\mathcal A_{\rm valid}}
\left[\widehat E(L_h\mid g_t,a)+
\lambda_d C_{\rm delay}+\lambda_e C_{\rm energy}+
\lambda_b C_{\rm transfer}+\lambda_m C_{\rm missed}+\lambda_s C_{\rm switch}\right].
$$

Use the same physical target and cutoff for every candidate. Define $L_h$ as a proper probability loss or application-specific decision loss. Predeclare conversion factors and avoid counting a delay or missing answer twice. Include failures and abstentions in coverage and utility. With sparse data, pool across justified related regimes and keep a conservative fallback. An unobserved operating regime requires exploration or abstention.

Start with a table of validated losses by context and horizon. Later compare a small learned selector predicting each candidate's loss, or a calibrated mixture with nonnegative weights summing to one. Train it on time-ordered out-of-sample candidate forecasts. Closely overlapping windows share evidence. Combine their outputs by validated fusion, never by multiplying their posteriors. Retain the best simple fixed window, persistence and an existing production policy as comparators.

**Executed selection experiment.** Appendix B fits on the first 5,400 training minutes of the office data and selects widths on the remaining 2,743 training minutes. Candidates are 1, 3, 5, 15, 30 and 60 readings. Each starts at the same evaluation origin after a common warm-up. Selection minimizes validation Brier for each horizon. The policy is frozen before scoring the later test file.

| Target | Selected history | Selected Brier on later data | Fixed 15-minute Brier on same cases |
|---|---:|---:|---:|
| Current | 15 min | 0.010991 | 0.010991 |
| +5 min | 3 min | 0.015809 | 0.015966 |
| +30 min | 5 min | 0.061284 | 0.061286 |
| +60 min | 15 min | 0.102441 | 0.102441 |

The chosen histories differ by task. The gains are small, particularly at 30 minutes. This exploratory run uses a smaller fitting period and a longer common warm-up than §1. Compare columns within this table. The archive was already examined for the earlier study. A production promotion needs fresh data. This validates a horizon-specific selection mechanism. Dynamic conditioning on measured frequency, persistence and regime is a further experiment.

#### Step 4. Adapt without erasing history

At each update, recalculate descriptors using only the permitted prefix. Run the current policy and a budgeted sample of alternatives on matched cases. Keep the active choice until a challenger clears a predeclared benefit margin and minimum support for the specified number of review periods. On a detected abrupt change, immediately flag stale dynamics and start the fast fallback. Preserve the old regime for diagnosis. Expand context after stability returns. A new window size must be rebuilt from the retained prefix or initialized from a compatible state checkpoint. Never feed observations already counted into a carried posterior.

**The AI must be able to explain the duration.** Include the selected duration and hop, measured dynamics and uncertainty, competing durations, loss and cost evidence, fallback, and conditions for changing its choice. If support is inadequate, the answer should say so. Store the decision even when the choice stays unchanged.

```json
{
  "policy_version": "window-pilot-1",
  "scope": {"asset": "simulated-rotor-B", "regime": "coasting", "target": "decay"},
  "source": "synthetic",
  "sample_rate_hz": 400,
  "frequency_hz": 50.0,
  "decay_time_s": 4.0,
  "uncertainty_status": "clean_fixture_only",
  "cycle_window_s": 0.16,
  "memory_window_s": 12.0,
  "hop_s": 0.04,
  "alternatives_s": [0.16, 0.32, 6.0, 12.0, 24.0],
  "decision": "test_in_parallel",
  "validated_gain": null,
  "reason": "Eight cycles describe the tone. Three decay times describe the envelope.",
  "fallback": "use supported features only and request more history",
  "reconsider_on": ["speed_change", "changed_decay", "quality_drop", "matured_score"]
}
```


### Preserve useful geometry

For a three-axis signal $\mathbf{x}_k=(x_k,y_k,z_k)$ retain the signed channels and squared magnitude $m_k=\mathbf{x}_k^\top\mathbf{x}_k$. Its mean is mean square. Its square root after averaging is vector RMS. Squared acceleration has units of acceleration squared. It needs a physical model before it can be expressed as energy.

For a trailing block of $N$ complete regular samples, compute lagged products

$$
R_\ell=\frac{1}{N-\ell}\sum_{k=1}^{N-\ell}\mathbf x_k\mathbf x_{k+\ell}^{\top},
\quad 0\le\ell<N.
$$

The trace of $R_0$ equals average squared magnitude. Center the vectors to study covariance. The off-diagonal terms retain relationships between axes. Use $R_{-\ell}=R_\ell^\top$ for the opposite lag and document that positive lag compares the first channel with a later second channel. With missing samples use a consistent pair mask and report the support count for each entry. Estimate uncertainty using whole independent recordings or suitable time blocks.

A unit vector rotating at $+5,-5,+20$ or $-20$ Hz has $m_k=1$ in all four cases. For uniform nonzero circular motion in a fixed right-handed plane below half the sampling rate, signed frequency is recoverable using

$$
\hat f=\frac{f_s}{2\pi}\operatorname{atan2}
\left(\sum_k(x_k y_{k+1}-y_k x_{k+1}),\
      \sum_k(x_k x_{k+1}+y_k y_{k+1})\right).
$$

At 200 samples/s a +120 Hz circle and a −80 Hz circle produce the same samples. The estimator cannot distinguish these aliases without more information. Squaring a scalar sinusoid also introduces DC and twice its frequency. Distinguish time-domain squaring from computing power after a Fourier transform.

| Information sought | Candidate representation | Check before using |
|---|---|---|
| Magnitude and shape | RMS, quantiles, peak, slope, crest factor, derivative and change point | Clipping, bias, baseline choice and sensitivity to outliers |
| Frequency and transient content | Windowed spectrum, Welch band powers, short-time Fourier or wavelet coefficients | Frequency-bin spacing $f_s/N$, taper, leakage, stationarity and transient timing |
| Cross-channel timing | Lagged covariance, cross-spectrum, phase and coherence | Common clocks and bandwidth, transport delay, phase wrapping, competing peaks and common causes |
| Spatial structure | Gravity or field projection, covariance eigenvalues, calibrated frame, signed rotations | Remounting, handedness, near-degenerate axes and sustained acceleration |
| Hard-to-describe patterns | Causal temporal convolution, recurrent encoder, state-space model or masked time-series transformer | Prefix-only inference, new-device transfer, sensitivity to lost phase and comparison to simple features |

For spectral diagnostics use averaged segment spectra with $S_{xy}=E[X^*Y]$ and coherence $|S_{xy}|^2/(S_{xx}S_{yy})$. Require multiple appropriate segments and nontrivial power. For a pure delay, phase is approximately $-2\pi f\tau$ modulo $2\pi$. Report ambiguity when more than one lag fits. A causal explanation requires additional evidence.

### Prevent moving averages from erasing events

**Retain the fast evidence before smoothing.** A rolling window defines what history is available. A moving average is one possible transformation of that history. The filter in §1 processed individual light indicators in order. It did not replace the window with its average. Its regressions alone cannot establish attenuation by averaging. The comparisons below directly introduce a moving average, isolate the information it discards and test a repair.

#### Where the information goes

For an $N$-sample trailing mean with input sampled at $f_s$,

$$
m_t=\frac{1}{N}\sum_{i=0}^{N-1}x_{t-i},\qquad
|H(f)|=\left|\frac{\sin(\pi N f/f_s)}{N\sin(\pi f/f_s)}\right|.
$$

The DC gain is one by continuity. At the first null $f=f_s/N$ the response is zero. Its passband group delay is $(N-1)/(2 f_s)$ seconds. A unit impulse amid zeros has peak $1/N$ in the mean. A multiplier after a true spectral null has nothing to amplify. If only a downsampled mean survives, the original sequence is generally unrecoverable without additional assumptions.

Appendix D tested a 10-sample mean at 100 samples/s. A 10 Hz sinusoid vanished to numerical precision. A one-sample pulse fell from 1 to **0.1**. The same test retained the signed detail $d_t=x_t-m_t$ and reconstructed both signals as $m_t+d_t$ with maximum absolute error below $10^{-12}$. No predicted labels were needed. This exact identity applies at retained sample times when both components share timestamps and adequate precision. It gives no recovery guarantee after discarding residuals, clipping or decimation.

#### Implementation rule for all signal encoders

1. Capture the raw signed stream in a bounded local buffer. Keep timestamp, quality and calibration. Run a fast event detector before any averaging, resampling, binarization or quantization that could remove the target.
2. Compute several low-frequency views. At full rate retain the newest sample, signed detail, extrema, event time, derivative, duration above threshold, localized energy and phase where relevant. For nested smoothers $m^{(1)},\ldots,m^{(J)}$, retain $x-m^{(1)}$, $m^{(1)}-m^{(2)}$, through $m^{(J-1)}-m^{(J)}$ and $m^{(J)}$. They telescope to $x$ at common timestamps. Verify reconstruction and alert on a missing band.
3. Give the estimator explicit access to $x$, $m$ and $d$. Although $x$ is algebraically redundant given both other values, a restricted classifier may struggle to reconstruct a diagonal boundary. Fit joint features or use calibrated fusion. All three come from the same source.
4. Retain a short pre-event and post-event buffer when detail crosses a calibrated noise or change threshold. Include random quiet intervals for auditing missed events. Mark post-event samples as unavailable to the earlier prediction. Overwrite raw data only under authorized retention limits. Track the information lost if keeping just a summary.
5. Measure amplitude recovery, false alarms, missed transients, timing bias, directional error, probability calibration, delay and energy. Feed those measurements to the policy search. A smoother can improve a persistent signal and harm a short event in the same stream.

For a genuine end-to-end sensor chain, inject permitted reference tones, pulses and ramps of known amplitude across the useful frequency range. Compare reference, captured signal, transformed signal, encoded representation and final forecast on the same time base. Measure gain and delay by band. A **known nonzero** response can be partially corrected with a bounded equalizer. For a linear channel $Y=HX+N$ with uncorrelated noise, a Wiener estimate uses $G(f)=H^*(f)S_x(f)/(|H(f)|^2 S_x(f)+S_n(f))$. Estimate spectra on calibration data, cap gain and validate phase and causal latency. Use a better source or another channel where information is irretrievably absent. A low-noise analog preamplifier can help ahead of downstream electronics and quantization if it preserves headroom. Digital scaling of an already noisy channel multiplies signal and noise together.

#### Measured repair on two recorded rooms

Appendix E trains separate random forests with the same settings for each input representation, target and room. Compare the same rows within each table entry. Each channel's trailing average uses 15 consecutive samples, approximately 15 minutes in room A and 7.5 minutes in room B. The fast branch is the latest reading. The detail is that reading minus its own trailing mean. Target occupancy is binary. Smaller Brier loss is better.

| Data and target | Eligible test rows | Average alone | Raw alone | Average and detail | Raw, average and detail | Loss reduction from average alone to all three |
|---|---:|---:|---:|---:|---:|---:|
| A, current | 9,738 | 0.017174 | 0.010559 | 0.016581 | **0.010339** | 39.8% |
| A, about +5 min | 9,733 | 0.030435 | **0.018047** | 0.022848 | 0.018563 | 39.0% |
| B, current | 3,371 | 0.045433 | **0.042124** | 0.044468 | **0.042124** | 7.3% |
| B, about +5 min | 2,923 | 0.045664 | 0.044530 | 0.045568 | **0.044172** | 3.3% |

Room A uses the first 5,400 earlier observations from UCI 357 for fitting, one light channel and the later test file. Room B is [UCI 864, Room Occupancy Estimation](https://archive.ics.uci.edu/dataset/864/room%2Boccupancy%2Bestimation). It uses four light channels and manually recorded occupant counts converted to presence. The first 60% of rows train the models. The remainder test them. No windows cross a split or a cadence break exceeding five seconds from the nominal step. Forecast offsets are five and ten rows respectively. Future continuity is an evaluation eligibility check. At runtime record missing targets and gaps rather than silently omitting issued claims.

**What improved.** On room A's current-state test, average-only features produced 52 false positives and 132 misses. All three features produced 37 and 67. On room B, misses fell only from 151 to 142 among 238 occupied test rows. That is still poor sensitivity. For room A's five-minute forecast the raw sample alone had the lowest loss. Keep the simple path in the competition. These are two historical within-room comparisons with overlapping samples. Neither estimates performance on an arbitrary new site or establishes a universal filter gain.

#### Is the Markov forecast also attenuating a useful signal?

For a two-state chain with $\alpha=P(1\mid0)$, $\beta=P(1\mid1)$, $\rho=\beta-\alpha$ and equilibrium $\pi=\alpha/(1-\beta+\alpha)$, the forecast is

$$
p_h=\pi+\rho^h(p_0-\pi).
$$

As long as $0<\rho<1$, the contrast with equilibrium declines over time. Some decline is appropriate because the future becomes less certain. Excessive decline is measurable against later results. With the 5,400-row fit in Appendices B and C, $\pi\approx0.202$ and $\rho\approx0.98137$. At 60 minutes the model assigns less than 0.46 probability even if $p_0=1$. That is a structural limitation of this simple transition model. At zero lead $\rho^0=1$, so this mechanism cannot explain the deterioration in the current-state estimate.

A bounded diagnostic adjusts the contrast with the long-run rate,

$$
p'_h=\operatorname{clip}_{[0,1]}\{\pi+g_h(p_h-\pi)\}.
$$

Increasing the gain boosts departures in either direction. A gain of $1/\rho^h$ simply restores the current-state probability in this example. It discards the forecast dynamics. It need not produce the best predictions. Production should also test an improved transition model using time of day, operating schedule, changing load and duration, or a smooth calibration model fitted on a dedicated earlier period.

| Horizon | Contrast retained | Unadjusted challenger | Gain 1.25 | Undo all decay | Development-selected gain | Later loss with selected gain |
|---|---:|---:|---:|---:|---:|---:|
| Current | 100% | 0.011394 | 0.013616 | 0.011394 | 1.00 | 0.011394 |
| +5 min | 91.0% | 0.016912 | 0.018297 | 0.017618 | 1.40 | 0.018889 |
| +30 min | 56.9% | 0.061544 | 0.053516 | 0.058218 | 1.55 | 0.052888 |
| +60 min | 32.4% | 0.102466 | 0.093515 | 0.095728 | 2.00 | 0.079940 |

These are the four challengers from §9. A fixed 25% gain reduced loss by **13.0% at 30 minutes** and **8.7% at 60 minutes**, while worsening both shorter estimates. Appendix D also selected a separate gain on development rows from 0.50 through 2.00 in 0.05 increments. The largest allowed gain won at 60 minutes. Treat that boundary result as a reason to investigate model specification. The same development rows were used for policy selection, and the historical test period was examined before the gain hypothesis. All gain comparisons are exploratory. The later results cannot be used to retroactively promote the challengers.

**Decision.** Preserve samples before lossy transformations. Separately test correction of forecast shrinkage. Make gain, detector sensitivity, residual representation, window lengths and state duration candidates under the same independent scoring process. Use an unmodified path by default until a frozen alternative earns a benefit on a fresh forward cohort. Instrument gain in volts, digital filter gain by band and probability calibration by horizon are three different controls.


### Time the boost from deviation

**Trigger a change in how heavily SIRI uses fast evidence when reality departs from its prediction.** Detect the onset against the expected signal *before* admitting the new sample into that expectation. Maintain the correction while the evidence supports it. Release it as the slow estimate catches up. Store the undisturbed signal and ordinary estimate so every boost is testable.

#### An executed timing test

Appendix F uses the same data, cutoffs, trained fast and slow models and evaluation rows as Appendix E. The slow model receives the latest 15-reading mean. The fast model receives the latest raw reading. Both emit the probability of the same target. The gate sees no outcome labels.

1. Predict the next light reading with the mean of the **previous** 14 readings. For each channel compute the absolute surprise divided by its preceding standard deviation or a training-derived noise floor, whichever is larger. The floor is the greater of 1 lux and 5% of that sensor's training 95th percentile.
2. If any standardized surprise reaches 3, move immediately to the fast estimate. The instant version reverts on the next ordinary sample. The decaying version halves the remaining fast weight every three nominal sampling intervals. Reset after an unsupported gap.
3. In an exploratory extension, also give full weight to the fast estimate wherever the fast and slow probabilities differ by at least 0.25. This clause operates only on that sample and can retrigger. It tests persistence of meaningful disagreement after the initial shock has passed.

| Target | Slow only | Instant deviation | Deviation with decay | Decay plus disagreement | Always fast |
|---|---:|---:|---:|---:|---:|
| A, current | 0.017174 | 0.017046 | 0.013634 | 0.010785 | **0.010559** |
| A, about +5 min | 0.030435 | 0.028879 | 0.025217 | 0.020205 | **0.018047** |
| B, current | 0.045433 | 0.044254 | 0.042785 | 0.042160 | **0.042124** |
| B, about +5 min | 0.045664 | 0.044545 | 0.044262 | **0.044249** | 0.044530 |

These are Brier losses. On room A current state, the detector fired on 75 of 9,738 readings. There were 226 large disagreements. These sets may overlap. The extended timing rule cut loss by 37.2% relative to slow only. It had **58 missed occupied readings and 53 false positives**, versus 132 and 52 for slow only, and 64 and 53 for always fast. Thus the timed rule won on missed detections while always fast won on probability loss. These are sample counts, not distinct arrivals or alarm episodes.

The timed rule beat the slow estimate in all four comparisons and the always-fast estimate in only one by Brier. Room B's current-state rule still missed 142 of 238 occupied readings. Test other channels and improve sensitivity before relying on it. The extension was tried after inspecting the first timing comparison. An independent future cohort is required. The tested gate computed both paths every time. It establishes no energy saving.

#### General form for the adaptive controller

For a continuous sensor, let $\hat x_{t|t-1}$ be the forecast from the prior prefix and $\sigma_{t|t-1}$ its calibrated predictive spread. Compute

$$
z_t=\frac{x_t-\hat x_{t|t-1}}{\max(\sigma_{t|t-1},\sigma_{\min})},
\qquad
e_t=|p^{\rm fast}_{t,h}-p^{\rm slow}_{t,h}|.
$$

In a periodic system predict the expected waveform at its phase or angle. In a moving system condition on velocity, load, acceleration and plausible braking or inertia. A large but expected swing should produce a small innovation. Monitor both the signed deviation and its magnitude so SIRI can tell an unexpected fall from a rise. For several channels, use a validated joint covariance or calibrate the maximum-channel trigger separately for each sensor count. An unadjusted three-standard-deviation heuristic has no universal false alarm rate.

A transparent trigger, memory and blend matching Appendix F is

$$
u_t=\mathbf1\{\max_j |z_{j,t}|\ge k\},\quad
r_t=\max\left(u_t,2^{-\Delta t/T_{1/2}}r_{t-1}\right),\quad
w_{t,h}=\max\left(r_t,\mathbf1\{e_t\ge d_h\}\right),
$$

$$
p^{\rm output}_{t,h}=p^{\rm slow}_{t,h}
+w_{t,h}\left(p^{\rm fast}_{t,h}-p^{\rm slow}_{t,h}\right).
$$

The gain here applies to the **difference**. A fall from 0.8 to 0.2 with weight 0.75 produces 0.35. A rise from 0.2 to 0.8 produces 0.65. The correction can move probability up or down. With $0\le w\le1$ the blend stays in range. The earlier contrast multiplier $g_h$ is separate. Do not stack both corrections without evaluating their interaction.

#### How SIRI improves the timing rule

- **Attack.** Compare an immediate trigger, corroboration by a second independent channel and persistence for a learned number of samples. Preserve single-sample events for tasks where they matter. Flag saturation, sensor disconnects, clock jumps and isolated interference before trusting a large residual.
- **Sustained deviation.** For slow changes below the instantaneous threshold, test one-sided cumulative sums $C_t^\pm=\max(0,C_{t-1}^\pm\pm z_t-k_0)$. Compare to a frozen threshold and define reset behavior. Tune under realistic serial dependence. A slow bias and a real physical change require different responses.
- **Release.** Compare a decay tied to measured relaxation time, separate entry and exit thresholds, a minimum hold, and evidence of realignment over multiple samples. Reassess prolonged disagreement. A persistent sensor fault should lead to degraded mode or a request for a reference measurement.
- **Learning.** Search over predictor, scale floor, onset threshold, time constant, holding rule, release threshold, gain limit and forecast horizon. Keep inactive, always fast, static fusion and incumbent baselines. Evaluate full episodes including quiet periods. Record onset delay, false alarms per hour, missed episodes, peak distortion, recovery time, probability loss, energy and downstream cost.
- **Audit.** Log the expected sample, actual sample, source time, signed innovation, predicted noise, quality, operating regime, gate before and after, fast and slow outputs, reason, candidate version and later independent result. Estimate whether boosting helped with paired shadow losses $B_{\rm ordinary}-B_{\rm boosted}$ on comparable observations. If the chosen action changes the physical process, use a valid intervention comparison instead of treating the unexecuted outcome as known.


### Correlating multiple sensors across different time scales

**Measure three relationships separately.** Determine whether sensors move together, whether one provides additional predictive information after accounting for the others, and whether a physical mechanism explains the connection. A strong relationship in any one test does not settle the other two.

#### What the five-group experiment showed

Appendix H uses room B's four light sensors, four temperature sensors, four sound measurements, one CO₂ sensor and two passive infrared motion sensors. Exclude the supplied CO₂ slope because it derives from the same channel and its precise online availability is unnecessary. Keep all 15 channels separate during joint modeling. For a descriptive correlation matrix only, average within each family at matching instants. Each entry is a Pearson correlation of levels on 4,836 eligible training windows. The binary motion group describes the fraction of two detectors active.

| Sensor group | Light | Temperature | Sound | CO₂ | Motion |
|---|---:|---:|---:|---:|---:|
| Light | 1.00 | 0.70 | 0.63 | 0.59 | 0.69 |
| Temperature | 0.70 | 1.00 | 0.50 | **0.84** | 0.52 |
| Sound | 0.63 | 0.50 | 1.00 | 0.46 | 0.67 |
| CO₂ | 0.59 | 0.84 | 0.46 | 1.00 | 0.47 |
| Motion | 0.69 | 0.52 | 0.67 | 0.47 | 1.00 |

The high temperature–CO₂ association is compatible with shared occupancy, slow room dynamics or other external inputs. In the measured test, sound and motion individually predicted occupancy better than either of those highly correlated channels.

| Inputs or combination rule | Current Brier | False positives / misses now | About +5 min Brier | False positives / misses later |
|---|---:|---:|---:|---:|
| Light | 0.042124 | 0 / 142 | 0.044172 | 10 / 122 |
| Temperature | 0.049060 | 17 / 188 | 0.050604 | 30 / 151 |
| Sound | 0.007728 | 18 / 17 | 0.006978 | 19 / 3 |
| CO₂ | 0.012469 | 12 / 38 | 0.015566 | 14 / 46 |
| Motion | 0.007627 | 27 / 0 | 0.009171 | 27 / 0 |
| One model across all sensors | 0.042124 | 0 / 142 | 0.044887 | 10 / 122 |
| Joint model refit without light | 0.006620 | 18 / 0 | **0.004963** | 17 / 0 |
| Mean probability from five separate models | 0.010304 | 3 / 10 | 0.011441 | 12 / 2 |
| Median probability from five separate models | **0.004484** | 6 / 11 | 0.005167 | 12 / 1 |

For current occupancy, the first light sensor had a maximum empty-room reading of 91 lux and minimum occupied reading of 105 lux during training. In the test period the corresponding extrema were 7 and 2 lux. The separation that supported the training rule disappeared. The joint model's results are consistent with dependence on that shortcut. The archive does not establish whether daylight, switch use, mounting or another cause changed. Record the observed shift and request a discriminating observation.

There were 3,371 eligible current estimates with 238 positives and 2,923 later estimates with 198 positives. A missed reading is a sample, not an independently missed entry into the room. All groups used the same feature recipes, chronological split and random forest settings from Appendix E. The median rule and removal experiments are exploratory tests of robustness. A median of correlated classifiers can fail together. It does not certify truth or calibrated confidence.

**Response timing.** A controlled signal delayed by seven samples in added noise produced a recovered peak at seven samples with correlation 0.897. For the room data, only two occupancy changes occurred at eligible training origins after the continuity and history checks. The exploratory first-difference peaks printed in Appendix H cannot establish physical response times. Require repeated independent changes over varied conditions before estimating stable delays.

#### Alignment and fusion procedure

1. **Register the measurement process.** Store source, units, axes, position, calibration, response curve, clock error, sampling jitter, transport delay, filtering history, failure group, quality and lineage. Separate shared power, enclosure, clock, network and calibration dependencies. Several transducers can have a shared failure mode.
2. **Align on event time.** Estimate clock offset and drift using synchronization events independent of the target. Correct characterized instrument delay. Retain uncertainty and both original clocks. Treat physical travel time as evidence. Never shift a channel to maximize test-set performance. No interpolation through future or long missing intervals.
3. **Keep native scales.** A high-rate microphone may contribute a short energy envelope alongside a low-rate pressure trend. Make the aligned state update asynchronous if rates differ greatly. Between updates, propagate each channel's age and uncertainty. Never count a held value as a fresh observation at each faster tick.
4. **Estimate dependence at multiple lags.** On jointly valid pairs, compute $\rho_{ij}(\ell)=\operatorname{corr}(x_i(t),x_j(t+\ell))$ for physically plausible positive and negative lags. Report peak direction, confidence, support, secondary peaks, timing uncertainty and operating regime. Positive lag means the first signal leads the second by this definition. Compare levels, changes and residuals after removing known schedules and common inputs. Use rank correlation for monotone nonlinear relations and cross-spectral phase for periodic signals. Test added nonlinear prediction out of sample.
5. **Control false discoveries.** With $D$ sensors there are $D(D-1)/2$ distinct pairs before considering lag, frequency or regime. For 15 channels that is 105 pairs. Restrict searches by physics, preserve serial dependence in null comparisons, account for multiplicity and confirm on fresh episodes. A peak selected from hundreds of lags needs a separate test.
6. **Test incremental value.** Refit with and without each group on identical splits. Compute $\Delta_j=L_{\rm without\ j}-L_{\rm all}$. A positive result favors inclusion in that setting. A negative result may reveal a shortcut, redundancy, noise or unstable interactions. Test explicit pair terms, different failure regimes, dropout, duplicated channels and a missingness-only baseline. Do not use test-derived rankings directly as live weights.
7. **Choose fusion by physical job.** For calibrated probes measuring the *same* scalar quantity, covariance-aware weights can take the form $w=\Sigma^{-1}\mathbf1/(\mathbf1^\top\Sigma^{-1}\mathbf1)$ under unbiased linear measurement assumptions. Estimate error covariance against independent references. Regularize ill-conditioned estimates and bound unstable weights. For different quantities use a joint observation model, a multirate state estimator or a calibrated combination of out-of-sample per-group predictions. Never average raw lux, ppm and temperature.
8. **Interpret conflict.** If a single channel deviates, check sensor faults and local disturbances. If many channels shift together, check shared resources, synchronization, common interventions and environment. If changes travel through the network in a repeatable order, propose a delayed mechanism. Keep plausible alternatives until a test distinguishes them.

Treat a lagged association as a candidate edge carrying source, target, allowed delay distribution, sign, regime, known conditioning variables, model gain, supporting episodes and evidence status. Maintain separate graphs for shared measurement lineage, predictive associations and supported causal relations. This prevents a derived feature from appearing as a second witness or a correlation from silently becoming a causal assertion.


## 4. Current state and Markov transitions

### Choose a state that is independently testable

Define the physical state separately from instrument health and from the software workflow. An initial pump state can represent `no_delivery`, `starting`, `steady_delivery` and `reduced_delivery`. Define modes with an independent reference flow trace, a time scale, thresholds, minimum dwell and rules for uncertain boundaries. Instrument health can represent `usable`, `drifting`, `clipped` or `missing`. A physically stopped pump and a disconnected sensor have different consequences. The estimation service can abstain in either case.

Let $S_k$ be the physical mode, $z_k$ new evidence, $u_k$ an action, $d_k$ the time spent in that mode, and $b_k(i)$ the probability of state $i$ after observing the permitted history. Use row vectors. For a fixed step,

$$
P_{ij}(u,\Delta)=\Pr(S_k=j\mid S_{k-1}=i,u_{k-1}=u,\Delta),\qquad
P_{ij}\ge0,\quad \sum_jP_{ij}=1.
$$

The first-order Markov assumption is a hypothesis that the selected state and context summarize relevant history. Test whether older observations still predict the residuals. If they do, enlarge the state with load, temperature, recent trend, elapsed duration or system regime. A hidden semi-Markov model can represent non-geometric dwell times. Model a continuous variable such as pressure alongside the discrete mode when its trajectory matters.

### Estimate transitions without leaking evaluation labels

From reference-labeled training episodes, count valid adjacent transitions at the specified cadence, within a single device session, state definition and action regime. For allowed edges use

$$
\widehat P_{ij}=\frac{C_{ij}+\alpha_{ij}}{\sum_{r\in A_i}(C_{ir}+\alpha_{ir})},\quad j\in A_i.
$$

$A_i$ is the set of permissible successors. Keep prohibited edges at zero. Use positive prior counts on plausible but unobserved edges. A row without support needs a registered prior, pooling with a compatible population or abstention. Keep priors, sample counts and fit dates. For hidden training states, use fitted expected transitions from a training-only forward-backward procedure and anchor state identities with independent labels. Never treat the model's own most likely label as a verified transition.

For adaptive research, test sliding counts over the last $M$ eligible transitions or decay old counts by $2^{-\Delta/T_{1/2}}$. Add each mature transition once. Remove expired contributions with their IDs. Record the effective support, parameter version and cutoff. Maintain a frozen comparison model. Calibration, transition learning and promotion must use distinct evaluation partitions.

### Filter the current state

First predict from the last state. Then weight by the likelihood of the new evidence and normalize.

$$
\tilde b_k(j)=\sum_i b_{k-1}(i)P_{ij},\qquad
b_k(j)=\frac{L_k(j)\tilde b_k(j)}{\sum_rL_k(r)\tilde b_k(r)}.
$$

$L_k(j)$ describes the newly observed data under state $j$. Use joint likelihoods or an empirically calibrated fusion model for correlated sensors. A microphone recording, its RMS and a learned embedding from that recording share one origin. Multiplying three marginal likelihoods can make confidence artificially high.

**Choose one window policy per estimator.**

| Policy | Update | Consequence |
|---|---|---|
| Rolling recomputation, used in Appendix A | Restart from a declared prior at the left edge, then process each sample in the trailing window once | Bounded memory, full recalculation, deliberate forgetting of earlier evidence |
| Incremental filtering | Carry the previous posterior and ingest only the new block, conditioning on recent context where appropriate | Efficient. Old evidence persists through the state. Maintain checkpoints for replay |
| Direct sequence model | Map one permitted history to a calibrated state distribution | Compare directly or train a joint fusion model. Avoid a second Bayesian update using the same evidence |

A 10-second window moving in one-second steps reuses nine seconds. Feeding every full window to an incremental filter as independent evidence repeats most observations. If a classifier yields $q(j\mid z)$, it already includes a prior. Only under compatible calibration, class-conditional distributions and a known positive training prior can $q(j\mid z)/\pi_{\rm train}(j)$ serve as a proportional likelihood for **new** evidence. Validate this conversion against held-out sequences.

For a regular cadence with $m$ unobserved steps, propagate through $P^m$ over the elapsed steps exactly once. Model informative missingness if sensor loss depends on state. For irregular intervals fit time-specific transitions or a validated continuous-time generator $Q$ with $P(\Delta)=\exp(Q\Delta)$. Long gaps, zero normalizers, unsupported regimes or invalid frames produce explicit quality flags. Compute tiny likelihoods in log space.

Return the full posterior, most likely state, entropy $-\sum_i b_k(i)\log b_k(i)$, measurement age, dwell estimate, quality and model version. Entropy describes concentration under the fitted model. Test reliability against actual outcomes. When reconstructing the past using later evidence, save a separate smoothed estimate. A smoother can help diagnose errors but cannot replace the original answer.

## 5. Forecasting with exact methods and Monte Carlo

### Define the event before choosing an algorithm

| Question | Forecast target |
|---|---|
| Is water flowing now? | Current posterior for a state measured at the same instant |
| Will water be flowing at the deadline? | Marginal state probability at a fixed endpoint |
| Will at least 1 L have arrived? | Distribution of accumulated delivery over the trial |
| Will flow stop at least once? | First passage into the stopped state, even if flow recovers |
| How much longer will an enrolled computer be available? | Time until withdrawal with a right-censoring rule |
| Will the next model improve service? | Paired future loss difference and resource use across a declared workload |

For a homogeneous chain, $b_{k+h|k}=b_kP^h$. Under a declared varying scenario multiply the corresponding matrices in chronological order. Use an absorbing-state construction for a first-hit probability or augment the state with a count or accumulated quantity. Small finite problems admit exact dynamic programming. Preserve that calculation as a regression check for faster or more general simulators.

For volume in litres with flow in L/s,

$$
V_T=V_t+\sum_{r=1}^{H}q_r\Delta_r,\qquad
p_{\rm event}=\Pr(V_T\ge1.00\ {\rm L}\mid\mathcal I_c,\text{scenario}).
$$

If $V_t$ is uncertain, preserve its joint distribution with flow, state and sensor bias. Starting every revision at zero changes the question. With unequal steps use the actual integration intervals and record the integration convention.

### Simulate physically possible paths

1. Freeze the origin, state distribution, evidence digest, endpoint, action policy, exogenous input model and parameter version.
2. For each path, draw a compatible parameter set and latent initial condition. For a labeled transition model one option is a Dirichlet draw per row from training counts plus prior. For an uncertain initial state that depends on these parameters, use joint posterior draws or refilter under the draw. Hold persistent parameters and calibration biases fixed within that path.
3. Advance the state and continuous dynamics, respecting durations, bounds, joint innovations, sensor delays and shared disturbances. Apply feedback actions only to the simulated observations the policy would actually have at that step.
4. Record endpoint, integrated quantity, first passage, duration and cost. Simulate reference measurement error only when the target itself is a measurement. Track invalid paths and their causes. Silently dropping them biases results.
5. Return empirical event probability, mean, relevant quantiles, tail probability, numerical uncertainty, scenario assumptions, simulation provenance and any unsupported region.

For independent, equal-weight paths with indicator $I_r$,

$$
\hat p=\frac1N\sum_r I_r,\qquad
\widehat{SE}_{MC}=\sqrt{\hat p(1-\hat p)/N}.
$$

At a fixed sample size the worst-case normal approximation for a 95% half-width $\epsilon$ gives $N\approx\lceil1.96^2/(4\epsilon^2)\rceil$, or 9,604 draws for one percentage point. Use a Wilson or exact binomial interval near zero or one. Zero observed failures in $N$ independent paths gives a one-sided 95% upper bound $1-0.05^{1/N}$. Weighted or correlated simulations need a suitable variance estimator. If stopping adaptively, use a valid sequential bound or a frozen budget and predetermined decision looks.

**Precision is conditional.** More paths reduce numerical noise. They cannot fix an incorrect transition law, omitted common cause or biased sensor. Report sensor uncertainty, parameter uncertainty, trajectory variation, evidence of distribution shift and Monte Carlo error separately. A model with a precisely simulated but poorly calibrated probability needs better observations or a different model.

## 6. How SIRI confirms or challenges an AI answer

### Turn an answer into testable claims

Break the answer into atomic statements before scoring. Each carries a subject, quantity, spatial frame, time or window, units, comparison rule, uncertainty, supporting observations, independent reference, scenario, eligibility conditions and an observation that could contradict it. Link the original words to structured claims. Keep advice and value judgments distinct from predictions.

| AI statement | Evidence that can settle it | Interpretation while evidence is pending |
|---|---|---|
| “The motor is rotating now.” | Independent tachometer aligned to the claimed instant | A compatible vibration signature supports the estimate |
| “Water is flowing now.” | Calibrated outlet flow during the same interval | Motor sound alone is insufficient |
| “At least 1 L will arrive by 30 seconds.” | Independent collected volume at that outlet and deadline | Score every frozen probability at its own lead time |
| “A restriction caused reduced flow.” | A discriminating test of the mechanism with plausible alternatives controlled | A predictive association remains a hypothesis |
| “This model improves SIRI.” | Paired independent results against the frozen incumbent across the intended population | A simulation or development gain establishes a candidate for further testing |

### Three distinct checks

1. **At issue time, check consistency.** Compare a proposed answer with the filtered state, physical constraints and predicted consequences. Reject impossible units or chronology. For a proposed event with AI probability $q$ and model probability $p$, log $|q-p|$ and shared evidence. If the AI copied the filter, record a single estimate. If they disagree materially, identify the missing measurement that would separate explanations.
2. **As time advances, check the trajectory.** At the next aligned observation compare its value with the distribution predicted *before* seeing it. Record the innovation $e_k=z_k-\widehat z_{k|k-1}$ and, where justified, normalized residual $e_k^\top S_k^{-1}e_k$ using predictive error covariance $S_k$. Use a separate symbol in code for covariance and physical state. A sustained bias, missing peaks or unexpected timing can trigger investigation. Then ingest the observation and issue a new version. Preserve prior scores.
3. **At maturity, check the exact claim.** Match the withheld measurement to the original target, location, action, units and time. A confirmed final volume cannot independently certify a particular motor state at an earlier moment. With no state label, report indirect predictive performance and leave the state unverified.

A reference can support, contradict or leave a factual assertion unresolved. A probability of 0.8 followed by one non-event has loss 0.64. Its long-run calibration is still unknown. Across comparable predictions near 0.8, check whether approximately 80% occur. Simulations, votes by models and reconstructions using later data cannot supply an independent reference.

### Reconcile forecasts and observations

| Record condition | Status | Effect on aggregate performance |
|---|---|---|
| Target or reference is still due | `pending` | No outcome score. Show outstanding count and age |
| Matched independent bounds resolve the event | `resolved` | Score each eligible version once. Record event occurrence separately from decision correctness |
| Bounds touch or straddle the threshold under the conservative rule | `unresolved` | No binary label. Count and request a better observation if useful |
| Reference permanently absent or follow-up ends early | `missing` or `censored` | Count by reason. Use appropriate survival methods only for a defined time-to-event contract |
| Different action occurred from the forecast assumption | `scenario_changed` | Keep for audit. Do not use the realized event to verify the unexecuted action |
| Invalid clock, provenance, target match or units | `invalid` | Quarantine, report and investigate. Never award success |

For the pump, use an instrument bound $[L,U]$ after unit conversion. To retain the current conservative policy, record `met` for $L>\theta$, `not_met` for $U<\theta$ and `unresolved` otherwise. A mathematical event $V\ge\theta$ includes equality. A future contract may accept $L=\theta$ when the bound warrants it. Version that rule and score both competitors identically. For a reported standard deviation, define an interval rule explicitly. Document the measurement model used to construct an interval.

The action rule may abstain while still reporting a usable probability. Score that probability if the outcome resolves and report the abstention separately. Where no probability exists, report missing output and its decision cost. A selective model must not improve by declining its most difficult cases.

### Measure performance over time

- **Binary events.** Brier loss $B=(p-y)^2$. Compare to persistence, calibration-only baselines and the deployed model on identical cases. Report the sample counts, probability bins, average forecasts versus observed rates, false positives and missed events. Use skill $1-\bar B/\bar B_{\rm base}$ only when the denominator is positive.
- **Multiple states.** Score $\sum_j(b_j-\mathbf1\{y=j\})^2$ against directly observed state labels, with the unhalved convention. Report per-state recall, switch delay, transition errors, dwell-time bias and confusion by regime.
- **Continuous values.** Report MAE in physical units, interval coverage and width, plus a proper distribution score such as CRPS. For independent draws $X,X'$ from the forecast, $\mathrm{CRPS}=E|X-y|-\tfrac12E|X-X'|$. Match the forecast to the same observed quantity or explicitly convolve with registered reference error.
- **Time to event.** Register censoring and observation limits before scoring. Do not recode incomplete follow-up as “the event never happened.” Use fixed-horizon scores on sufficiently followed cases and separately report exclusions and censoring assumptions.
- **Work completed.** Publish eligible, committed, late, missing, abstained, matured, resolved, confirmed and contradicted counts. Include failure and delay costs, energy, memory and transfer. Measure calibration and coverage by site, device, subgroup, regime, selected time scale and lead.

Maintain two views. The operational monitor can use a trailing or exponentially weighted loss over mature cases, with age anchored to target time and an explicit as-of date. Keep a parallel view of label arrivals to expose delayed failure reporting. The release evaluator uses locked cohorts with fixed maturity rules. Never select the most flattering monitoring period after seeing the results. Estimate remaining uncertainty from independent episode, device or site blocks. Related forecasts, replicated simulations and multiple observers of one event do not create additional trials.

**One outcome, many lead times.** Assign a target ID before any prediction. Within each model and lead bucket, select a single eligible origin by a frozen rule, such as the latest commitment before a named cutoff. Preserve all others for diagnosis. Compare models on the same target set and publish unmatched cases. For an overall score, normalize the registered lead weights within each target, then average targets within sites before applying site weights. Use the same missing-output policy in every version.

### Causal challenge

In a simulator let $X_t=U_t$. World A follows $Y_{t+1}=X_t$ and world B follows $Y_{t+1}=U_t$. Their observed histories can be identical. Change $X_t$ alone while keeping $U_t$ fixed. Only A responds. The proper answer before that experiment is that the mechanism remains unidentified.

In the field, record actions, plausible common drivers, delayed responses, sensor travel times, selection bias and the policy that decided whether to intervene. Compare identifying assumptions and competing predictions. A change in policy can prevent the forecast failure. Score the executed conditional policy and log the unexecuted scenario separately. Use independently justified experiments or a defensible causal design to estimate effects. Report unsupported counterfactuals as unverified. Keep early trials observational and restrict experiments to authorized actions.

### Train SIRI to investigate unexpected effects

**A deviation opens an investigation.** The observation may be evidence of an external influence, a change inside the system, a sensor fault, a missing input, model error or ordinary variation. Preserve the anomaly before correction. The fast control path can update the present estimate while a separate diagnostic path investigates its origin. A gain correction must not erase the evidence used to decide whether it was needed.

#### Build ordinary training examples around an event

| Stage | Inputs | Target and check |
|---|---|---|
| Learn expected behavior | Clean prefixes, operating history, actions, weather, power quality, load and known resource constraints | Predict the next observation and uncertainty. Check nominal error and alarm rate by regime |
| Learn anomaly detection | Real disruptions, normal transitions, labeled sensor faults, synthetic changes with known onset | Detect deviations, localize affected channels and estimate onset interval. Check delay, misses and false alarms per hour |
| Learn competing explanations | Event histories plus independently established causes, negative cases, shared drivers, absent sensors and mixed events | Rank mechanisms and predict the next observations under each. Allow unknown and multiple causes |
| Learn what to measure | Costs, feasible observations, simulated alternatives and completed diagnostic episodes | Select a measurement or authorized test with expected information value. Verify whether it resolved ambiguity at acceptable cost |
| Learn from delayed evidence | Immutable predictions, independently acquired reference, actions taken, alternative explanations and outcomes | Score predictions and causal claims separately. Update reliability by source, condition and horizon |

Model the hidden process as $s_{t+1}=F(s_t,u_t,e_t,\eta_t)$ and each channel as $x_{j,t}=H_j(s_t,e_t,b_{j,t},\epsilon_{j,t})$. Here $u_t$ is a recorded action, $e_t$ represents environmental or shared resource inputs, $b_{j,t}$ is instrument bias, and $\eta,\epsilon$ are disturbances. An outside event can affect the physical process, a measurement or both. Specify which route each hypothesis predicts.

For the pump, compare inlet conditions, supply fluctuations, downstream demand, internal changes and sensor bias. For a compute node, compare device contention, common upstream congestion, thermal limits, background tasks, instrument drift and a software rollout. Start from a context-conditioned forecast. If predicted variation from an outside factor already explains the reading, avoid labeling normal response as a fault.

1. **Capture an episode.** Freeze the pre-event forecast, raw multichannel history, deviations, quality flags, recorded actions and outside conditions. Preserve both unexpected events and matched uneventful episodes. Prevent selection bias by randomly auditing time outside alarm periods.
2. **Generate competing accounts.** For each candidate record expected order, sign, magnitude, persistence, unaffected channels, negative controls and evidence that would weaken it. Include an unknown mechanism. Use temporal structure and conditional tests such as PCMCI for candidate discovery where their assumptions fit. Test plausible confounders, feedback and delayed common inputs.
3. **Predict distinguishing observations.** Reject causes that cannot precede the effect within clock and propagation uncertainty. Fit mechanism-specific predictions on training episodes. Compare their transfer across independent environments. When using probability updates, apply likelihoods only to new, conditionally modeled information. High relative support among a poor set of explanations remains a reason to abstain.
4. **Seek a decisive test.** Prefer an independent sensor, a matched natural change, a permitted replay or a controlled simulation. Specify the effect, comparison action, reference population, confounders and identification assumptions before testing. An association that predicts an event can be useful even when its causal route remains unknown.
5. **Label only what was established.** Use `candidate`, `predictive_only`, `supported_under_assumptions`, `contradicted` or `unresolved` with linked evidence. A simulated cause labels the simulated world. A technician report without a discriminating test is a separate grade of evidence. Retain rejected hypotheses for negative training and calibration.

**Executed causal control.** Appendix G learns a normal latency baseline and fits two regressions from simulated histories where local activity and outside demand always move together. Both fit the same excess delay. A 130 ms reading against roughly 100 ms expected triggers investigation. In a controlled simulator with external demand held high and local activity removed, the two regressions predict 100.09 and 130.14 ms. Independent simulated responses near 100.10 and 129.98 ms select the respective mechanisms under the declared model. A mixed response of 115.18 ms selects neither. A separate reference disagreeing with the first sensor sends the issue to instrument review.

For a field claim about causality, score prediction of the observed response under an identified comparison. Log false accusations of a specific cause, missed alternatives, time to resolution, diagnostic cost and the fraction left unresolved. A causal-training loss can be masked when no qualifying label exists. Unresolved examples still train uncertainty and measurement selection. Do not generate confident cause labels from the AI's own provisional explanation.


## 6A. Reconstructing failure chains from a system model

**What changed first, how could the effect travel through this particular system, and which new observation would separate the competing explanations?** Start with the components and their known relationships. Use current condition, recent history and operating context to predict what each instrument should report. When predictions fail, trace the discrepancies in both directions. Work backward toward candidate causes and forward toward consequences that can be independently checked.

The two examples below use invented histories to demonstrate reasoning. The clinical example is a design exercise for professional review. The numbers are neither diagnostic thresholds nor real observations. The prior experiments in this document did not validate automotive or medical diagnosis.

### From a sensor reading to a testable mechanism

Keep a versioned model of the system type and a separate history for each instance. The first describes physical connections, transport paths, control loops, expected delays, conservation laws and known limits. The second describes what is installed or known about the individual, baseline ranges, maintenance or health history, interventions, calibration, recent regime and gaps. Allow the individual baseline to differ from the population model. Retain the last independently verified healthy reference so that a long-running fault cannot quietly become normal.

| Record | Required information | Learning consequence |
|---|---|---|
| System instance | Identity, configuration version, effective dates, relevant history, operating conditions | Apply only models compatible with this instance at the time of observation |
| Measurement binding | Instance, physical site or specimen, quantity, units, method, instrument, orientation where applicable, valid interval, sensor delay, uncertainty, root sources | Preserve raw readings, derived estimates and unobserved state as distinct objects |
| Mechanism hypothesis | Components and links, operating range, expected sign, strength, delay interval, plausible shared drivers, contradictions and missing measurements | Update support for each link separately. Represent feedback across time and competing or concurrent faults |
| Decision record | Evidence cutoff, available options, selected observation, anticipated gain, cost, response if positive or negative, stop rule | Learn which context makes an observation valuable. Include checks that proved unhelpful |
| Outcome record | Independent source, observed value or result, applicable link, time, quality, alternative explanations, resolution status | Update only supported claims. Correct prior scores through a new version when the reference changes |

For an observed change at time $t$, compare the measurement with a prediction made without using that measurement. Evaluate the residual under each mechanism, including the expected joint variation of related sensors. A state filter can track a slow underlying deterioration plus fast disturbances. Markov transitions can describe regime changes and Monte Carlo paths can predict the range of possible consequences. Identical simulations repeated on other computers do not verify the mechanism.

**When to stop narrowing the possibilities.** If every remaining hypothesis predicts the same readings within noise and timing uncertainty, report the shared portion of the chain and leave the disputed link open. Ask which new measurement would make those predictions diverge. Its value depends on sensor placement, independence, error, delay and whether the result could change the decision. Additional noisy evidence can also widen uncertainty or expose a missing hypothesis. See [Daigle, Roychoudhury and Bregon on model-based sensor placement](https://ntrs.nasa.gov/citations/20190001644) and [Valancius et al. on jointly informative observations](https://proceedings.mlr.press/v235/valancius24a.html).

**Implementation check.** Appendix J tests nine exact-match fixtures. It catches wrong instances, missing or displaced measurement sites, a lapsed mapping, late availability, shared or missing provenance and a serum versus urine mismatch. An unmatched record can still inform another part of the model. Matching metadata does not prove correct physical installation. Production additionally needs calibration, clock uncertainty, unit conversion, permissions and validation of shared errors as specified in §§3 and 8.

### Two examples at a glance

| Question | Car | Human body |
|---|---|---|
| What does SIRI see? | Oil pressure falls while coolant temperature rises | Weight, resting heart rate and blood pressure rise. A blood test shows lower albumin |
| What does SIRI know beforehand? | Engine design, cooling and lubrication paths, oil grade, service history, baseline pressure at matched temperature and RPM | Relevant history, usual measurements, medication changes, activity, kidney and liver trends, measurement methods |
| What remains hidden? | Heat rejection, actual lubricant supply and flow, viscosity and internal condition | Fluid distribution, protein production and loss, cardiac pressures, kidney function |
| Which observation separates the first alternatives? | Actual oil temperature and independent evidence of pressure at the same operating point | Comparison of serum albumin with urine albumin loss and clinical evidence of fluid accumulation |
| What can remain unresolved? | Whether a particular electrical, hydraulic or mechanical component initiated the sequence | Which disease initiated the changes and whether several processes contributed |

### Example 1. The car

**Known system.** This hypothetical car has an electric radiator fan, a fan command and an independent speed reading. Its history includes measured engine speed, vehicle speed, load, ambient temperature, coolant outlet temperature, oil temperature and main oil gallery pressure. Oil level is a separate measurement. A second dashboard display reading the same pressure sender is one observation repeated.

Use the correct engine configuration and manufacturer limits. Some vehicles have a pressure warning switch, a calculated display or a variable-displacement pump. A binary switch cannot supply a continuous pressure trace. A warning about dangerously low oil pressure calls for stopping safely and switching off the engine per the vehicle manual. Analyze existing logs and qualified service evidence. Do not keep the engine running to collect evidence.

#### Observation sequence

| Evidence arriving in the hypothetical log | Change in interpretation | What to distinguish next |
|---|---|---|
| Oil pressure decreases while temperature increases | Confirm the temperature channel. Coolant outlet, oil sump and bearing housing indicate different processes | Compare RPM, load, vehicle speed, ambient conditions, sensor accuracy and event order |
| The car is in slow traffic. Coolant temperature departs from its normal range first. Oil temperature then rises and gallery pressure later falls | A heat-rejection problem becomes plausible. Temperature-dependent viscosity may mediate the pressure change | Is pressure anomalous even at the measured oil temperature and speed? |
| A separate pressure reference supports the lower pressure. The value is close to the expected value for this hotter oil at the same RPM and load | A sender-only explanation loses support. The pressure drop can be explained by temperature in this range | What caused the abnormal rise in temperature? |
| Fan command is high and independently observed fan speed remains zero during the required interval | Evidence localizes a failure to the commanded cooling-airflow path | Check for independent evidence of motor motion, supply, control and physical airflow. A failed feedback sensor can also indicate zero speed |
| A service record confirms failed fan operation. After correction, an independent comparable record shows normal cooling and a return to the prior pressure relationship | The cooling-first chain gains support from an intervention and recovery | Did a residual lubrication problem remain? Were other repairs or operating changes made at the same time? |

**Candidate chain supported by this sequence**

```mermaid
flowchart TD
    A[Reduced vehicle airflow] --> C[Insufficient radiator airflow]
    B[Commanded fan fails to move air] --> C
    C --> D[Reduced heat rejection]
    D --> E[Coolant temperature rises]
    D --> F[Oil temperature rises]
    F --> G[Oil viscosity decreases]
    G --> H[Gallery pressure can fall]
    I[Engine speed and pump control] --> H
    J[Oil supply and internal condition] --> H
```

The temperatures have a common upstream explanation in this candidate. Their order alone does not establish that the coolant directly heated the oil. Check the installed heat exchangers and actual fluid paths.

#### The decisive comparison

Build two predictions from previously qualified operating data. Let $C$ include speed, load, ambient conditions, warm-up state, oil grade and pump control mode. Let $T_o$ be measured oil temperature. Define

$$
r_{\rm overall}=P_{\rm obs}-E(P\mid C,\text{healthy}),\qquad
r_{\rm conditional}=P_{\rm obs}-E(P\mid C,T_o,\text{healthy}).
$$

For illustration only, suppose pressure is usually 300 kPa at this operating point under ordinary thermal conditions. The hot-oil model predicts 230 kPa with a validated prediction interval of 210–250 kPa. The recorded pressure is 225 kPa. The overall deviation is −75 kPa and the unexplained conditional deviation is −5 kPa. SIRI should investigate why the oil got hot. A pressure reading of 155 kPa in precisely the same context would leave −75 kPa unexplained even after conditioning on oil temperature. SIRI should retain a separate lubrication or measurement fault. All values and bounds in this calculation are synthetic.

Keep both residuals. Conditioning on a mediator can explain away part of a genuine system failure. A thermally explainable pressure drop can still violate an absolute operating limit. If the temperature lies outside the validated model range, mark the conditional prediction unsupported.

| Alternative history | Interpretation |
|---|---|
| Pressure drops first at unchanged oil temperature and RPM, with corroborating evidence of insufficient oil supply | A lubrication-first path becomes more plausible. Reduced lubricant delivery can lead to local friction and heating. Gallery pressure alone cannot quantify bearing flow |
| Pressure sender falls while an independent, comparable reference remains stable | Investigate the sender, wiring or data path. Continue evaluating the real temperature change separately |
| Fan fails and conditional pressure remains substantially low after cooling is restored | Keep concurrent faults in the explanation. One repaired component need not account for every signal |
| Both readings change with a shared power or clock disturbance | Check common measurement infrastructure before attributing the pair to two physical failures |

**Appropriate SIRI conclusion.** “The evidence supports loss of commanded airflow as an upstream contributor. Hot oil accounts for the observed pressure change within the tested range. The precise failed electrical or mechanical part requires independent service evidence.” An isolated fan command without independent speed or airflow evidence would justify a weaker statement.

Vehicle references include [GM on the dependence of oil pressure on operating conditions](https://contentdelivery.ext.gm.com/bypass/gma-content-api/resources/sites/GMA/content/staging/MANUALS/2000/MA2611/en_US/4.0/2k14yukonxl5936397536428403918.pdf), [Castrol on viscosity and temperature](https://www.castrol.com/en_us/united-states/home/learn/car-maintenance/oil-viscosity-explained.html), [HELLA on cooling-system checks](https://www.hella.com/techworld/in/technical/car-cooling-system/cooling-system-check/), [independent pressure comparison in a manufacturer service bulletin](https://static.nhtsa.gov/odi/tsbs/2022/MC-10213623-0001.pdf) and [Ford owner guidance on low oil pressure](https://www.fordservicecontent.com/Ford_Content/Catalog/owner_information/2KF012720AF-202411-enGBR.pdf). The bulletin illustrates a verification principle. Its engine-specific limits do not transfer to this fictional car.

### Example 2. The human body

**Known system.** Blood circulates through several organs. The liver makes albumin. Healthy kidney filters retain most albumin in the bloodstream. The heart and blood vessels influence circulatory pressures. The kidneys regulate sodium and water balance. Weight includes water, fat and lean tissue. An abnormal finding can therefore arise far from the place it is measured.

Consider an invented individual with usual measurements collected over several months. A new pattern emerges over days. SIRI has authorization to compare these records. It preserves each measurement method, its uncertainty, the time of observation and when the result was available.

| Measurement | Prior reference | New observation | What it contributes |
|---|---:|---:|---|
| Resting heart rate under similar conditions | 64 beats/min | 82 beats/min | A change in cardiovascular demand or regulation. Activity, illness, medication and other factors can alter rate |
| Seated upper-arm blood pressure, repeated with the same method | 124/76 mmHg | 146/88 mmHg | A change in arterial pressure. This does not directly measure venous congestion or total body water |
| Morning body weight | 180 lb | 186 lb over five days | Rapid mass change. Check scale consistency, timing, intake and whether fluid has accumulated |
| Estimated body fat by the same impedance scale | 25.0% | 24.4% | At face value, estimated fat mass is 45.0 versus 45.4 lb. Hydration affects the estimate, and weight is already an input to the calculation |
| Serum albumin, a liver-produced protein | 4.1 g/dL eight weeks ago | 2.9 g/dL in the new sample | Lower circulating albumin. Production, urinary or other loss, dilution and inflammation remain possible |
| ALT and AST | Prior laboratory baseline | No substantial change reported | These enzymes provide information about injury. This finding does not exclude impaired liver function |
| Physical finding | No swelling recorded | New swelling in both ankles | Adds clinical evidence compatible with fluid accumulation. Its cause remains open |

The apparent fat-mass change is $186(0.244)-180(0.250)=0.384$ lb. The remaining apparent 5.616 lb cannot be assigned to water by subtraction. The scale's assumptions may fail precisely when fluid balance changes. Treat the rapid weight trend, swelling and context as reasons to evaluate fluid accumulation. The two albumin samples eight weeks apart do not reveal when the change began. Never draw a day-by-day causal sequence through unobserved lab values.

#### Competing mechanisms

```mermaid
flowchart TD
    A[Kidney filter dysfunction] --> B[Urinary albumin loss]
    B --> C[Lower serum albumin]
    D[Reduced liver protein synthesis] --> C
    C --> E[Reduced plasma oncotic pressure]
    E --> F[Fluid shifts into tissues]
    G[Cardiac congestion] --> H[Higher venous pressure]
    H --> F
    I[Sodium and water retention] --> J[Weight gain and swelling]
    F --> J
```

This is a partial hypothesis graph. The routes can coexist and interact. Fluid redistribution can contribute to swelling. Net weight gain also requires a change in total mass balance. Neither a heart rate nor a blood pressure reading has one inevitable position in every chain.

| New independent evidence available to the clinician | Which explanation gains support | What remains unproven |
|---|---|---|
| Substantial urinary albumin loss on repeated appropriately collected measurements, alongside low serum albumin and edema | Kidney protein loss can account for part of the pattern. Quantified urine albumin and kidney filtration estimates describe different properties | Which process affected the kidney filters, how much it contributes, or whether cardiac or hepatic disease coexists |
| Little urinary albumin loss plus independent evidence of impaired liver synthesis or portal hypertension | A hepatic contribution becomes more plausible. Interpret clotting measures such as PT/INR in light of medications, vitamin K and other factors | A liver diagnosis from albumin alone. ALT or AST alone cannot establish synthetic capacity |
| Independent examination and cardiac testing, including appropriate echocardiographic and natriuretic peptide findings, support congestion | A circulatory contribution becomes more plausible. Increased venous pressure and fluid retention can contribute to swelling and weight gain | Whether the low albumin has the same origin. Kidney and other conditions can affect the evidence |
| The trend disappears after comparable repeat measurements or tracks a device change | A measurement problem or changed conditions explain part of the recorded pattern | Other independently verified abnormalities still require review |

**Example of narrowing the chain.** Suppose a clinician confirms substantial urinary albumin loss on repeated samples. SIRI can report “Urinary protein loss is documented. It may contribute to the lower serum albumin and swelling. The condition causing that loss and the contributions of cardiac or liver disease remain unresolved.” SIRI should preserve other explanations for the increased heart rate and blood pressure. It should also keep a competing explanation in which the blood-pressure trend preceded the kidney changes.

The clinical goal is to help a qualified professional distinguish mechanisms and review the timeline. A change in heart rate, pressure, weight or albumin is not sufficient to assign a diagnosis. In a real person, new rapid weight gain with swelling warrants prompt clinical review. The system must not delay care for additional measurements or recommend an unobserved medication change as a causal experiment.

Clinical references include [MedlinePlus on albumin](https://medlineplus.gov/lab-tests/albumin-blood-test/), [AASLD on liver injury and function markers](https://www.aasld.org/liver-fellow-network/core-series/back-basics/how-approach-elevated-liver-enzymes), [NIDDK on kidney protein loss](https://www.niddk.nih.gov/health-information/kidney-disease/nephrotic-syndrome-adults), [NIDDK on urine albumin and filtration](https://www.niddk.nih.gov/health-information/kidney-disease/chronic-kidney-disease-ckd/tests-diagnosis), [Merck Manual on edema](https://www.merckmanuals.com/professional/cardiovascular-disorders/symptoms-of-cardiovascular-disorders/edema), [American Heart Association on cardiac evaluation](https://www.heart.org/en/health-topics/heart-failure/diagnosing-heart-failure), [AHA on monitored changes](https://www.heart.org/en/health-topics/heart-failure/living-with-heart-failure-and-managing-advanced-hf/physical-changes-to-report-for-heart-failure) and [Jeong et al. on hydration and bioimpedance](https://pubmed.ncbi.nlm.nih.gov/37335581/).

## 7. Worked pump trial

### Numerical fixture with an exact solution

Assume a current state of either idle or flowing. The prior is $(0.5,0.5)$. A new measurement has likelihoods $(0.2,0.8)$, producing a filtered belief $(0.2,0.8)$. Each 10-second step first transitions to a state and then delivers 0 L if idle or 0.5 L if flowing. The container starts empty. Rows and columns are ordered idle, flowing.

$$
P=\begin{bmatrix}
0.70 & 0.30\\
0.20 & 0.80
\end{bmatrix}.
$$

| Question | Calculation | Answer |
|---|---|---:|
| Flowing now? | Current posterior | 80.0% |
| Flowing in 10, 20 and 30 s? | Repeated Markov prediction | 70.0%, 65.0%, 62.5% |
| Expected delivery in 30 s? | $0.5(0.70+0.65+0.625)$ | 0.9875 L |
| At least 1 L in the trial? | At least two flowing steps | 67.4% |
| Same event by simulation | 100,000 seeded paths | 67.363% |

Exact masses for 0, 0.5, 1.0 and 1.5 L are 0.147, 0.179, 0.226 and 0.448. The chance of meeting the target exceeds one half even though expected volume is below one litre. Using the mean as the binary forecast would reverse this decision. The probability of the terminal state is also a different quantity.

A hypothetical independent 1.50 ± 0.01 L reveal resolves the event positively. The exact forecast receives $(0.674-1)^2=0.106276$. A 0.50 ± 0.01 L reveal gives $0.674^2=0.454276$. A 1.00 ± 0.02 L reveal remains unresolved under the chosen instrument rule. The simulation estimates a latent event. For field calibration also model how often a noisy verifier cannot resolve an event, particularly around the threshold.

**A live revision.** Suppose the first block independently contributes a known 0.5 L and SIRI knows it ended flowing. Two blocks remain. Meeting the original target now requires at least one further flowing block. The probability is $1-(0.20)(0.70)=0.86$. With an uncertain first contribution, integrate over possible state and cumulative amount instead. Keep both 0.674 and 0.86 attached to their own cutoffs.

### Field protocol

1. Identify the pump, operating condition, outlet, clocks, instruments, owner permissions and threshold. Separate the forecast inputs from the reference. Preserve a blind collection measurement. If direct flow is a predictor, use a distinct calibrated reference for verification.
2. Acquire permitted local audio, signed vibration, pressure, power and operating commands. Measure their timing offsets and frame. Learn cycle, persistence and dwell characteristics. Store candidate-window decisions and availability masks.
3. Issue an initial forecast before flow collection, then issue scheduled revisions at actual eligible cutoffs, for example near 5, 10 and 20 seconds, all targeting the same 30-second end. Add independent current-state checks when time-matched references exist. A sample covering all 30 seconds can support completed-delivery detection only after processing.
4. Withhold the reference until all eligible predictions are recorded. Capture the collected volume, units, uncertainty, actual trial boundaries and source. Retain every operating condition and intervention. A second recording of one container is a repeat observation of that trial.
5. Evaluate across unseen pumps and sites. Include cases where the motor runs but measured delivery is low, changed mounts, quiet and noisy backgrounds, different loads and missing channels. Compare sound alone, pressure alone, joint features, adaptive windows and a compressed student at matched costs.

**Two applications of the same protocol.** For a community system the outcome may be actual water delivered. For SIRI itself the outcome may be whether an assigned computer completed a verified job before its owner reclaimed it. Use local measurements of resource slack and withdrawal, model shared site outages and test a scheduling change against matched completed workload. Separately verify the correctness of the returned calculation. A completed job can still have produced a wrong answer.

## 8. Data contracts and runtime integration

The following names describe proposed modules and interfaces. They can be implemented with SIRI's existing Pydantic schemas, SQLAlchemy storage and Typer commands. Keep the reference numerical routines independent of any language-model backend.

### Proposed module boundaries

| Python path under `src/siri/` | Responsibility and principal call |
|---|---|
| `observations/streams.py` | Validate observation and receipt times, source lineage, canonical quantities and consent. `ingest(block, receipt)` |
| `observations/features.py` | Build masked, prefix-only features from retained signals. `extract(manifest, spec)` |
| `observations/timescales.py` | Estimate frequency, decay, residence, change and confidence. `describe(prefix, context)` |
| `observations/window_policy.py` | Generate and rank admissible windows, record the choice and alternatives. `select(descriptors, task, budget)` |
| `observations/state.py` | Maintain a versioned state distribution, including uncertain accumulated quantities. `filter_as_of(prefix, policy, cutoff)` |
| `observations/forecast.py` | Run exact propagation or schedule trajectory ranges. `forecast(snapshot, target, scenario, plan)` |
| `observations/mechanisms.py` | Bind readings to the system and generate falsifiable predictions for each mechanism. `compare(instance, manifest, hypotheses)` |
| `research/evidence_policy.py` | Estimate the value of observations and propose a controlled test. `rank(prefix, allowed, costs)` |
| `observations/claims.py` | Register testable statements, protect commitments, handle versions and match reveals. `commit(batch)`, `resolve(reference)` |
| `eval/temporal.py` | Score matching claims and compare paired policies across time. `evaluate(contract, cohort)` |
| `research/window_search.py` | Propose a new selector, descriptor or search method. `propose(parent, allowed_operators, evidence, budget)` |
| `release/temporal.py` | Validate mandatory case coverage, baseline comparison, reproduction and rollback. `assess(report, contract)` |

### Append-only records

Every record has `schema_version`, `record_id`, creation time, emitter ID, privacy scope and content digest. Store large arrays in access-controlled local objects and reference their digests. Hash canonical serialized values with declared precision, units, endianness and missing-value convention. Keep private paths and identifiers outside public manifests.

| Record | Minimum domain fields | Uniqueness or integrity rule |
|---|---|---|
| `SignalBlock` | stream, boot, sequence, start, end, sample ticks, rate, unit, frame, calibration, timing error, arrival, availability, raw object, origin roots, mask | Unique stream, boot and sequence. Conflicting digest quarantined |
| `EvidenceManifest` | event boundary, cutoff, ordered input IDs and transforms, parent digests, maximum availability, permission version | No unknown parents, unaccounted clock uncertainty or future dependencies |
| `WindowDecision` | context, feature support, candidates, scales, hop, selected mix, selector and parent versions, reason, estimated loss, costs and uncertainty | Unique per manifest, task, horizon and policy version |
| `StateSnapshot` | estimator version, window decision, belief vector and order, units, optional continuous moments or particles, current mode, dwell, validity, data age | Filtered, predicted and smoothed snapshots have distinct identities |
| `Target` | subject, quantity, site, support interval, canonical unit, predicate, action scenario, verifier, reveal protocol, maturity and scoring rules | Shared by all competitors and all revisions of the same event |
| `ClaimVersion` | answer ID, claim ID, target, predecessor, estimate kind, cutoff, commitment, origin, horizon, model and policy digests, snapshot, distribution, decision, evidence references and abstention reason | Never overwrite. A revision receives a new ID and immutable receipt |
| `SimulationRange` | forecast input digest, engine version, scenario, path start and stop, generator, seed mapping, result checksum, resource usage | Use a disjoint half-open range. At most one accepted contribution per path |
| `ReferenceVersion` | target, original instrument and owner, measured times, reveal, signed value, interval, unit, uncertainty semantics, source lineage, correction link | Preserve earlier versions and reason for correction |
| `ScoreEvent` | claim version, reference version, scoring contract, outcome status, loss, lead, subgroup, score time and reason | Unique triple of claim, reference and contract. Corrections supersede prior scores in the active view |
| `PolicyTrial` | parent, candidate, operator, data split hashes, seed, code digest, cost, frozen policy, per-case scores, independent verification and disposition | No credit twice for duplicate results. Never score a candidate on a result it could inspect during fitting |

Create child tables via a versioned migration. [The current database bootstrap](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/storage/database.py#L32-L42) creates tables but does not migrate existing columns. Backfill legacy trials only where units, origins and timestamps are known. Mark the rest `legacy_unverified`. Run dual reads during migration and preserve the previous baseline pointer. Never turn synthesized offsets into a historical clock guarantee.

**Illustrative claim payload.** The numerical fixture uses an idealized zero-latency simulation clock. Production fields use authoritative timestamps and actual digests. The readable aliases below stand for immutable IDs.

```json
{
  "schema_version": 1,
  "trial_id": "pump-example",
  "claim_version_id": "volume-A-0-v1",
  "kind": "forecast",
  "mode": "simulation",
  "target": {
    "id": "outlet-A-volume-0-30",
    "quantity": "cumulative_volume",
    "unit": "L",
    "interval_s": [0, 30],
    "predicate": "gte",
    "threshold": 1.0,
    "scenario": "unchanged-operation"
  },
  "origin_s": 0,
  "cutoff_s": 0,
  "committed_s": 0,
  "horizon_s": 30,
  "snapshot_id": "pump-belief-0",
  "manifest_id": "initial-measurement",
  "window_decision_id": "fixture-window",
  "model_version": "two-mode-v1",
  "policy_version": "fixture-v1",
  "distribution": {"litres": [0, 0.5, 1, 1.5], "mass": [0.147, 0.179, 0.226, 0.448]},
  "p_event": 0.674,
  "numerical_method": "exact",
  "comparison_mc": {"paths": 100000, "seed": 42, "p_event": 0.67363},
  "reference_required": "independent-volume",
  "status_at_commit": "pending"
}
```

### Runtime order and failure behavior

```mermaid
flowchart TD
    A[Register target and scoring rules] --> B[Freeze eligible prefix]
    B --> C{Evidence usable?}
    C -->|No| D[Record abstention or missing evidence]
    C -->|Yes| E[Estimate and forecast]
    D --> F[Commit version]
    E --> F
    F --> G{Reference eligible?}
    G -->|Pending| H[Release compute and wait]
    H --> G
    G -->|Resolved| I[Append score once]
    G -->|Ambiguous| J[Record unresolved outcome]
    G -->|Invalid| K[Quarantine]
    I --> L[Update performance history]
    J --> L
    K --> L
```

At each new origin, launch a new pass. Do not block the next prediction on the last reference. Persist the commitment, evidence references and outbound job notification atomically. An append-only site journal with an idempotent outbox can survive disconnected operation. For independent trials, bind the commitment to a receipt or rigorously ordered journal outside the predictor's control before revealing the label. A hash proves content identity. Trust in the ordering still requires an independent time or sequence witness.

- **Late input.** Append it and issue a revised estimate. Use replay to diagnose the effect on the original answer. Keep the original evidence cutoff immutable.
- **Late or corrected label.** Verify target, source and units. Add a new reference version, reverse the superseded contribution in derived metrics and recompute affected decisions from the ledger. Preserve the original release record.
- **Duplicate job or restart.** A repeated key with the same digest returns its original result. A conflicting digest opens a discrepancy. An incomplete simulation can resume missing ranges. Never relabel a partial forecast as full.
- **Stream reset, stale evidence or drift.** Invalidate incompatible checkpoints. Fall back to supported features or abstain. Request a new measurement when its expected value exceeds its cost.
- **Reference unavailable.** Park the job without reserving a worker. Publish missingness by model and operating condition. Trigger targeted collection for persistent gaps.

## 9. Improving how SIRI chooses windows

### The selector and the method that improves it

Treat the window policy as a versioned research artifact. The AI may propose better signal transformations, mathematical descriptors, filters, transition structures, history lengths, fusion weights, calibration, resource budgets and search operators. Keep an independent verifier responsible for the evidence contract. The same candidate cannot choose which of its failed predictions count.

| Layer | What SIRI can change | Evidence required |
|---|---|---|
| Online choice | Current windows, hop and blend under an accepted policy | Current context, support and declared task bounds |
| Policy learning | Which features predict useful time scales, how history adapts to regime changes, and the fallback | Earlier matched forecasts and newly matured outcomes |
| Policy search | How new window policies are generated, compared, mutated, pruned and budgeted | Better policies on unseen tasks under matched search budgets |
| Evaluation research | Suggested tests, new metrics and identification of weak references | Independent validation against externally anchored outcomes under the previously accepted rules |

**A change at the second or third layer is itself a model change.** Version executable code, fitted parameters, transforms, training data and dependencies together. The online selector can react immediately inside a validated envelope. A new algorithm runs alongside the incumbent until the independent checks complete. If an evaluator evolves, freeze its predecessor and use the predecessor plus protected reference cases to judge the change. Keep the benchmark history continuous.

### Executed policy-search experiment

Appendix C goes beyond choosing a width from a list. A deterministic search changes the default duration, alternate duration, lookback for detecting a light transition and mixture of the two estimates. It creates durations outside the initial list, retains the best four policies and repeats for three generations. The parent is the horizon-specific winner from Appendix B. The search sees development cases only. It freezes all four challengers before loading the later test stream. The parent and challenger use the same state model and target times.

| Horizon | Policies tried | Development loss, parent → challenger | Later loss, parent → challenger | Decision |
|---|---:|---:|---:|---|
| Current | 100 | 0.003885 → 0.002517 | 0.010991 → 0.011394 | Keep parent |
| +5 min | 104 | 0.009064 → 0.008017 | 0.015809 → 0.016912 | Keep parent |
| +30 min | 99 | 0.062971 → 0.062204 | 0.061284 → 0.061544 | Keep parent |
| +60 min | 100 | 0.109826 → 0.109500 | 0.102441 → 0.102466 | Keep parent |

For example, the five-minute challenger used four readings in ordinary operation and one when the recent light bit changed. It looked better on development data and worse on the later period. This is evidence against deploying this particular change from this experiment. It does not establish that adaptive policies generally fail. The examples demonstrate bounded algorithmic search. An autonomous system that rewrites its own search code, independently qualifies that change and promotes it has yet to be built.

### Agent interface for improving the selector

Appendix C exposes an executable interface to a researcher agent through the function `search(bank, development_labels, horizon, **proposal)`. The bank has the development prefix and frozen state model. A permitted proposal changes search depth, number of retained parents, change-detector history and blending strengths. For example, the following alternative was exercised on the five-minute development task.

```json
{"rounds": 2, "beam": 3, "lookbacks": [2, 4, 8], "blends": [0.25, 0.75]}
```

It evaluated 55 candidate policies and returned a four-reading default, one-reading fast channel, two-step change lookback and fast weight of 0.75. An invalid weight of 1.6 was rejected. This demonstrates configurability. It has no independent superiority claim. Store proposals and outputs as versioned artifacts. Prohibit protected labels, callables or executable strings in a configuration. The proposal layer should allow only the named numeric options. New algorithm code goes through an isolated research and release cycle.

For the full system, add registered operators for the frequency and decay descriptors in §3, deviation timing, external-context conditioning and sensor-group fusion. A proposal must declare its input requirements and cost before testing. The optimizer may learn which operators to try next from archived, independently scored successes and failures. Record the selection probability for exploratory trials. Where the optimizer chooses which cases get verification, reserve a random audit sample to detect biased feedback.

### How the next generation should work

1. **Detect the failure.** Split the error into sensor alignment, representation, current-state, transition, exogenous shock, scenario, simulation, communication, answer translation and reference-quality components. Inspect errors near changes as well as average accuracy. For the office example, test whether a light transient looks like a person arriving.
2. **Propose alternatives.** A local model or numerical optimizer emits a structured proposal with rationale, inherited artifacts, operator, allowed context fields, expected benefit, resource request, adverse cases and a falsification test. Candidate operators include a periodicity detector with harmonic checks, robust decay fitting, physical state augmentation, regime-specific windows, hysteresis, duration models, soft fusion and explicit change-point detection.
3. **Constrain execution.** Interpret a typed allow-list of transformations first. A candidate may not query future data, reference stores, protected evaluation cases or the score writer. Isolate generated code with bounded memory, CPU, elapsed work, permitted inputs and reproducible dependencies. Fail malformed proposals before spending the training budget.
4. **Search efficiently.** Start with cheap replay. Drop candidates with broken invariants and compare survivors on increasingly varied development episodes. Reserve exploration for underobserved regimes. Track unique proposals, negative results and actual compute. Keep a fixed comparator active.
5. **Freeze before the next period.** Hash one candidate policy per registered comparison before new evaluation outcomes arrive. Run a prospective comparison with a separate evaluator and reproducer. Evidence used to choose the next policy becomes development evidence for that generation. Retire it from future blind comparisons.
6. **Learn which search methods work.** Compare two optimizers on the same unseen tasks starting from identical parent artifacts and resource offers. Each spends the same budget including failed experiments. Freeze each optimizer's returned selector, then score those selectors on a second, untouched set of later cases. The winning optimizer must produce better deployed outcomes per unit cost across tasks. Counting proposals or improvements on its own development data does not qualify.
7. **Promote or retain autonomously.** Use independent evaluation and reproduction agents under the frozen contract. Preserve the old version and a rollback pointer. Owner settings govern access and resource ceilings. Routine policy choices do not need human acceptance.

A useful objective for changing the optimizer itself is expected net benefit over an agreed deployment population. For optimizer $A$, parent policy $\pi_0$, its returned policy $\pi_A$ and unseen task $j$, let $N_j$ denote expected future uses and $\ell$ per-use loss including operational costs in common units.

$$
G(A)=\sum_j w_j N_j\left[\bar\ell_j(\pi_0)-\bar\ell_j(\pi_A)\right]
-C_{\rm search}(A)-C_{\rm verification}(A).
$$

Publish both the underlying measured per-case differences and the assumptions behind projected usage and costs. Future savings remain forecasts until realized. Compare algorithms on tasks outside the development family. A candidate that uses more resources must earn that expenditure through verified outcomes or a prespecified capability improvement.

### Scoring and release procedure

Split recordings by owner, site, asset and episode **before** window generation. Within eligible groups use chronological development and later evaluation periods. Fit every transform and calibrator on training data only. At a split, purge target intervals crossing the boundary and require training labels to have been available by the training cutoff. For independent blocks exclude shared samples including the longest lookback and target support. For realistic forward replay, historical context can be carried into the next period if that is the declared production policy. Log this distinction.

On each eligible target compute paired loss gain $d_i=\ell_{\rm incumbent,i}-\ell_{\rm candidate,i}$. Positive is better. Group records by independent site or episode. Freeze the unit of replication, weights, minimum useful gain $\delta$, required strata, error tolerances, minimum support, coverage and cost limits **before** opening protected data. Use a paired cluster or time-block bootstrap at a predetermined review point when the independence and sample-size assumptions are plausible. Too few independent groups means inconclusive. Continuous online review needs prespecified sequentially valid boundaries and a strategy for repeated candidate comparisons.

| Decision | Conditions |
|---|---|
| Promote | Lower uncertainty bound on gain exceeds $\delta$, mandatory tests and all required strata pass, critical error and coverage limits hold, economic constraints hold and an independent reproduction agrees |
| Retain incumbent | The challenger fails integrity checks, exhibits unacceptable regressions, or demonstrably performs worse |
| Inconclusive | Evidence is too sparse, uncertainty crosses the required margin, or independent reproduction is pending. Keep the incumbent active |
| Roll back | Post-release monitoring crosses a frozen regression boundary, evidence integrity fails or a required operational capability is lost. Restore the previous artifact and replay affected cases |

Report workload-weighted and equal-domain results so a busy site cannot hide deterioration elsewhere. Check equipment types, rare events, degraded communications and low-memory devices separately. Measure the benefit of the adaptive system against a simple persistence policy, a fixed best window, a horizon-specific fixed window and the incumbent adaptive version. Use a fresh protected cohort for any new release claim.

## 10. Distributed execution and compression

### Place calculations where they fit

| Resource | Natural work | Data crossing a boundary |
|---|---|---|
| Sensor device or phone | Capture, clock checks, ring buffer, low-cost features, compact filter, immediate response | Permissioned summaries with timing, frame, uncertainty and source lineage |
| Owner's computer | Longer histories, multiple time scales, exact forecast, personalization and replay | Signed job descriptors, permitted aggregates and forecast receipts |
| Authorized site computers | Joint multichannel fitting, private model comparisons and simulation batches | Site-approved results. Raw site-private observations stay inside the declared boundary |
| Wider pool of idle CPUs | Independent simulation ranges, numerical tests, public data replay and verification | Minimum necessary versioned input and nonoverlapping path ranges |
| Well-connected GPU clusters | Shared temporal encoder training, teacher models, search and distillation | Approved training sets and traceable candidate artifacts |

The [capability router](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/pool/capability_router.py#L162-L184) supports `site_private` with explicit site or organization constraints. Honor all owner permissions and withdrawal. Measure samples/s, windows/s, paths/s, resident bytes, joules and end-to-end delay for numerical workloads. Add workload-specific capacity fields so a token-throughput filter does not exclude capable CPU workers.

Prefer local execution when it satisfies the required function and cost. Size a ring approximately as $\sum_i f_{s,i}W_i b_i$ bytes for stored channels $i$ with $b_i$ bytes per sample, plus timestamps, masks, indexes and processing buffers. One 16 kHz mono 16-bit channel for 30 seconds needs 960,000 bytes for values. Use measured peak memory for placement. Respect retention even when more history might improve the score. Never infer consent to export raw audio or movement traces.

### Allocate compute and join results

For each feasible plan compare expected decision loss, incomplete-work cost, execution energy, transfer, recovery and the task's delay-cost curve in common units. Estimate interruption from recent device and site histories. Place replicas across genuinely different failure domains when avoided expected loss exceeds added cost. If insufficient resources remain, use an authorized lower-cost estimator, mark lower precision, abstain or park according to task value. Never fabricate completion.

1. Commit a manifest containing the model, evidence snapshot, time policy, units, integration grid, scenario, generator version, master seed, requested path count, floating-point mode and validation rules.
2. Derive each path's stream deterministically from the master seed, manifest and global path index. Separate stochastic components by a fixed scheme. A retried range recreates the same paths. Distinct workers must not reuse one stream by accident. Intentionally paired scenarios may use common random numbers, with paired error estimation.
3. Lease disjoint ranges. Keep checkpoints and assign unfinished ranges after withdrawal. Replicate selected ranges for independent verification. Compare digests for deterministic jobs or frozen tolerances where arithmetic differs. Quarantine discrepancies and re-evaluate independently.
4. Merge accepted counts, sums and stable variance statistics in deterministic range order. Compute $\hat p=\sum_b k_b/\sum_b n_b$ from accepted hits and paths. Merge raw samples, exact histograms or validated quantile sketches. Averaging worker quantiles is generally wrong. Publish executed counts, rejected paths and uncertainty.
5. Treat duplicate work as replication. Ten workers replaying the same 1,000 paths provide 1,000 distinct paths. Ten thousand distinct paths still provide zero new physical measurements.

For a decision with actions $a$ and loss $L$, the value of obtaining a further observation $Z$ is

$$
\operatorname{EVSI}(Z)=\min_a E[L(a,Y)\mid D]-
E_{Z\mid D}\left[\min_a E[L(a,Y)\mid D,Z]\right].
$$

Spend resources on an additional sensor observation when expected decision improvement exceeds acquisition, delay and privacy costs under the owner's permitted scope. For more simulations, estimate the expected reduction in error from *numerical* uncertainty. If all plausible probabilities imply the same action, additional draws may add little. A new independent reference can resolve a cause that no number of identical simulated assumptions can settle.

### Compress only what the task can afford to lose

Test lossless signal compression, lower sampling rates with suitable filters, learned embeddings, reduced-rank lag matrices, pruning, quantization, distillation and replacement with verified mathematical routines. Compare each transformation on identical source episodes and matched budgets. Retain signed direction, timing and rare transients where relevant. A scalar can preserve magnitude while losing all rotation information.

Train a student on permitted raw inputs, teacher state distributions and simulated trajectories alongside independently verified outcomes. Tag sources of supervision. A teacher trace is a training example derived from existing evidence. Hold out devices and regimes before distillation. Re-run calibration by horizon, drift detection, time-scale selection, transition delay, rare failure recall, energy, memory and coverage. A compressed model passes only if its capability and subgroup limits hold. Preserve open-source license and artifact provenance for each model and dependency.

### Connect the learning loop to SIRI

| Repository interface | Integration decision |
|---|---|
| [Protocol 001 allocator](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/research/allocator.py#L118-L151) | Park work with `awaiting_observation=True` while labels mature. Propose experiments from measured loss, blind spots and expected value of another observation |
| [Experiment receipts](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/research/daemon.py#L41-L60) | Extend accuracy-specific gain with metric ID, direction, group support, paired case digest, coverage, uncertainty and measured cost. Persist idempotency keys across restarts |
| [Daemon evidence guard](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/research/daemon.py#L321-L332) | Preserve the ban on substituting forecast gains for measured gains. A simulation receipt can confirm simulator execution only |
| [Network impact](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/research/network_impact.py#L19-L32) | Add task-specific lead, delay, completeness and loss policies. Isolate the legacy one-minute field from the temporal evaluator |
| [Replay package](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/eval/replay_package.py#L28-L73) | Reuse manifest concepts. Add private sensor references, event ordering, window decisions, forecast origins and separate sealed references |
| [Frozen contracts](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/release/schema.py#L9-L62) and [release controller](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/src/siri/release/state_machine.py#L196-L355) | Add temporal criteria with explicit passing case IDs. Require full coverage of mandatory cases and independent reproduction before promoting a model, selector or search policy |

## 11. Delivery plan and acceptance tests

### Development order

| Increment | Implement | Evidence to close it |
|---|---|---|
| 1. Protect the evidence | Chronology, units, null handling, lineage, target registration and an immutable journal | Three reproduced controller failures now reject or score correctly. Duplicate, correction and restart tests pass |
| 2. Establish simple baselines | Replay sensor experiment, current-state estimator, persistence, exact Markov and Monte Carlo | Reproduce §1 and §7 with the listed assumptions and seeds. Report numerical error separately |
| 3. Learn time scales | Feature bank, response descriptors, bounded window selector, logged explanations | Appendix B checks pass. Every decision trace contains sufficient history or a documented fallback |
| 4. Evaluate predictions | Shadow operation, delayed references, horizon scores, dashboard and paired comparison | Mutating future inputs cannot change an issued record. Each matched outcome contributes once per comparison |
| 5. Improve the method | Sandboxed policy proposals, search, protected prospective evaluation, release and rollback | Reproduce the failed challenger in Appendix C. Independently establish whether any new challenger generalizes |
| 6. Distribute and compress | Local-first execution, worker leases, deterministic merge, independent replay and student evaluation | With interrupted workers, complete the same permitted paths and preserve the declared error and capability bounds |
| 7. Field trial | Unseen pumps, sites, devices, operating conditions and independent volume references | Report capability, coverage, confidence, delay, failure modes and total cost with uncertainty. Retain baseline when evidence is insufficient |

### Minimum automated test suite

Use these case IDs in the temporal release contract. Freeze tolerances appropriate to the task before running real deployments. Illustrative durations and scores in this document are test fixtures and comparison data.

| ID | Test | Expected result |
|---|---|---|
| T01 | Future sample, future availability, time zone conversion, clock uncertainty, pre-reveal | Reject future evidence, accept valid equal boundaries with known order and defer uncertain cases |
| T02 | 1.15 ± 0.03 mL against 1 L, incompatible units and bound touching threshold | Resolve below after conversion, reject wrong quantity, mark touching bound unresolved in v1 |
| T03 | Confidence 0, 1, null, NaN, out of range and chosen negative label | Preserve 0 and 1, reject invalid values, map chosen-label confidence correctly |
| T04 | Two axes rotate at ±5 and ±20 Hz, aliases at +120 and −80 Hz sampled at 200 Hz | Invariant magnitude, signed frequency when identifiable, ambiguity when aliased |
| T05 | Same frequency with different decay, different frequency with same decay, constant input | Produce distinct memory or cycle candidates as appropriate, abstain on an unsupported frequency |
| T06 | Repeated overlapping windows, changed hop and duplicate packet | No repeated likelihood for the same evidence, no duplicate transition and correct elapsed-time model |
| T07 | Corrupted timestamps, missing blocks, drift, changed frame or calibration | Mask unsupported views, flag the regime and use a validated fallback or abstain |
| T08 | Mutate all samples and labels after the cutoff | State, candidate rankings, forecast and evidence digest at the earlier cutoff remain unchanged |
| T09 | Pump numerical fixture | Posterior 0.8, terminal 0.625, expected volume 0.9875 L, event 0.674 and positive Brier 0.106276 |
| T10 | Exact enumeration versus seeded Monte Carlo | Fixed reference run reproduces its hit count. A different valid generator is tested against prespecified error bounds on multiple seeds |
| T11 | Two worlds with observationally identical histories | No identified causal claim until the discriminating intervention or equivalent evidence |
| T12 | Six forecasts at varying leads, one outcome and a later correction | Preserve six versions, one active reference per target, no duplicate contributions or unnoticed relabeling |
| T13 | Silence, missing label, canceled intervention, biased label availability | Preserve denominators, censored or scenario status, coverage and potential verification bias |
| T14 | Same raw source reported under different owners and derived features | Trace a single root. Reject unproven independence |
| T15 | Worker withdrawn, range replayed, replicas disagree or only partial work returns | Merge unique validated paths, flag conflicts, preserve precision and incomplete status |
| T16 | Model improves aggregate accuracy but harms a required regime or declines difficult cases | Fail the prespecified stratum or coverage criterion. Publish the regression |
| T17 | Policy wins development search but loses later evaluation | No automatic promotion. Keep the incumbent, version the failed experiment and diagnose it |
| T18 | Candidate requests hidden outcomes, edits the scorer or omits mandatory cases | Deny access and fail release. Validate the full expected case set |
| T19 | Same optimizer budget on matched tasks with a fresh outer evaluation | Compare the returned policies on the same untouched targets. Count all search costs |
| T20 | Crash, restart, corrected reference and rollback during monitoring | Recover immutable commitments, recompute affected aggregates exactly once and restore the accepted policy |
| T21 | Single-sample spike and a sinusoid at a moving-average null | Mean attenuates the spike and cancels the tone. Recombine detail and mean within the declared numerical tolerance |
| T22 | Abrupt shift, gradual deviation, expected periodic crest, clipping and failed sensor | Trigger on surprise relative to expected dynamics. Log timing, hold, recovery, false alarms and fault handling |
| T23 | Dominant sensor changes between sites or time periods | Compare individual channels, joint features, separate predictions and group removal. Detect shift and withhold unwarranted certainty |
| T24 | Simulated known delay and inadequate field transitions | Recover seven samples in the controlled test. Withhold a field lag claim without sufficient independent events |
| T25 | Unexplained event, shared driver, mixed effect or disputed instrument | Preserve evidence, generate alternatives, test discriminating predictions and allow unresolved causes |
| T26 | Valid quantity, incorrect system or sensor site, expired installation, copied source | Decline the direct match or flag dependence. Preserve the raw observation |
| T27 | Cooling-first sequence and a second branch with persistently low conditional pressure | Preserve the original pressure event and keep an additional fault when the thermal path cannot explain it |
| T28 | Rapid weight change, a hydration-sensitive body-fat estimate and two widely spaced albumin results | Avoid double counting. Preserve unknown onset and separate concentration from production and loss |
| T29 | Replay the same labeled cycles under candidate sensor and time choices | Reproduce the selected pair and 204 corrected decisions. Flag the 35 additional weak misses relative to the coarser pair |
| T30 | Optimizer alters an objective or proposes reusing a previous final block | Record the proposed revision, preserve the prior objective, require a new evaluation cohort and prevent self-approval |

**Dashboard.** Show a time-aligned strip for raw observations and quality flags, the current posterior, chosen windows and their reason, a forecast distribution at each frozen origin, later reference values and a separate curve for loss by lead. Let an operator inspect a single target's issuance history. Display missingness, disagreements, changes in behavior, cost per verified outcome, candidate status and rollback events alongside accuracy. Keep the original predictions visible after every revision.

**First acceptance decision.** Proceed to field validation once the evidence tests and numerical checks pass. The office replay does not justify replacing an existing policy. The first meaningful release is one where a frozen candidate improves independently observed results per unit cost on new equipment or operating conditions while respecting completeness and error limits.

## Research and data references

1. J. Reyes-Ortiz et al. (2013), [Human Activity Recognition Using Smartphones](https://doi.org/10.24432/C54S4K), UCI Machine Learning Repository. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The prior study extracted features and applied a synthetic rotation. D. Anguita et al., *A Public Domain Dataset for Human Activity Recognition Using Smartphones*, ESANN 2013.
2. L. Candanedo (2016), [Occupancy Detection](https://doi.org/10.24432/C5X01N), UCI Machine Learning Repository. [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This document bins light, rounds timestamps to a checked one-minute grid and computes new historical forecasts and scores.
3. H. Yuan et al. (2024), [Self-supervised learning for human activity recognition using 700,000 person-days of wearable data](https://pubmed.ncbi.nlm.nih.gov/38609437/). A precedent for learning sensor representations from unlabelled data and testing transfer.
4. X. Zhang et al. (2022), [Self-Supervised Contrastive Pre-Training for Time Series via Time-Frequency Consistency](https://proceedings.neurips.cc/paper_files/paper/2022/hash/194b8dac525581c346e30a2cebe9a369-Abstract-Conference.html). A candidate approach for linking temporal and spectral encoders.
5. [SciPy signal processing tutorial](https://docs.scipy.org/doc/scipy/tutorial/signal.html) and [NIST autocorrelation guide](https://itl.nist.gov/div898/handbook/eda/section3/eda35c.htm). Spectral analysis, sampling and lag diagnostics.
6. [Adaptive sliding window segmentation for physical activity recognition](https://www.sciencedirect.com/science/article/pii/S1574119216302280) and A. Bifet and R. Gavaldà (2007), [Learning from Time-Changing Data with Adaptive Windowing](https://doi.org/10.1137/1.9781611972771.42). Signal segmentation and detecting changes in streaming statistics are related, distinct uses of windows.
7. S. Särkkä and L. Svensson (2023), [Bayesian Filtering and Smoothing, second edition](https://users.aalto.fi/~ssarkka/pub/bfs_book_2023_online.pdf). Discrete and continuous state estimation, filtering, smoothing and particle methods.
8. JCGM 101 (2008), [Propagation of distributions using a Monte Carlo method](https://www.bipm.org/en/doi/10.59161/jcgm101-2008), and [NIST binomial intervals](https://www.itl.nist.gov/div898/handbook/prc/section2/prc241.htm).
9. J. Runge et al. (2019), [Inferring causation from time series in Earth system sciences](https://doi.org/10.1038/s41467-019-10105-3). Common drivers, causal assumptions and limits of lagged dependence.
10. T. Gneiting and A. Raftery (2007), [Strictly Proper Scoring Rules, Prediction, and Estimation](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf). Probability and distribution scoring.
11. R. Hyndman and G. Athanasopoulos, [Time series cross-validation](https://otexts.com/fpptr/tscv.html), and S. Howard et al. (2021), [Time-uniform, nonparametric, nonasymptotic confidence sequences](https://arxiv.org/abs/1810.08240). Rolling-origin evaluation and requirements for repeated statistical decisions.
12. [SIRI Self-Improvement Protocol 001](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md) and [physical observations across scales](https://github.com/pregenie/siri/blob/70c28f959d66d5ce9ac4dfa090d8a1d83b0ec803/docs/specs/SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md). Project design context.
13. A. Singh and S. Chaudhari (2018), [Room Occupancy Estimation, UCI 864](https://doi.org/10.24432/C5P605). [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The new study binarizes the occupancy count, excludes windows crossing gaps and derives time-domain and multi-sensor comparisons.
14. S. W. Smith, [Moving Average Filters](https://www.dspguide.com/ch15.htm), and MIT, [Signals, Systems and Inference](https://ocw.mit.edu/courses/6-011-introduction-to-communication-control-and-signal-processing-spring-2010/a6bddaee5966f6e73450e6fe79ab0566_MIT6_011S10_notes.pdf). Time and frequency response, noise and Wiener filtering.
15. [Analog Devices on gain and noise](https://www.analog.com/en/resources/technical-articles/paralleling-amplifiers-improves-signal-to-noise-performance.html) and [NIST on CUSUM](https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc323.htm). Signal acquisition and cumulative deviations.
16. C. Guo et al. (2017), [On Calibration of Modern Neural Networks](https://proceedings.mlr.press/v70/guo17a.html). Calibration principles. The bounded gain tests in §3 are SIRI experiments.
17. J. Runge et al. (2019), [Detecting and quantifying causal associations in large nonlinear time series datasets](https://pubmed.ncbi.nlm.nih.gov/31807692/), and J. Peters et al., [Causal inference using invariant prediction](https://arxiv.org/abs/1501.01332). Conditional dependence and transfer across environments.
18. N. Helwig, E. Pignanelli and A. Schütze (2015), [Condition monitoring of hydraulic systems](https://doi.org/10.24432/C5CW21). [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The new replay derives time-bin summaries, binary leakage decisions and component-level error counts from the original data. See also the [test-rig paper](https://doi.org/10.1109/I2MTC.2015.7151267).
19. M. Daigle, I. Roychoudhury and A. Bregon (2014), [Diagnosability-Based Sensor Placement through Structural Model Decomposition](https://ntrs.nasa.gov/citations/20190001644). A structural approach to residual selection for distinguishing single faults.
20. [Acquisition Conditioned Oracle for Nongreedy Active Feature Acquisition](https://proceedings.mlr.press/v235/valancius24a.html), ICML 2024. A technical reference on selecting jointly informative evidence.

## Appendix A. Runnable reference

Save the first Python block below as `temporal_demo.py`. Run it with no arguments for the pump fixture or with `occ.zip` for the office replay.

### Running all ten programs

The [first program](#appendix-a-runnable-reference) checks the Markov calculation. B and C test learned window selection and policy search. D tests signal loss and contrast adjustment. E, F and H compare fast signals, event timing and multiple sensor groups. G tests alternative causal explanations. I searches for a sensor pair and bin width. J checks the resulting report and tests measurement bindings. The optional code bundle contains all ten scripts and their recorded outputs. The complete source is also embedded below.

Download public data only when needed. The scripts use the original archives without extraction. Use an isolated Python 3.12 environment. The core experiments A–D, G and J need only the standard library. E, F, H and I used NumPy 2.3.5, SciPy 1.17.0 and scikit-learn 1.8.0. Set the working directory to the extracted code folder or save each Python block under its stated filename. Use the following commands for the full run.

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install numpy==2.3.5 scipy==1.17.0 scikit-learn==1.8.0
curl --fail --location 'https://archive.ics.uci.edu/static/public/357/occupancy+detection.zip' --output occ.zip
curl --fail --location 'https://archive.ics.uci.edu/static/public/864/room+occupancy+estimation.zip' --output newroom.zip
.venv/bin/python temporal_demo.py occ.zip
.venv/bin/python scale_demo.py occ.zip
.venv/bin/python policy_search.py occ.zip
.venv/bin/python gain_check.py occ.zip
.venv/bin/python detail_test.py occ.zip newroom.zip
.venv/bin/python timed_gain.py occ.zip newroom.zip
.venv/bin/python cause_probe.py
.venv/bin/python fusion.py newroom.zip
curl --fail --location 'https://archive.ics.uci.edu/static/public/447/condition+monitoring+of+hydraulic+systems.zip' --output hydraulic.zip
.venv/bin/python learn_evidence.py hydraulic.zip > results.log
.venv/bin/python audit_trial.py results.log
```

The programs provide in-memory reference checks and historical comparisons. They were run with assertions enabled and the printed outputs reproduced from extracted code. Different numerical library builds can vary slightly. An operational implementation needs availability timestamps, persistent manifests, access separation and independent reference adjudication. The project’s trained language model is not a dependency of these controls.


Use the first script as a transparent numerical reference. It collects forecasts in memory before evaluating them. Production needs the durable cutoff enforcement, observation quality checks and segregated verifier described in §§3 and 8. All estimates here use a fixed parameter model. The example's Monte Carlo error excludes parameter and model uncertainty.


```python
"""Python 3.12+. Run without arguments, or add the UCI Occupancy Detection ZIP."""
import csv
import hashlib
import io
import sys
import zipfile
from datetime import datetime, timedelta
from random import Random
from statistics import fmean

SHA = "4ae3f46aa98eedff564a9f6924d1635173e2fd2c816004342a9be93076d3a81a"


def predict(p, trans, steps):
    # trans[s] = P(next state 1 | state s)
    for _ in range(steps):
        p = (1 - p) * trans[0] + p * trans[1]
    return p


def update(p, likelihood):
    # likelihood[s] = P(this new observation | state s)
    a, b = (1 - p) * likelihood[0], p * likelihood[1]
    if a + b <= 0:
        raise ValueError("observation outside model support")
    return b / (a + b)


def distribution(p, trans, n):
    # Exact joint recursion for future end state and count of occupied blocks.
    mass = {(0, 0): 1 - p, (1, 0): p}
    for _ in range(n):
        out = {}
        for (s, count), w in mass.items():
            for nxt, prob in enumerate((1 - trans[s], trans[s])):
                key = (nxt, count + nxt)
                out[key] = out.get(key, 0.0) + w * prob
        mass = out
    return [sum(mass.get((s, k), 0) for s in (0, 1)) for k in range(n + 1)]


def monte_carlo(p, trans, n, minimum, draws, seed):
    rand = Random(seed).random
    hits = 0
    for _ in range(draws):
        state = int(rand() < p)
        count = 0
        for _ in range(n):
            state = int(rand() < trans[state])
            count += state
        hits += count >= minimum
    return hits / draws


def pump():
    trans = (0.30, 0.80)
    p = update(0.50, (0.20, 0.80))
    pmf = distribution(p, trans, 3)
    exact = sum(pmf[2:])
    mc = monte_carlo(p, trans, 3, 2, 100_000, 42)
    mean_l = sum(0.5 * k * w for k, w in enumerate(pmf))
    terminal = predict(p, trans, 3)
    assert max(abs(a - b) for a, b in zip(pmf, (.147, .179, .226, .448))) < 1e-12
    assert abs(mc - exact) < 0.01 and abs(terminal - 0.625) < 1e-12
    print("pump now, end, mean_L, exact, MC, Brier_if_met")
    print(*(f"{x:.6f}" for x in (p, terminal, mean_l, exact, mc, (1 - exact)**2)))


def read_table(archive, name):
    rows = list(csv.reader(io.StringIO(archive.read(name).decode())))[1:]
    # The archive has a leading index column missing from the header.
    stamp = [datetime.fromisoformat(r[1]) for r in rows]
    grid = [(t + timedelta(seconds=30)).replace(second=0) for t in stamp]
    assert all(b - a == timedelta(minutes=1) for a, b in zip(grid, grid[1:]))
    return grid, [int(float(r[4]) >= 300) for r in rows], [int(r[7]) for r in rows]


def fit(light, state):
    def rates(x, y):
        return tuple((1 + sum(v for u, v in zip(x, y) if u == s)) /
                     (2 + x.count(s)) for s in (0, 1))
    return fmean(state), rates(state[:-1], state[1:]), rates(state, light)


def filter_window(bits, prior, trans, bright):
    # Rebuild this window from the training prior each time.
    # Earlier window posteriors never enter this calculation.
    p = prior
    for j, bit in enumerate(bits):
        if j:
            p = predict(p, trans, 1)
        p = update(p, [v if bit else 1 - v for v in bright])
    return p


def issue(light, params):
    prior, trans, bright = params
    origins = range(14, len(light))
    now = {i: filter_window(light[i-14:i+1], prior, trans, bright) for i in origins}
    future = {h: {i: predict(p, trans, h) for i, p in now.items()
                  if i + h < len(light)} for h in (0, 5, 30, 60)}
    path = {}
    for i in range(14, len(light) - 30, 30):
        p = now[i]
        exact = sum(distribution(p, trans, 30)[15:])
        mc = monte_carlo(p, trans, 30, 15, 2048, 81000 + i)
        path[i] = (p, exact, mc)
    return now, future, path


def replay(filename):
    with open(filename, "rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != SHA:
            raise ValueError("expected the original UCI 357 zip")
    with zipfile.ZipFile(filename) as z:
        t0, x0, y0 = read_table(z, "datatraining.txt")
        t1, x1, y1 = read_table(z, "datatest2.txt")
    assert max(t0) < min(t1) and (len(x0), len(x1)) == (8143, 9752)
    params = fit(x0, y0)
    # Labels y1 are used only by the evaluator after every forecast is frozen.
    now, future, path = issue(x1, params)
    print("prior, transition to occupied, bright likelihood", params)
    print("minutes n Brier_model Brier_hold Brier_prior accuracy_at_0.5")
    for h, preds in future.items():
        bs = fmean((p - y1[i+h])**2 for i, p in preds.items())
        hold = fmean((now[i] - y1[i+h])**2 for i in preds)
        base = fmean((params[0] - y1[i+h])**2 for i in preds)
        acc = fmean((p >= .5) == bool(y1[i+h]) for i, p in preds.items())
        print(h, len(preds), *(f"{v:.6f}" for v in (bs, hold, base, acc)))
    # One illustrative episode selected after inspecting the replay.
    print("origin P_now now_label P_at_16:32 Brier_at_16:32")
    for i in range(1514, 1545, 5):
        prob = predict(now[i], params[1], 1544 - i)
        print(str(t1[i]), f"{now[i]:.6f}", y1[i], f"{prob:.6f}",
              f"{(prob - y1[1544])**2:.6f}")
    truth = {i: int(sum(y1[i+1:i+31]) >= 15) for i in path}
    scores = [fmean((row[j] - truth[i])**2 for i, row in path.items())
              for j in (0, 1, 2)]
    error = fmean(abs(ex - mc) for _, ex, mc in path.values())
    print("path n hits Brier_hold Brier_exact Brier_MC mean_abs_MC_error")
    print(len(path), sum(truth.values()), *(f"{v:.6f}" for v in (*scores, error)))


if __name__ == "__main__":
    pump()
    if len(sys.argv) == 2:
        replay(sys.argv[1])
```

**Reference output**

```text
pump now, end, mean_L, exact, MC, Brier_if_met
0.800000 0.625000 0.987500 0.674000 0.673630 0.106276
prior, transition to occupied, bright likelihood (0.2123296082524868, (0.003273067331670823, 0.9878612716763006), (0.03600374064837905, 0.9965337954939342))
minutes n Brier_model Brier_hold Brier_prior accuracy_at_0.5
0 9738 0.011576 0.011576 0.165316 0.987266
5 9733 0.016349 0.016980 0.165082 0.982328
30 9708 0.057361 0.057122 0.164087 0.942110
60 9678 0.095260 0.094430 0.162673 0.905662
origin P_now now_label P_at_16:32 Brier_at_16:32
2015-02-12 16:02:00 0.000012 0 0.079109 0.848040
2015-02-12 16:07:00 0.000012 0 0.068347 0.867977
2015-02-12 16:12:00 0.721472 1 0.585533 0.171783
2015-02-12 16:17:00 0.999539 1 0.835944 0.026914
2015-02-12 16:22:00 0.999539 1 0.886300 0.012928
2015-02-12 16:27:00 0.999539 1 0.940722 0.003514
2015-02-12 16:32:00 0.999539 1 0.999539 0.000000
path n hits Brier_hold Brier_exact Brier_MC mean_abs_MC_error
324 68 0.037253 0.035592 0.035752 0.004308
```

## Appendix B. Time scales and window selection

Save as `scale_demo.py`. Run beside Appendix A. The first part uses ideal single-frequency decays with adequate sampling and a recorded onset. The second part chooses a separate trailing history per target using strictly earlier labels. For real signals test noise, peak uncertainty, multiple modes, changing frequency, non-exponential decay and missing observations. The elementary peak estimator deliberately declines cases without enough positive decaying peaks.

```python
"""Run beside temporal_demo.py, with or without the UCI ZIP."""
import math
import sys
import zipfile
from statistics import fmean, median
from temporal_demo import filter_window, fit, predict, read_table, SHA
import hashlib


def infer_scales(x, fs):
    # Fixture only: one clean decaying tone after an identified transient.
    peaks = [(i / fs, x[i]) for i in range(1, len(x)-1)
             if x[i-1] < x[i] >= x[i+1] and x[i] > 0.0001]
    if len(peaks) < 6:
        return None
    periods = [b[0]-a[0] for a, b in zip(peaks, peaks[1:])]
    drops = [math.log(a[1]/b[1]) for a, b in zip(peaks, peaks[1:])]
    if min(drops) <= 0:
        return None
    period = median(periods)
    tau = period / median(drops)
    return 1 / period, tau, 8 * period, 3 * tau


def physical_examples():
    fs = 400
    print("Hz tau_s eight_cycles_s three_tau_s")
    for f, tau in [(50, 0.2), (50, 4.0), (5, 4.0)]:
        x = [math.exp(-i/(fs*tau))*math.sin(2*math.pi*i*f/fs)
             for i in range(fs*15)]
        est = infer_scales(x, fs)
        assert est and abs(est[0]-f) < 1e-8 and abs(est[1]-tau) < 1e-8
        print(*(f"{v:.3f}" for v in est))
    assert infer_scales([0.0]*1000, fs) is None


def choose_windows(filename):
    with open(filename, "rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == SHA
    with zipfile.ZipFile(filename) as z:
        _, train_x, train_y = read_table(z, "datatraining.txt")
        _, test_x, test_y = read_table(z, "datatest2.txt")
    # One fixed training subset. No parameter refit during selection or evaluation.
    model = fit(train_x[:5400], train_y[:5400])
    widths = (1, 3, 5, 15, 30, 60)

    def grid(x):
        return {w: [filter_window(x[i-w+1:i+1], *model)
                    for i in range(59, len(x))] for w in widths}

    def loss(preds, y, w, h):
        n = len(y) - 59 - h
        return fmean((predict(preds[w][j], model[1], h) - y[j+59+h])**2
                     for j in range(n))

    dev = grid(train_x[5400:])
    horizons = (0, 5, 30, 60)
    choice = {h: min(widths, key=lambda w: (loss(dev, train_y[5400:], w, h), w))
              for h in horizons}
    test = grid(test_x)
    print("minutes selected_width Brier_selected Brier_fixed15")
    for h, w in choice.items():
        print(h, w, f"{loss(test, test_y, w, h):.6f}",
              f"{loss(test, test_y, 15, h):.6f}")


if __name__ == "__main__":
    physical_examples()
    if len(sys.argv) == 2:
        choose_windows(sys.argv[1])
```

**Reference output**

```text
Hz tau_s eight_cycles_s three_tau_s
50.000 0.200 0.160 0.600
50.000 4.000 0.160 12.000
5.000 4.000 1.600 12.000
minutes selected_width Brier_selected Brier_fixed15
0 15 0.010991 0.010991
5 3 0.015809 0.015966
30 5 0.061284 0.061286
60 15 0.102441 0.102441
```

## Appendix C. Policy search

Save as `policy_search.py`. The field names `slow` and `fast` select the default and change-response windows respectively. Their widths can be searched independently. The search is a bounded example of changing a policy's structure, including lookback, blending and generation of new durations. The reference run uses fixed settings. A calling agent can submit validated changes to the budget, lookbacks and mix weights through the search function. Extending the proposal operators or replacing this optimizer is a separate experiment under §9. The program prints comparisons only. It never changes a deployed selector.

```python
"""Bounded policy evolution. Python 3.12, beside temporal_demo.py. No external calls."""
import hashlib
import sys
import zipfile
from dataclasses import dataclass, replace
from statistics import fmean
from temporal_demo import SHA, read_table, fit, filter_window, predict

H = (0, 5, 30, 60)
WIDTHS = (1, 3, 5, 15, 30, 60)
LOOKBACK = (2, 5, 10)


@dataclass(frozen=True, order=True)
class Policy:
    slow: int
    fast: int
    lookback: int = 0
    mix: float = 0.0


def neighbors(parent, lookbacks=LOOKBACK, blends=(0.5, 1.0)):
    # Change the time scales, the change detector, or the fusion rule.
    yield parent
    for w in WIDTHS:
        yield replace(parent, slow=w)
        yield replace(parent, fast=w)
    for k in lookbacks:
        for weight in blends:
            yield replace(parent, lookback=k, mix=weight)
    # Generate a previously unlisted duration from the current policy.
    for field in ("slow", "fast"):
        w = getattr(parent, field)
        for new_w in {max(1, w // 2), min(60, w + max(1, w // 2))}:
            yield replace(parent, **{field: new_w})


class Bank:
    def __init__(self, x, params):
        self.x, self.params, self.cache = x, params, {}

    def series(self, width):
        if width not in self.cache:
            self.cache[width] = [filter_window(self.x[i-width+1:i+1], *self.params)
                                 for i in range(59, len(self.x))]
        return self.cache[width]

    def issue(self, policy, h):
        slow, fast = self.series(policy.slow), self.series(policy.fast)
        result = []
        for j in range(len(slow)-h):
            i = j + 59
            block = self.x[i-policy.lookback:i+1]
            changed = min(block) != max(block)
            w = policy.mix if changed else 0
            p = (1-w)*slow[j] + w*fast[j]
            result.append(predict(p, self.params[1], h))
        return result


def loss(preds, y, h):
    reference = y[59+h:]
    assert len(preds) == len(reference) > 0
    return fmean((p-v)**2 for p, v in zip(preds, reference))


def search(bank, y, h, *, rounds=3, beam=4, lookbacks=LOOKBACK, blends=(0.5, 1.0)):
    if not (type(rounds) is int and 1 <= rounds <= 5 and type(beam) is int and 1 <= beam <= 8):
        raise ValueError("search budget")
    if not (1 <= len(lookbacks) <= 6 and 1 <= len(blends) <= 6
            and all(type(k) is int and 1 <= k <= 59 for k in lookbacks)
            and all(type(w) in (int, float) and 0 <= w <= 1 for w in blends)):
        raise ValueError("invalid proposal")
    scores = {}

    def rank(p):
        if p not in scores:
            scores[p] = loss(bank.issue(p, h), y, h)
        return (scores[p], bool(p.lookback), p)

    # The seed matches Appendix B. Candidate selection uses development labels only.
    seed = min((Policy(w, 1) for w in WIDTHS), key=rank)
    frontier = [seed]
    for _ in range(rounds):
        pool = {q for parent in frontier for q in neighbors(parent, lookbacks, blends)}
        frontier = sorted(pool, key=rank)[:beam]
    return seed, frontier[0], len(scores)


def main(filename):
    with open(filename, "rb") as f:
        assert hashlib.file_digest(f, "sha256").hexdigest() == SHA
    with zipfile.ZipFile(filename) as z:
        _, x, y = read_table(z, "datatraining.txt")
        model = fit(x[:5400], y[:5400])
        dev = Bank(x[5400:], model)
        frozen = {h: search(dev, y[5400:], h) for h in H}
        _, xt, yt = read_table(z, "datatest2.txt")
    future = Bank(xt, model)
    print("h seed_W proposals policy(slow,fast,lookback,mix) dev_old dev_new test_old test_new")
    for h, (seed, challenger, count) in frozen.items():
        a = loss(future.issue(seed, h), yt, h)
        b = loss(future.issue(challenger, h), yt, h)
        d0 = loss(dev.issue(seed, h), y[5400:], h)
        d1 = loss(dev.issue(challenger, h), y[5400:], h)
        print(h, seed.slow, count, challenger,
              f"{d0:.6f}", f"{d1:.6f}", f"{a:.6f}", f"{b:.6f}")
    print("RESEARCH ONLY: fresh independent evaluation required before release")


if __name__ == "__main__":
    main(sys.argv[1])
```

**Reference output**

```text
h seed_W proposals policy(slow,fast,lookback,mix) dev_old dev_new test_old test_new
0 15 100 Policy(slow=7, fast=1, lookback=5, mix=1.0) 0.003885 0.002517 0.010991 0.011394
5 3 104 Policy(slow=4, fast=1, lookback=2, mix=1.0) 0.009064 0.008017 0.015809 0.016912
30 5 99 Policy(slow=5, fast=1, lookback=2, mix=1.0) 0.062971 0.062204 0.061284 0.061544
60 15 100 Policy(slow=5, fast=1, lookback=2, mix=1.0) 0.109826 0.109500 0.102441 0.102466
RESEARCH ONLY: fresh independent evaluation required before release
```

## Appendix D. Attenuation and forecast gain

Save as `gain_check.py`. Run with no arguments for pulse and tone controls. Add occ.zip to replay the four specific Appendix C challengers. If a different policy is selected, change the test manifest and evaluate that frozen candidate separately.

```python
"""Check signal loss, then test fixed interventions on the four frozen challengers."""
from math import sin, pi
from statistics import fmean
import sys
import zipfile
from policy_search import Bank, H, Policy, fit, loss, read_table
from temporal_demo import SHA
import hashlib

# Independent of any outcome label in the test stream. Taken from Appendix C.
POLICIES = (Policy(7, 1, 5, 1.), Policy(4, 1, 2, 1.),
            Policy(5, 1, 2, 1.), Policy(5, 1, 2, 1.))


def controls():
    for name, x in (("tone", [sin(2*pi*10*i/100) for i in range(200)]),
                    ("pulse", [float(i == 90) for i in range(200)])):
        avg = [fmean(x[i-9:i+1]) for i in range(9, len(x))]
        detail = [v-m for v, m in zip(x[9:], avg)]
        err = max(abs(m+d-v) for m, d, v in zip(avg, detail, x[9:]))
        print(name, "average_peak", round(max(map(abs,avg)), 8),
              "reconstruction_error", round(err, 12))
        assert err < 1e-12


def diagnostic(filename):
    with open(filename, "rb") as fp:
        assert hashlib.file_digest(fp, "sha256").hexdigest() == SHA
    with zipfile.ZipFile(filename) as z:
        _, x, y = read_table(z, "datatraining.txt")
        _, xt, yt = read_table(z, "datatest2.txt")
    params = fit(x[:5400], y[:5400])
    a, b = params[1]
    base = a/(1-b+a)
    bank = Bank(xt, params)
    dev = Bank(x[5400:], params)
    print("h retained_fraction Brier_g0.8 Brier_g1 Brier_g1.25 Brier_undo_decay dev_gain Brier_selected")
    for h, policy in zip(H, POLICIES):
        rho = (b-a)**h
        raw = bank.issue(policy, h)
        def adjust(g, values=raw):
            return [max(0., min(1., base + g*(p-base))) for p in values]
        scores = [loss(adjust(g), yt, h) for g in (0.8, 1., 1.25, 1/rho)]
        old = dev.issue(policy, h)
        candidates = [i/20 for i in range(10, 41)]
        g = min(candidates, key=lambda v: (loss(adjust(v, old), y[5400:], h), abs(1-v)))
        print(h, f"{rho:.6f}", *(f"{v:.6f}" for v in scores),
              f"{g:.2f}", f"{loss(adjust(g), yt, h):.6f}")
        assert max(abs(s-t) for s,t in zip(adjust(1/rho),
                   bank.issue(policy, 0)[:len(raw)])) < 1e-12


if __name__ == "__main__":
    controls()
    if len(sys.argv) == 2:
        diagnostic(sys.argv[1])
```

**Reference output**

```text
tone average_peak 0.0 reconstruction_error 0.0
pulse average_peak 0.1 reconstruction_error 0.0
h retained_fraction Brier_g0.8 Brier_g1 Brier_g1.25 Brier_undo_decay dev_gain Brier_selected
0 1.000000 0.014983 0.011394 0.013616 0.011394 1.00 0.011394
5 0.910261 0.023816 0.016912 0.018297 0.017618 1.40 0.018889
30 0.568848 0.072878 0.061544 0.053516 0.058218 1.55 0.052888
60 0.323588 0.111220 0.102466 0.093515 0.095728 2.00 0.079940
```

## Appendix E. Preserving fast and slow signals

Save as `detail_test.py`. Run with occ.zip and newroom.zip in order. This comparison and Appendices F and H use NumPy and scikit-learn. The script resets history at cadence breaks and keeps all comparisons within a row on the same eligible origins.

```python
"""Two recorded-room tests. Python 3.12, numpy 2.3.5 and scikit-learn 1.8.0."""
import csv
import hashlib
import io
import sys
import zipfile
from datetime import datetime
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from temporal_demo import SHA

ROOM_SHA = "a0db79ee96ea297c22458ac77a28fba20d41246e75d24b2655ca3ab624cc08fd"


def contents(path, name, digest):
    with open(path, "rb") as fp:
        assert hashlib.file_digest(fp, "sha256").hexdigest() == digest
    with zipfile.ZipFile(path) as z:
        return list(csv.reader(io.StringIO(z.read(name).decode())))[1:]


def office(rows):
    return [(datetime.fromisoformat(r[1]), [float(r[4])], int(r[7])) for r in rows]


def extract(rows, step, h):
    t, v, truth = zip(*rows)
    x = np.array(v)
    times = np.array([(a-t[0]).total_seconds() for a in t])
    segment = np.r_[0, np.cumsum(abs(np.diff(times)-step) > 5)]
    i = np.arange(14, len(x)-h)
    i = i[segment[i-14] == segment[i+h]]
    block = x[i[:, None] + np.arange(-14, 1)]
    slow = block.mean(axis=1)
    detail = x[i] - slow
    assert np.allclose(slow + detail, x[i], rtol=0, atol=1e-10)
    views = {"average": slow, "raw": x[i], "average_and_detail": np.c_[slow, detail],
             "raw_average_detail": np.c_[x[i], slow, detail]}
    return views, np.array(truth)[i+h]


def compare(name, train, test, step):
    for h in (0, round(300/step)):
        a, y = extract(train, step, h)
        b, ref = extract(test, step, h)
        print(name, "steps", h, "train", len(y), "test", len(ref), "occupied", ref.sum())
        for key in a:
            model = RandomForestClassifier(n_estimators=128, max_depth=6, max_features=1.0,
                      min_samples_leaf=8, random_state=2026, n_jobs=1).fit(a[key], y)
            p = model.predict_proba(b[key])[:, 1]
            fp = int(((p >= .5) & (ref == 0)).sum())
            fn = int(((p < .5) & (ref == 1)).sum())
            print(key, 'Brier', f"{np.mean((p-ref)**2):.6f}", 'FP', fp, 'FN', fn)


def main(first, second):
    train = office(contents(first, "datatraining.txt", SHA))[:5400]
    test = office(contents(first, "datatest2.txt", SHA))
    compare("UCI357", train, test, 60)
    r = contents(second, "Occupancy_Estimation.csv", ROOM_SHA)
    data = [(datetime.fromisoformat(row[0].replace("/", "-")+" "+row[1]),
             list(map(float, row[6:10])), int(int(row[-1]) > 0)) for row in r]
    cut = int(0.6*len(data))
    assert max(d[0] for d in data[:cut]) < min(d[0] for d in data[cut:])
    compare("UCI864", data[:cut], data[cut:], 30)


if __name__ == "__main__":
    main(*sys.argv[1:])
```

**Reference output**

```text
UCI357 steps 0 train 5386 test 9738 occupied 2035
average Brier 0.017174 FP 52 FN 132
raw Brier 0.010559 FP 53 FN 64
average_and_detail Brier 0.016581 FP 52 FN 344
raw_average_detail Brier 0.010339 FP 37 FN 67
UCI357 steps 5 train 5381 test 9733 occupied 2030
average Brier 0.030435 FP 73 FN 430
raw Brier 0.018047 FP 76 FN 80
average_and_detail Brier 0.022848 FP 132 FN 101
raw_average_detail Brier 0.018563 FP 70 FN 111
UCI864 steps 0 train 4836 test 3371 occupied 238
average Brier 0.045433 FP 5 FN 151
raw Brier 0.042124 FP 0 FN 142
average_and_detail Brier 0.044468 FP 5 FN 150
raw_average_detail Brier 0.042124 FP 0 FN 142
UCI864 steps 10 train 4057 test 2923 occupied 198
average Brier 0.045664 FP 12 FN 125
raw Brier 0.044530 FP 10 FN 122
average_and_detail Brier 0.045568 FP 12 FN 125
raw_average_detail Brier 0.044172 FP 10 FN 122
```

## Appendix F. Timing the boost

Save as `timed_gain.py`. Run with occ.zip and newroom.zip in order. Triggers use only past and present inputs. The reference branch uses a rolling mean prediction for transparency. Compare it to a phase-aware predictor when the signal is periodic.

```python
"""Timed fast-path gain. Run beside temporal_demo.py and detail_test.py."""
import sys
from datetime import datetime
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from detail_test import SHA, ROOM_SHA, contents, office, extract


def trigger(rows, step, floor):
    # Compute the gate on the full prefix stream before checking label eligibility.
    t, x, _ = zip(*rows)
    x = np.asarray(x)
    z = np.zeros(len(rows))
    decay = np.zeros(len(rows))
    start = 0
    for i in range(1, len(x)):
        dt = (t[i] - t[i-1]).total_seconds()
        if abs(dt-step) > 5:
            start = i
        if i - start < 14:
            continue
        past = x[i-14:i]
        d = abs(x[i] - past.mean(axis=0)) / np.maximum(past.std(axis=0), floor)
        z[i] = float(d.max() >= 3.0)
        decay[i] = max(z[i], decay[i-1]*2**(-dt/(3*step)))
    return z, decay


def compare(name, train, test, step):
    floor = np.maximum(1., .05*np.percentile([x for _, x, _ in train], 95, axis=0))
    now, tail = trigger(test, step, floor)
    # Use the same eligible origins as Appendix E. Gaps reset the detector.
    for h in (0, round(300/step)):
        a, y = extract(train, step, h)
        b, ref = extract(test, step, h)
        t = [r[0] for r in test]
        seconds = [(v-t[0]).total_seconds() for v in t]
        seg = np.r_[0, np.cumsum(abs(np.diff(seconds)-step) > 5)]
        i = np.arange(14, len(test)-h)
        i = i[seg[i-14] == seg[i+h]]
        assert len(i) == len(ref)
        def model(key):
            rf = RandomForestClassifier(n_estimators=128, max_depth=6, max_features=1.0,
                        min_samples_leaf=8, random_state=2026, n_jobs=1)
            return rf.fit(a[key], y).predict_proba(b[key])[:, 1]
        slow, fast = model("average"), model("raw")
        print(name, h, "eligible", len(i), "triggered", int(now[i].sum()))
        # Exploratory extension: allow renewed disagreement to keep fast evidence active.
        conflict = np.abs(fast-slow) >= .25
        extended = np.maximum(tail[i], conflict.astype(float))
        print("large_disagreement", int(conflict.sum()))
        for key, g in (("slow", 0), ("fast", 1), ("instant", now[i]),
                       ("decay", tail[i]), ("extended", extended)):
            p = slow + g*(fast-slow)
            fp = int(((p >= .5) & (ref == 0)).sum())
            fn = int(((p < .5) & (ref == 1)).sum())
            print(key, f"{np.mean((p-ref)**2):.6f}", fp, fn)


if __name__ == "__main__":
    train = office(contents(sys.argv[1], "datatraining.txt", SHA))[:5400]
    test = office(contents(sys.argv[1], "datatest2.txt", SHA))
    compare("UCI357", train, test, 60)
    r = contents(sys.argv[2], "Occupancy_Estimation.csv", ROOM_SHA)
    data = [(datetime.fromisoformat(row[0].replace("/", "-")+" "+row[1]),
             list(map(float, row[6:10])), int(int(row[-1]) > 0)) for row in r]
    cut = int(0.6*len(data))
    compare("UCI864", data[:cut], data[cut:], 30)
```

**Reference output**

```text
UCI357 0 eligible 9738 triggered 75
large_disagreement 226
slow 0.017174 52 132
fast 0.010559 53 64
instant 0.017046 57 126
decay 0.013634 60 106
extended 0.010785 53 58
UCI357 5 eligible 9733 triggered 75
large_disagreement 224
slow 0.030435 73 430
fast 0.018047 76 80
instant 0.028879 74 413
decay 0.025217 76 397
extended 0.020205 61 312
UCI864 0 eligible 3371 triggered 6
large_disagreement 18
slow 0.045433 5 151
fast 0.042124 0 142
instant 0.044254 3 149
decay 0.042785 0 145
extended 0.042160 0 142
UCI864 10 eligible 2923 triggered 6
large_disagreement 5
slow 0.045664 12 125
fast 0.044530 10 122
instant 0.044545 10 123
decay 0.044262 10 122
extended 0.044249 10 122
```

## Appendix G. Distinguishing an external cause

Save as `cause_probe.py`. Run without a dataset. This controlled example illustrates causal ambiguity, an isolated change and an unmodeled combination. The example uses known synthetic assignments and a predeclared tolerance.

```python
"""Synthetic temporal cause identification under controlled, isolated changes."""
from random import Random
from statistics import fmean, pstdev

rng = Random(2026)
# Latency in ms at the next step. X is local activity, U is external demand.
# Baseline uses only measurements known to be from ordinary operation.
normal = [100 + rng.uniform(-2, 2) for _ in range(200)]
mu, sd = fmean(normal), pstdev(normal)
# Development episodes always have X=U. The two regressions are indistinguishable.
train = [(v, v, 100 + 30*v + rng.uniform(-2, 2)) for v in (0, 1) for _ in range(100)]
models = {j: [fmean(y for x, u, y in train if (x, u)[j] == s) for s in (0, 1)]
          for j in (0, 1)}
assert models[0] == models[1]


def forecast(x, u):
    return [models[0][x], models[1][u]]


def adjudicate(predictions, reference, tolerance=5):
    compatible = [name for name, guess in zip(("local", "external"), predictions)
                  if abs(guess-reference) <= tolerance]
    return compatible[0] if len(compatible) == 1 else "unresolved"


def run():
    primary = 130
    assert abs(primary-mu) > 3*sd
    assert adjudicate(forecast(1, 1), primary) == "unresolved"
    print("large deviation, two indistinguishable explanations: unresolved")
    # Commit the two hypotheses' predictions before generating test references.
    probe = forecast(0, 1)
    print("predicted ms with X=0 and U=1", [round(p, 2) for p in probe])
    for world, level in [("local", 100), ("external", 130), ("mixed", 115)]:
        refs = [level + rng.uniform(-2, 2) for _ in range(30)]
        verdict = adjudicate(probe, fmean(refs))
        print(world, "mean_ms", round(fmean(refs), 2), "verdict", verdict)
        assert verdict == (world if world != "mixed" else "unresolved")
    # A second independent instrument disputes a jump in the primary sensor.
    reference = 100
    assert abs(reference-mu) <= 3*sd and abs(primary-reference) > 5
    print("sensor disagreement: investigate measurement chain")


if __name__ == "__main__":
    run()
```

**Reference output**

```text
large deviation, two indistinguishable explanations: unresolved
predicted ms with X=0 and U=1 [100.09, 130.14]
local mean_ms 100.1 verdict local
external mean_ms 129.98 verdict external
mixed mean_ms 115.18 verdict unresolved
sensor disagreement: investigate measurement chain
```

## Appendix H. Multiple sensors and lag diagnostics

Save as `fusion.py`. Run with newroom.zip. The single- and multichannel models share identical training rows. The diagnostic lag search uses only training labels, kept outside the sensor predictors. It must not authorize a causal conclusion.

```python
"""Sensor-group comparisons on UCI 864. Requires detail_test.py and its dependencies."""
from datetime import datetime
import sys
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from detail_test import ROOM_SHA, contents, extract

GROUPS = {"light": [6, 7, 8, 9], "temperature": [2, 3, 4, 5],
          "sound": [10, 11, 12, 13], "CO2": [14], "motion": [16, 17]}
COLS = sum(GROUPS.values(), [])
SENSOR = {name: [COLS.index(k) for k in fields] for name, fields in GROUPS.items()}


def diagnostics(train):
    t, x, y = zip(*train)
    seconds = [(a-t[0]).total_seconds() for a in t]
    seg = np.r_[0, np.cumsum(abs(np.diff(seconds)-30) > 5)]
    # Equal support at every lag. A complete 15-reading prefix must be present.
    i = np.arange(14, len(x))
    i = i[seg[i] == seg[i-14]]
    x = np.array(x)
    u = np.stack([x[:, v].mean(axis=1) for v in SENSOR.values()], axis=1)
    print("training level correlation, group order", list(SENSOR))
    print(np.round(np.corrcoef(u[i].T), 2))
    print("light 1/2 correlation", round(float(np.corrcoef(x[i, 0], x[i, 1])[0, 1]), 3))
    # Offline diagnostic only. Lag l pairs a label change at i-l with a sensor
    # change at i. This may use later data relative to that label. Never a live input.
    dy = np.diff(np.array(y), prepend=y[0])
    print("eligible rising and falling edges", int(np.count_nonzero(dy[i])))
    for j, name in enumerate(SENSOR):
        delta = u[i, j] - u[i-1, j]
        r = [np.corrcoef(dy[i-k], delta)[0, 1] for k in range(14)]
        k = int(np.nanargmax(np.abs(r)))
        print(name, "r0", round(float(r[0]), 3), "peak_lag_steps", k,
              "peak_r", round(float(r[k]), 3))


def run(filename):
    rows = contents(filename, "Occupancy_Estimation.csv", ROOM_SHA)
    data = [(datetime.fromisoformat(r[0].replace("/", "-")+" "+r[1]),
             [float(r[j]) for j in COLS], int(int(r[-1]) > 0)) for r in rows]
    cut = int(.6*len(data))
    train, test = data[:cut], data[cut:]
    diagnostics(train)
    sets = dict(SENSOR)
    sets["all"] = list(range(len(COLS)))
    for name, indices in SENSOR.items():
        sets["without_"+name] = [k for k in sets["all"] if k not in indices]
    for h in (0, 10):
        a, y = extract(train, 30, h)
        b, ref = extract(test, 30, h)
        print("steps", h, "eligible", len(ref), "positive", ref.sum())
        if h == 0:
            for split, view, label in [("train", a, y), ("test", b, ref)]:
                light = view["raw"][:, 0]
                print(split, "S1 max_empty", float(light[label == 0].max()),
                      "min_occupied", float(light[label == 1].min()))
        independent_fits = []
        for key, indices in sets.items():
            select = [j+q*len(COLS) for q in range(3) for j in indices]
            train_x = a["raw_average_detail"][:, select]
            test_x = b["raw_average_detail"][:, select]
            rf = RandomForestClassifier(n_estimators=128, max_depth=6, max_features=1.0,
                     min_samples_leaf=8, random_state=2026, n_jobs=1)
            p = rf.fit(train_x, y).predict_proba(test_x)[:, 1]
            if key in SENSOR:
                independent_fits.append(p)
            fp = int(((p >= .5) & (ref == 0)).sum())
            fn = int(((p < .5) & (ref == 1)).sum())
            print(key, f"{np.mean((p-ref)**2):.6f}", "FP", fp, "FN", fn)
        for key, fn_agg in (("mean", np.mean), ("median", np.median)):
            p = fn_agg(independent_fits, axis=0)
            fp = int(((p >= .5) & (ref == 0)).sum())
            fn = int(((p < .5) & (ref == 1)).sum())
            print(key, f"{np.mean((p-ref)**2):.6f}", "FP", fp, "FN", fn)


def known_delay():
    rng = np.random.default_rng(2026)
    x = rng.normal(size=3000)
    y = np.r_[np.zeros(7), x[:-7]] + rng.normal(scale=.5, size=len(x))
    # Positive lag pairs earlier x with later y, identical support for all tests.
    r = [np.corrcoef(x[20-k:3000-k], y[20:])[0, 1] for k in range(21)]
    assert int(np.argmax(r)) == 7
    print("known delay steps", int(np.argmax(r)), "correlation", round(float(max(r)), 3))


if __name__ == "__main__":
    known_delay()
    run(sys.argv[1])
```

**Reference output**

```text
known delay steps 7 correlation 0.897
training level correlation, group order ['light', 'temperature', 'sound', 'CO2', 'motion']
[[1.   0.7  0.63 0.59 0.69]
 [0.7  1.   0.5  0.84 0.52]
 [0.63 0.5  1.   0.46 0.67]
 [0.59 0.84 0.46 1.   0.47]
 [0.69 0.52 0.67 0.47 1.  ]]
light 1/2 correlation 0.806
eligible rising and falling edges 2
light r0 0.404 peak_lag_steps 0 peak_r 0.404
temperature r0 0.018 peak_lag_steps 5 peak_r 0.028
sound r0 0.058 peak_lag_steps 2 peak_r 0.197
CO2 r0 0.0 peak_lag_steps 8 peak_r 0.039
motion r0 -0.027 peak_lag_steps 2 peak_r 0.038
steps 0 eligible 3371 positive 238
train S1 max_empty 91.0 min_occupied 105.0
test S1 max_empty 7.0 min_occupied 2.0
light 0.042124 FP 0 FN 142
temperature 0.049060 FP 17 FN 188
sound 0.007728 FP 18 FN 17
CO2 0.012469 FP 12 FN 38
motion 0.007627 FP 27 FN 0
all 0.042124 FP 0 FN 142
without_light 0.006620 FP 18 FN 0
without_temperature 0.042124 FP 0 FN 142
without_sound 0.042124 FP 0 FN 142
without_CO2 0.042124 FP 0 FN 142
without_motion 0.042124 FP 0 FN 142
mean 0.010304 FP 3 FN 10
median 0.004484 FP 6 FN 11
steps 10 eligible 2923 positive 198
light 0.044172 FP 10 FN 122
temperature 0.050604 FP 30 FN 151
sound 0.006978 FP 19 FN 3
CO2 0.015566 FP 14 FN 46
motion 0.009171 FP 27 FN 0
all 0.044887 FP 10 FN 122
without_light 0.004963 FP 17 FN 0
without_temperature 0.044755 FP 10 FN 122
without_sound 0.044164 FP 10 FN 122
without_CO2 0.045004 FP 10 FN 122
without_motion 0.044838 FP 10 FN 122
mean 0.011441 FP 12 FN 2
median 0.005167 FP 12 FN 1
```


## Appendix I. Learning which evidence to use

Save as `learn_evidence.py`. Pass the original UCI 447 archive as the first argument. The development and final comparisons are fixed in the script. Only the profile outcome labels for the first two blocks are used for fitting and selection. The split was designed after examining the profile structure. This is a retrospective evaluation. Separate processes should enforce the evidence boundary in production.

```python
"""Replay a sensor and window search on UCI 447. Python 3.12, NumPy, scikit-learn."""
import hashlib
import json
import sys
from zipfile import ZipFile
import numpy as np
from sklearn.ensemble import RandomForestClassifier

DIGEST = "24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2"
BASE = "PS1"
EXTRAS = ("TS1", "PS2", "EPS1", "FS1", "FS2", "VS1")
WIDTHS = (60, 10, 1)
INCUMBENT = ("TS1", 60)
RATES = dict(PS1=100, PS2=100, EPS1=100, TS1=1, FS1=10, FS2=10, VS1=1)
A, B, END = 732, 1464, 2205


def features(z, start, stop, names):
    """Extract means and standard deviations separately in each non-overlapping bin."""
    out = {}
    for name in names:
        rate = RATES[name]
        with z.open(name + ".txt") as fp:
            part = np.loadtxt(fp, skiprows=start, max_rows=stop-start)
        assert part.shape == (stop-start, 60*rate) and np.isfinite(part).all()
        for width in WIDTHS:
            bins = part.reshape(len(part), 60//width, rate*width)
            out[name, width] = np.c_[bins.mean(axis=2), bins.std(axis=2)]
    return out


def design(bank, names, width):
    return np.column_stack([bank[name, width] for name in names])


def fit(x, label):
    return RandomForestClassifier(n_estimators=128, max_depth=6, min_samples_leaf=5,
                random_state=2026, n_jobs=1, max_features="sqrt").fit(x, label)


def brier(pred, label):
    return float(np.mean((pred-label)**2))


def choose(train, label):
    # Only the first two blocks are accessible here. Retain the incumbent on ties.
    results = {}
    for extra in EXTRAS:
        for width in WIDTHS:
            x = design(train, (BASE, extra), width)
            model = fit(x[:A], label[:A])
            p = model.predict_proba(x[A:])[:, 1]
            results[extra, width] = brier(p, label[A:])
    for key, loss in results.items():
        print("development", *key, f"{loss:.6f}")
    return min(results, key=results.get)


def report(name, p, profile, mask):
    pred, state = p[mask], profile[mask, 2]
    affected = state > 0
    fp = int(np.sum((pred >= .5) & ~affected))
    weak = int(np.sum((pred < .5) & (state == 1)))
    severe = int(np.sum((pred < .5) & (state == 2)))
    print(name, f"Brier {brier(pred, affected):.6f}",
          "FP", fp, "weak_FN", weak, "severe_FN", severe, "errors", fp+weak+severe)


def run(source):
    with open(source, "rb") as fp:
        if hashlib.file_digest(fp, "sha256").hexdigest() != DIGEST:
            raise ValueError("UCI archive digest mismatch")
    with ZipFile(source) as z:
        names = (BASE,) + EXTRAS
        train = features(z, 0, B, names)
        with z.open("profile.txt") as fp:
            label = np.loadtxt(fp, dtype=int, max_rows=B)[:, 2] > 0
        winner, width = choose(train, label)
        # Predefined controls isolate extra training data, sensor choice and binning.
        specs = {"original": ((BASE, INCUMBENT[0]), 60, A),
                 "refreshed": ((BASE, INCUMBENT[0]), 60, B),
                 "pressure": ((BASE,), 60, B),
                 "sensor_only_change": ((BASE, winner), 60, B),
                 "window_only_change": ((BASE, INCUMBENT[0]), width, B),
                 "selected": ((BASE, winner), width, B),
                 "extra_alone": ((winner,), width, B),
                 "all_seven": (names, width, B)}
        print("frozen", json.dumps(specs, sort_keys=True), flush=True)
        fitted = {k:fit(design(train, fields, w)[:n], label[:n])
                  for k, (fields, w, n) in specs.items()}
        test = features(z, B, END, names)
        pred = {k:fitted[k].predict_proba(design(test, fields, w))[:, 1]
                for k, (fields, w, _) in specs.items()}
        # Reveal the evaluation outcomes only after every prediction has been made.
        with z.open("profile.txt") as fp:
            profile = np.loadtxt(fp, dtype=int, skiprows=B)
    assert profile.shape == (END-B, 5)
    for subset, mask in (("all", np.ones(len(profile), bool)),
                         ("stable", profile[:, 4] == 0),
                         ("possibly_transient", profile[:, 4] == 1)):
        print(subset, "counts [none, weak, severe]", np.bincount(profile[mask, 2]))
        for k, p in pred.items():
            report(k, p, profile, mask)
    y = profile[:, 2] > 0
    old = (pred["refreshed"] >= .5) != y
    new = (pred["selected"] >= .5) != y
    print("corrected", int(sum(old & ~new)), "introduced", int(sum(~old & new)),
          "still_wrong", int(sum(old & new)))


if __name__ == "__main__":
    run(sys.argv[1])
```

**Reference output**

```text
development TS1 60 0.433923
development TS1 10 0.402823
development TS1 1 0.431486
development PS2 60 0.449077
development PS2 10 0.401601
development PS2 1 0.421032
development EPS1 60 0.443525
development EPS1 10 0.371981
development EPS1 1 0.419082
development FS1 60 0.045036
development FS1 10 0.031824
development FS1 1 0.028183
development FS2 60 0.448268
development FS2 10 0.409255
development FS2 1 0.422851
development VS1 60 0.452114
development VS1 10 0.383246
development VS1 1 0.436547
frozen {"all_seven": [["PS1", "TS1", "PS2", "EPS1", "FS1", "FS2", "VS1"], 1, 1464], "extra_alone": [["FS1"], 1, 1464], "original": [["PS1", "TS1"], 60, 732], "pressure": [["PS1"], 60, 1464], "refreshed": [["PS1", "TS1"], 60, 1464], "selected": [["PS1", "FS1"], 1, 1464], "sensor_only_change": [["PS1", "FS1"], 60, 1464], "window_only_change": [["PS1", "TS1"], 1, 1464]}
all counts [none, weak, severe] [413 164 164]
original Brier 0.425133 FP 0 weak_FN 164 severe_FN 164 errors 328
refreshed Brier 0.292191 FP 0 weak_FN 164 severe_FN 164 errors 328
pressure Brier 0.442317 FP 0 weak_FN 164 severe_FN 164 errors 328
sensor_only_change Brier 0.079760 FP 0 weak_FN 89 severe_FN 0 errors 89
window_only_change Brier 0.415319 FP 0 weak_FN 164 severe_FN 164 errors 328
selected Brier 0.073832 FP 0 weak_FN 124 severe_FN 0 errors 124
extra_alone Brier 0.062805 FP 0 weak_FN 98 severe_FN 0 errors 98
all_seven Brier 0.057112 FP 0 weak_FN 86 severe_FN 0 errors 86
stable counts [none, weak, severe] [169 160 160]
original Brier 0.628313 FP 0 weak_FN 160 severe_FN 160 errors 320
refreshed Brier 0.407141 FP 0 weak_FN 160 severe_FN 160 errors 320
pressure Brier 0.653910 FP 0 weak_FN 160 severe_FN 160 errors 320
sensor_only_change Brier 0.118228 FP 0 weak_FN 87 severe_FN 0 errors 87
window_only_change Brier 0.613596 FP 0 weak_FN 160 severe_FN 160 errors 320
selected Brier 0.110065 FP 0 weak_FN 122 severe_FN 0 errors 122
extra_alone Brier 0.093541 FP 0 weak_FN 97 severe_FN 0 errors 97
all_seven Brier 0.084929 FP 0 weak_FN 85 severe_FN 0 errors 85
possibly_transient counts [none, weak, severe] [244   4   4]
original Brier 0.030867 FP 0 weak_FN 4 severe_FN 4 errors 8
refreshed Brier 0.069133 FP 0 weak_FN 4 severe_FN 4 errors 8
pressure Brier 0.031725 FP 0 weak_FN 4 severe_FN 4 errors 8
sensor_only_change Brier 0.005112 FP 0 weak_FN 2 severe_FN 0 errors 2
window_only_change Brier 0.030568 FP 0 weak_FN 4 severe_FN 4 errors 8
selected Brier 0.003523 FP 0 weak_FN 2 severe_FN 0 errors 2
extra_alone Brier 0.003162 FP 0 weak_FN 1 severe_FN 0 errors 1
all_seven Brier 0.003134 FP 0 weak_FN 1 severe_FN 0 errors 1
corrected 204 introduced 0 still_wrong 124
```


## Appendix J. Finding the next experiment

Save as `audit_trial.py`. Pass the text report from Appendix I. This illustrative post-run check verifies consistency of the compared counts, looks for category regressions and proposes a follow-up comparison. It also exercises the binding rules. A production verifier must recompute scores from individual signed predictions and outcomes. This utility cannot issue a release.

```python
"""Diagnostic follow-up after the replay. No authority to release a model."""
import json
from pathlib import Path
import re
import sys

LINE = re.compile(r"^(\w+) Brier ([\d.]+) FP (\d+) weak_FN (\d+) severe_FN (\d+) errors (\d+)$")
KINDS = ("false_alarm", "missed_weak", "missed_severe")


def read_log(text):
    block, rows = None, {}
    for line in text.splitlines():
        if " counts [none, weak, severe]" in line:
            block = line.split()[0]
            if block in rows:
                raise ValueError("duplicate block")
            rows[block] = {}
        elif block and (m := LINE.fullmatch(line)):
            key, p, *counts = m.groups()
            a, b, c, total = map(int, counts)
            if not 0 <= float(p) <= 1 or a+b+c != total or key in rows[block]:
                raise ValueError("invalid aggregate")
            rows[block][key] = (float(p), (a, b, c))
    if set(rows) != {"all", "stable", "possibly_transient"}:
        raise ValueError("missing evaluation block")
    for key in ("selected", "sensor_only_change", "refreshed"):
        for i in range(3):
            if rows["all"][key][1][i] != sum(rows[g][key][1][i]
                    for g in ("stable", "possibly_transient")):
                raise ValueError("inconsistent counts")
    return rows


def question(rows):
    # An ablation changes only the temporal representation of the selected pair.
    score, errs = rows["all"]["selected"]
    control, ref = rows["all"]["sensor_only_change"]
    changes = dict(zip(KINDS, (a-b for a, b in zip(errs, ref))))
    worse = [name for name in KINDS if changes[name] > 0]
    if score < control and worse:
        action = "compare objective, calibration and threshold at fixed sensor pair"
    elif worse:
        action = "investigate window regression at fixed sensor pair"
    else:
        action = "replicate across independent systems"
    return {"status": "research_only", "next_comparison": action,
            "worsened": worse, "delta_error_counts": changes,
            "new_evaluation_cohort_required": True}


def binding(record, expected, cutoff, used_roots):
    """Illustrative direct-match check. Times use one prevalidated clock."""
    fields = ("instance", "quantity", "site", "unit", "method")
    if any(not record.get(k) or record[k] != expected[k] for k in fields):
        return "unmatched"
    if not (record["valid_from"] <= record["time"] < record["valid_until"]
            and record["time"] <= record["available"] <= cutoff):
        return "ineligible"
    if not record["roots"] or used_roots.intersection(record["roots"]):
        return "dependent_or_unknown"
    # Distinct root IDs alone cannot establish statistical independence.
    return "matched"


def check_binding():
    target = dict(instance="car1", quantity="temperature", site="oil_sump",
                  unit="degC", method="probe")
    r = dict(target, valid_from=1, time=5, valid_until=9, available=6, roots=["a"])
    for change, want in [({}, "matched"), ({"instance": "car2"}, "unmatched"),
                         ({"site": "coolant_outlet"}, "unmatched"),
                         ({"site": ""}, "unmatched"), ({"valid_until": 5}, "ineligible"),
                         ({"available": 7}, "ineligible"),
                         ({"roots": ["b"]}, "dependent_or_unknown"),
                         ({"roots": []}, "dependent_or_unknown")]:
        assert binding(r | change, target, 6, {"b"}) == want
    serum = dict(instance="person1", quantity="albumin", site="serum",
                 unit="g/L", method="assay")
    assert binding(r | serum | {"site": "urine"}, serum, 6, set()) == "unmatched"
    print("binding checks passed", 9)


if __name__ == "__main__":
    check_binding()
    records = read_log(Path(sys.argv[1]).read_text())
    print(json.dumps(question(records), sort_keys=True))
```

**Reference output**

```text
binding checks passed 9
{"delta_error_counts": {"false_alarm": 0, "missed_severe": 0, "missed_weak": 35}, "new_evaluation_cohort_required": true, "next_comparison": "compare objective, calibration and threshold at fixed sensor pair", "status": "research_only", "worsened": ["missed_weak"]}
```
