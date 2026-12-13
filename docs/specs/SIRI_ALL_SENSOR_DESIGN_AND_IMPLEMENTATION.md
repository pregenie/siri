# SIRI · Learning from complete sensor data across systems

**Detailed design, implementation and verification · v1.2 · 12 December 2026**  
Prepared for SIRI development · Python 3.12 · Research implementation  
Base [pregenie/siri at 6ce1f80](https://github.com/pregenie/siri/tree/6ce1f80d51afb64af596ea38c54cbb0069ebc0cc)

**Decision.** Preserve every recorded sensor, including those with zero measured effect. Estimate each current condition from measurements that belong to the same event. Keep temporal history as a separate estimate with shared data lineage. Compare alternative ways of interpreting the sensors using independent training groups, and make the improvement process earn the right to change the deployed model.

This document includes the [complete patch](#appendix-a-complete-source-patch). The companion archive contains the same patch, both test datasets' derived predictions, runnable comparisons, a CSV example and checksums. No changes have been pushed to GitHub. No production model has been promoted.

[Results](#1-what-changed) · [Architecture](#2-system-boundaries) · [Mathematics](#3-learning-and-decision-rules) · [Self-improvement](#4-how-siri-tests-its-own-changes) · [Implementation](#5-code-changes) · [Install and reproduce](#6-install-and-reproduce) · [New datasets](#7-add-a-new-system) · [Failure analysis](#8-what-the-tests-reveal) · [Release](#9-acceptance-and-release)

## 1. What changed

**Keep every sensor. Learn its influence.** The complete set of recorded channels is part of the experiment contract. A measurement that currently makes no difference to the error count stays in the source, the input schema, the replay and the model. SIRI can later learn that the same measurement is useful in a different operating state, in combination with another signal or at a different time.

The previous experiment allowed the optimizer to choose sensors. This conflated two questions. How much can SIRI learn from the evidence available to it? How well could it work if that evidence changed? This implementation answers the first question. It supersedes the sensor-removal approach in the earlier prototype. The new test path never varies the set of required channels.

### Three distinct decisions

| Decision | Rule |
|---|---|
| What data does SIRI retain? | Preserve the original source without alteration under the owner's retention policy. Register source, channel, unit, timing, calibration and lineage. A bad reading receives a quality record |
| What may a test change? | It may vary a common temporal window, transformation, weighting rule or model. Every candidate receives the same measurements, owners, targets and evaluation partitions |
| What contribution earns credit? | Report the measured effect on independent decisions. A coefficient can be positive, negative or zero. An unchanged decision count does not imply a sensor has no information |

A raw signal, a derived feature and the resulting score are distinct records. A zero coefficient in one version is reversible. Deleting the source destroys evidence. This implementation preserves input archives by reading them without modification. It writes derived features and predictions separately. Source custody stays with the data owner.

### Tested results with every channel present

| Task and data | Fixed procedure | Automatic comparison | Decision |
|---|---:|---:|---|
| UCI 447, 2,205 hydraulic cycles, all 17 recorded channels | 0 classification errors | 15 false alarms when SIRI selected the timing margin | Retain the fixed procedure as the research baseline. Training covered too few independent conditions for promotion |
| UCI 240, 2,947 motion windows, all nine inertial series | 0 errors | 0 errors and lower probability loss | Equal classification count. Record the smaller loss separately |
| UCI 240, sitting versus standing, 1,023 of those windows | 140 errors | 128 errors with the selected grouping | Twelve fewer errors. Both models received 27 descriptors from the same nine series |

Every hydraulic cycle received one out-of-block prediction. The scorer used the complete recorded panel of 14 physical channels and three computed channels. Derived signals can share information with their parents, so 17 columns do not represent 17 independent witnesses. The phone task uses nine recorded inertial series, including derived body acceleration. Sitting and standing are a subset of the motion benchmark. Do not add the two sample counts together.

**What is established.** The measured classification counts, order checks and input preservation are reproducible on these archives. The hydraulic design was developed after inspecting this single rig. A stricter comparison holding out both a cooler setting and an accumulator setting produced 49 false alarms. Perfect performance on the simpler replay does not establish field reliability. SIRI did not autonomously discover the initial physical model.


## 2. System boundaries

An **episode** is the smallest observation unit for which a separate outcome can be checked. It can be one timestamped record, a machine load cycle, a movement window or a longer event. A **segment** is a comparable portion of the episode. A **group** identifies a source of dependence that must stay together when evaluating transfer, such as a person, machine, site or operating regime.

| Layer | Shared mechanism | What changes for a new system |
|---|---|---|
| Measurement contract | Identity, observation and availability times, source, units, calibration, validity and permitted use | Locations, channel identities, sampling rates, clock tolerances and physical meaning |
| Adapter | Convert measurements to a numeric tensor, validity mask and ordered feature names | How to identify events, align channels, identify operating modes and calculate features |
| Current-state estimator | Fit on earlier or independent labeled groups and score each episode individually | Binary target, eligible features and representative training data |
| Context | Partition by trusted source identity, session and continuous sequence | What qualifies as continuity and what invalidates it |
| Learning | Compare candidate representations on matched groups and log failed comparisons | Candidate families, error costs, system constraints and test population |
| Verification | Preserve predictions and score independently confirmed outcomes | Reference measurement, maturity delay, decision thresholds and release criteria |

The common learner accepts finite numeric features and two target classes. An adapter is required for raw signal formats. The present estimator cannot directly solve arbitrary regression, multiclass, free-text, unlabelled discovery or causal identification tasks. A model family can be replaced while preserving the evidence contract. Model coefficients, segment boundaries and units remain specific to the task.

### Information flow

```mermaid
flowchart TD
    A[Eligible observations] --> B[Bind and align]
    B --> C[Build episode segments]
    C --> D[Score current episode]
    B --> E{Trusted continuity?}
    E -->|Yes| F[Order each stream]
    F --> G[Reset at gaps]
    G --> H[Estimate context]
    E -->|No| I[Isolate episodes]
    I --> H
    D --> J[Record current decision]
    H --> K[Record contextual disagreement]
    J --> L[Compare with outcome]
    K --> L
    L --> M[Propose and test changes]
    M --> N{Fresh evidence sufficient?}
    N -->|No| O[Retain incumbent]
    N -->|Yes| P[Independent release review]
```

The first release is an offline research path. It implements the classifier, batch ordering, grouped comparisons and replay commands. The diagram also shows the intended connections to SIRI's existing outcome ledger and release controller. The new replay commands write research reports. They do not autonomously install weights, issue physical controls or write all live records to a production ledger.

### Ordering contract

1. Bind a cycle to a stream, session, globally unique cycle ID, verified payload digest and optional source counter. A receiving worker's processing order is never evidence of chronology.
2. Freeze only observations available by the decision cutoff. If the sender's counter is trustworthy, group by stream and session and sort by that counter. Start a new run at a missing counter, restart or identity change.
3. If order is unknown, use an independent decision for each observation. A shuffled batch can have valid source counters. A batch of unrelated events cannot gain chronology by sorting arbitrary IDs.
4. Treat exact retries as one observation. Reject conflicting payloads or likelihoods for the same slot. Restore results to caller order only after processing. Count canonical events once in the evaluation ledger.
5. Retain the issued decision. A late measurement can support a new version. Do not quietly change the previous cutoff, available inputs or scored result.

The batch interface is `order_cycles(refs)` and `filter_cycle_batch(model, inputs)`. Pass actual per-state likelihoods to the latter. A model posterior already incorporates a prior. Before treating it as evidence, justify any conversion and calibration. In the historical control only, I divided estimated class probabilities by their training prevalence, clipped the endpoints and used an approximate binary likelihood ratio.

## 3. Learning and decision rules

### Retaining neutral evidence

Let $D$ be the immutable source and $S$ its declared channel manifest. Every candidate $a$ is evaluated against that same manifest. Let $w_{af}$ be the fitted contribution of a feature and $z_{ijf}$ its standardized value.

$$
S_{a,\rm train}=S_{a,\rm test}=S,\qquad
c_{aijf}=w_{af}z_{ijf}.
$$

A contribution of zero is a valid outcome. There is no rule that every sensor must reduce the number of errors. A sensor can affect a probability without changing a classification. For example, a positive score changing from 0.60 to 0.85 crosses no 0.50 decision threshold. Its squared loss for an actual positive changes from 0.16 to 0.0225. Neither observation by itself establishes causation.

The test suite fits a model containing a constant channel with value 7, checks that the coefficient is zero, preserves the original values, confirms unchanged scores when the neutral value changes in a copy and rejects a prediction missing that channel. The generic entry point rejects a channel omitted even from both input files if the independently supplied manifest contains it.

| Observed situation | Treatment |
|---|---|
| Constant, weak or redundant measurement | Keep the raw series, feature, normalization statistics and weight. Mark unexplained constancy for separate quality review |
| Confirmed absence of a required input | Stop the strict replay and record the input failure. Do not quietly fit a smaller panel |
| Partial or corrupted reading | Preserve its source and quality status. A separate, predeclared missing-data policy must define how to score such episodes in deployment |
| Derived input shares an origin with another channel | Keep both while recording their ancestry. Do not count them as two independently confirming references |
| A time segment represents a different operating mode | Retain the entire source. Apply and log the same segment weighting to every channel in that episode |
| A new sensor is installed | Create a new version of the system manifest. Compare models on matched evidence within each version and preserve previous outcomes |

The manifest is independent of candidate performance. A program can verify identity, shape, feature order and source digests. A name alone cannot prove that a custom adapter used the correct physical sensor. Require a reviewed mapping from raw channel ID to each derived column. For untrusted plug-ins, add independent recomputation and source lineage verification.


### Independent evidence

A batch contains values $X$ with shape $N \times S \times F$, a boolean support mask $M$ with shape $N \times S$, and $F$ distinct ordered feature names including units. $N$ counts episodes, $S$ the padded segment count and $F$ the number of numeric features. Segments can be masked only using evidence available at inference. Each episode must have at least one eligible segment. The reference implementation rejects a batch with an empty episode, unsupported schema or nonfinite values. Quarantine failed episodes and preserve the denominator in a production service.

Fit the mean and standard deviation of each feature on eligible training segments only. Use scale 1 when the training standard deviation is below $10^{-12}$. For episode $i$, segment $j$, binary label $y_i$, normalized measurements $z_{ij}$ and coefficients $w,b$,

$$
z_{ijf}=\frac{X_{ijf}-\mu_f}{s_f},\qquad
p_{ij}=\sigma(b+w^\top z_{ij}),\qquad
p_i=\frac{\sum_j M_{ij}p_{ij}}{\sum_j M_{ij}}.
$$

The reference fit minimizes summed segment-level logistic loss with a unit L2 penalty on the slopes.

$$
\mathcal L=\sum_{i,j:M_{ij}=1}
[\log(1+\exp(b+w^\top z_{ij}))-y_i(b+w^\top z_{ij})]+\tfrac12\lVert w\rVert_2^2.
$$

The NumPy implementation solves a Newton update until the largest absolute step is below $10^{-9}$ or fails after 80 steps. A decision at $p_i\ge0.5$ is positive in these replays. The numerical output is a model score. Calibration on prospective data is required before making probability claims. Because each eligible training segment has unit weight, longer episodes can have greater influence. Test equal-episode weights when lengths differ materially. This estimator assumes a shared episode label is meaningful for each retained segment. For brief events, use segment labels or an independently evaluated pooling rule that can preserve isolated events.

### Separating history from evidence

For hidden state $s$ and a verified transition matrix $P$, the usual sequential estimate is

$$
b_t(s)\propto L_t(s)\sum_r b_{t-1}(r)P_{rs}.
$$

Start from the declared prior at the beginning of each continuous run. An untrusted singleton never inherits the preceding arrival's state. The new current-state score $p_i$ remains separately available. The hydraulic classifier does not allow a Markov prior to override that decision. The optional contextual filter is available to other callers. Existing direct calls to `IncrementalMarkovFilter` retain their prior behavior. Migrate batched callers explicitly.

**Historical diagnosis, excluded from the current benchmark.** Cycles 344, 477 and 610 carried leakage scores of 0.96875. Filtering reduced them to 0.3071, 0.3195 and 0.4746. Each was a first severe cycle after a run without leakage. A high persistence estimate penalized the transition. The provisional threshold override repaired these cases. It still depended on sequence order whenever the score fell inside its middle band. In the revised design the controller can flag disagreement without letting persistence erase a current observation.

### Costs and completeness

Keep probability loss, action costs and coverage distinct. Use Brier loss for binary score quality and record each class of decision error.

$$
R=\frac{c_f FP + c_w FN_w + c_s FN_s + c_u U + C_{\rm sensors}+C_{\rm delay}+C_{\rm compute}}{N}.
$$

The old replay uses SIRI's illustrative penalties of 2 per false alarm, 5 per missed weak event, 50 per missed severe event and 1 per abstention. Acquisition, compute and delay costs were set to zero because the recordings do not supply those prices. They must be measured for a deployment. Keep severe-error constraints independent of the average. A policy cannot improve its apparent accuracy by omitting unresolved cases.

## 4. How SIRI tests its own changes

The automatic comparison in `select_representation` accepts candidate batches, binary training labels, group IDs and a frozen ordered feature manifest. It rejects a reduced panel before ranking candidates. Every candidate must cover the same episodes in exactly the same order. The caller must align and verify episode IDs before constructing those arrays. The function checks shapes and masks, not semantic ID equality.

For candidate $a$, let $G$ contain only training groups. For each group $g$, refit using all other groups, then predict $g$. The research criterion weights every held-out group equally.

$$
J(a)=\frac{1}{|G|}\sum_{g\in G}\frac{1}{n_g}\sum_{i\in g}(p_i^{a,-g}-y_i)^2.
$$

The smallest value wins the development comparison. Ties use the candidate name. The winner is refitted on the full training partition. The test group is scored only afterward. Keep any historical transform, such as a sensor calibrator, inside its training split. If a task requires chronological forecasting, replace this exchangeable-group split with forward replay and an appropriate time gap.

**Support rule added after the failed comparison.** With two groups, each inner fit sees only one setting. The function still exposes descriptive scores and the fitted research candidate for diagnosis. Its status is `insufficient_group_diversity` and `candidate_for_replication()` refuses handoff. With three or more training groups, the status is `research_only`. Three is a structural minimum for this comparison to train on at least two groups per fold. It does not guarantee independence, sample size, representativeness or safety. The check is an API convention. Production release logic must enforce it independently.

### Learning from a failed selection

The next researcher should store the training groups, proposed transformation, paired costs, performance by regime, subgroup coverage, marginal resource cost, failed checks and reason for retention. Never turn a proposed cause into an observed label.

| Failure pattern | Investigation to schedule |
|---|---|
| Arrival shuffle changes an independent score | Inspect hidden state, cross-episode normalization, mutable buffers, row-order features, duplicate handling and batch transforms |
| The same model performs well only on common regimes | Collect more independent regimes and check conditioning variables while retaining all inputs |
| Accuracy improves while severe misses rise | Compare calibration and decisions under fixed severe-error limits |
| A model fails when a channel shifts | Check clocks, reference uncertainty, calibration and drift. Test missing and perturbed channels independently |
| Historical context contradicts strong current evidence | Preserve both scores, look for a transition and measure the cost of applying context |
| Two explanations predict identical readings | Retain the ambiguity and request independent evidence that changes the decision |

A second improvement loop can learn which search method to try. Give two research strategies the same starting model, independent tasks, observation permissions and resource budget. Compare the models they return on further, untouched cases and charge for all unsuccessful searches. This is the test for improvement of the researcher. It remains a proposed experiment.

## 5. Code changes

The base [outcome-audit command](https://github.com/pregenie/siri/blob/6ce1f80d51afb64af596ea38c54cbb0069ebc0cc/src/siri/cli.py#L2925) and [T29 test](https://github.com/pregenie/siri/blob/6ce1f80d51afb64af596ea38c54cbb0069ebc0cc/tests/test_learning_from_outcomes_t26_to_t30.py#L190) run a diagnostic against predefined numbers. Keep that test for compatibility. Its pass status verifies handling of a fixture. The new commands calculate results directly from measurements. The patch changes nine files using NumPy and existing dependencies.

| Path relative to repository root | Change |
|---|---|
| `src/siri/observations/episodes.py` | Generic batch schema, frozen feature check, training-only standardization, logistic fit, independent scoring, grouped candidate comparison and support status |
| `src/siri/observations/cycle_order.py` | Trusted sequencing, reset on discontinuities, duplicate handling, contextual filter and restoration of caller order |
| `src/siri/observations/hydraulic.py` | Complete 17-channel manifest, common phase weights and measurement summary |
| `src/siri/eval/hydraulic.py` | Archive verification, full-panel loading, three held-out conditions, perturbation tests and per-cycle artifacts |
| `src/siri/eval/activity_replay.py` | Nine time series, 27 descriptors, disjoint participant checks, movement and posture evaluations |
| `src/siri/eval/episode_csv.py` | Generic file adapter and a separate required manifest, split integrity and input digests |
| `src/siri/cli.py` | Add `episode-replay` and `hydraulic-replay` and clarify the original fixture command |
| `tests/test_cycle_order.py` and `tests/test_episodes.py` | Twelve additional tests including neutral sensors, absent channels, conflicting retries, schema changes, grouped comparisons and shuffles |

### Integration with the live SIRI architecture

The code below illustrates a proposed service interface. See Appendix A for executable files. Integrate in observation-only mode first. Use the existing artifact and owner-permission system, including the original signal-block records.

| Record to add or extend | Minimum fields | Integrity rule |
|---|---|---|
| `SensorManifest` | System and instance IDs, configuration validity, all channel IDs, units, calibration, clock bounds, parent channels, sampling, raw content hashes and authorization scope | Immutable version before experiments start. The candidate cannot edit the manifest |
| `EpisodeManifest` | Event ID, group, source session, verified sequence if any, start, end, evidence cutoff, ordered input IDs, masks and quality records | Preserve original inputs. Separate event time from receipt time |
| `FeatureVersion` | Adapter digest, complete source-to-feature mapping, segment boundaries, weights, transform parameters and training split hash | Each required channel must have a verified processing path. No label or future dependency |
| `DecisionVersion` | Evidence and model digests, current score, separate context score, decision, applicable action threshold and uncertainty | Commit before revealing the outcome. Preserve revisions and conflicts |
| `ReferenceVersion` | Target identity, observation and reveal times, independent method, units, uncertainty, status, correction link | A later result must match the actual target, time and quantity |
| `TrialReport` | Candidate set, reference policy, development and outer group IDs, paired gains and failures, resource cost, coverage, release decision | Authorize release with a separate evaluator. Archive failures and prevent reuse of exposed cohorts for new confirmation |

The new offline CSV and JSON files are evidence for development. They do not implement signed distributed consensus, durable retention, automatic model installation or autonomous field intervention. The existing `TemporalClaimLedger`, `OutcomeLearningLoop` and temporal release module are the connection points. The old observation-acquisition function may be used to prioritize **additional** evidence. Do not connect it to a step that filters the frozen test inputs.

## 6. Install and reproduce

### Fresh checkout

Use Python 3.12 with Git and uv. Extract `SIRI_All_Sensor_Implementation.zip`. The commands below start in its extracted root, next to `SIRI_All_Sensor.patch`. Use a clean branch for this replay. For a repository that has moved forward, review differences and run the patch check before applying changes.

```sh
git clone https://github.com/pregenie/siri.git siri
git -C siri switch -c episode-replay 6ce1f80d51afb64af596ea38c54cbb0069ebc0cc
git -C siri apply --check ../SIRI_All_Sensor.patch
git -C siri apply ../SIRI_All_Sensor.patch
cd siri
uv sync --frozen --extra dev --python 3.12
uv pip install numpy==2.3.5 socksio==1.0.0
.venv/bin/ruff check src tests
.venv/bin/mypy --strict src/siri tests/test_cycle_order.py tests/test_episodes.py
.venv/bin/python -m pytest -q -o addopts=
cd ..
```

The version pin reproduces the numerical environment used for these runs. The extra `socksio` package was needed by an unrelated HTTP client test in the proxy-enabled environment. Neither installation changes the repository dependency files. The patch was applied to a fresh copy of the exact base and all nine files matched the tested versions byte for byte.

### Download the unmodified sources and run

```sh
curl --fail --location 'https://archive.ics.uci.edu/static/public/447/condition+monitoring+of+hydraulic+systems.zip' --output hydraulic.zip
curl --fail --location 'https://archive.ics.uci.edu/static/public/240/human+activity+recognition+using+smartphones.zip' --output har.zip
bash run_all.sh ./siri ./hydraulic.zip ./har.zip ./my-results
```

`run_all.sh` requires a new results directory. It runs the CSV example, both dataset adapters, 100 permutations, the grouped selector, a stricter holdout, per-cycle scoring and checks of the source hashes. The two original UCI archives remain separate from the implementation package. Keep the downloaded ZIPs intact. A changed archive fails the digest check and needs its own review and version.

| Source | Expected SHA-256 |
|---|---|
| Hydraulic archive | `24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2` |
| Smartphone archive | `c00b803081a5c797cd5e4b83700a9810b38d53d9d84e01917e090e1fdbc81031` |
| Git patch | `e321abbfb9404e6b41dfa309e19f539e013781d79d43db84517792b5d94232f2` |

To run just the hydraulic benchmark from the extracted root, use the following command.

```sh
siri/.venv/bin/siri observe hydraulic-replay hydraulic.zip --out my-hydraulic --shuffles 100
```

### What the package contains

| File or path | Purpose |
|---|---|
| `SIRI_All_Sensor.patch` | Cleanly applicable source diff, including the new tests |
| `run_all.sh` and `checks.py` | Complete runner and additional comparisons. The source for both is embedded in Appendix B |
| `example/` | Minimal synthetic train/test files and a manifest for the CSV command |
| `outputs/hydraulic/` | Every prediction and true leakage code, full derived feature table and stage weights, normalization, fitted coefficients and stress tests |
| `outputs/activity/` | Per-window movement scores, eligible posture outcomes, subject split, coefficients, feature list and error counts |
| `outputs/checks/` | Candidate scores by evaluation group, common-panel timing choices, single-episode checks and joint holdout predictions |
| `outputs/example/` | Expected synthetic test output |
| `SHA256SUMS` | File integrity manifest for the extracted package |

## 7. Add a new system

### A working CSV contract

Use a stable episode ID, an independent group ID, a unique segment ID within the episode, a binary label, a common support flag and every declared numeric value. The first five columns carry metadata. Only the remaining columns enter the estimator. The label is required by this offline evaluation command. The prediction API itself requires no label.

```json
["power_W", "vibration_mm_s"]
```

The manifest is separate from both CSVs. It must come from the system's registered sensor inventory. Generating it automatically from whichever columns happen to be in the test file would defeat the check. The following records are synthetic.

```csv
episode_id,group_id,segment_id,label,supported,power_W,vibration_mm_s
g,rig4,s1,0,1,25,0.6
g,rig4,s2,0,0,0,0
h,rig4,s1,1,1,42,1.5
h,rig4,s2,1,1,41,1.4
```

In the second row, `supported=0` marks a padding segment in the example. It does not mean either instrument recorded a physical zero. The mask operates across the entire segment and cannot suppress an individual sensor. A valid reading of zero is represented by a numeric zero with `supported=1`. Preserve actual measurements and explicit quality reasons in the source record. Do not replace missing readings with zero to make a test run.

```sh
siri/.venv/bin/siri observe episode-replay example/train.csv example/test.csv --manifest example/channels.json --out my-example
```

The loader rejects malformed rows, mismatched headers, conflicting labels, duplicated segments, overlapping episode IDs and shared train/test groups. It sorts by ID for deterministic reconstruction, without treating ID order as physical time. Common fields must be numeric, finite and in agreed units. Interpret the stored intercept and weights in the order of the declared features.

### Adapter checklist

1. Define what counts as one prediction, when it is issued, the independently observable target, the relevant population and allowed action set. Specify the expected cost of false alarms, misses, uncertainty and delay.
2. Inventory all instruments and derived channels. Bind each to the correct part, location, method and source. Identify known shared dependencies, transport delays and calibration limits.
3. Preserve original observations and their source digests. Keep raw values, resampled values, predictions and target references in distinct namespaces.
4. Build aligned, finite numeric values. Use a shared support mask for comparable time segments. Include a unit and source mapping for every feature. If the task is a forecast, ensure every feature was available by the decision cutoff.
5. Separate groups before generating overlapping windows. For continuous time, train on earlier intervals and purge windows crossing the boundary. Keep a separate final evaluation for the trained estimator and its selector.
6. Freeze the channel and feature manifest. Compare legal transformations on the same rows, reference labels and budget. Fit normalization separately in every training split.
7. Verify order independence on intact episodes and test duplicates, missing measurements, shifted time stamps, true transitions, multiple faults, constant sensors and source drift.
8. Add a domain-specific reference procedure. A confirmed event can train an event classifier. A proposed cause needs independent evidence for that causal link.

### Interface used by a researcher

```python
import numpy as np
from siri.observations.episodes import EpisodeBatch, EpisodeClassifier

required = ("power_W", "vibration_mm_s")
values = np.array([[[22., 0.5]], [[43., 1.6]], [[24., 0.6]], [[46., 1.5]]])
training = EpisodeBatch(values, np.ones((4, 1), dtype=bool), required)
model = EpisodeClassifier.fit(
    training, np.array([0, 1, 0, 1], dtype=np.int64), required_features=required
)
incoming = EpisodeBatch(
    np.array([[[42., 1.5], [41., 1.4]]]), np.ones((1, 2), dtype=bool), required
)
score = float(model.predict(incoming)[0])
print(score, score >= 0.5)
```

This tiny fixture checks the API. Its data cannot establish performance. A production implementation should store the exact manifest, feature calculation version, normalization, model coefficients, fitted population and calibration evidence together.

## 8. What the tests reveal

### UCI hydraulic condition monitoring

The immutable archive contains 2,205 recorded 60-second cycles with varying component conditions. The input files are aligned by cycle. Every fitted model receives the following channels.

| Channel IDs | Source quantity | Samples per second |
|---|---|---:|
| PS1–PS6 | Pressure, bar | 100 |
| EPS1 | Motor power, W | 100 |
| FS1–FS2 | Flow, L/min | 10 |
| TS1–TS4 | Temperature, °C | 1 |
| VS1 | Vibration, mm/s | 1 |
| CE, CP, SE | Computed cooling efficiency, cooling power and efficiency factor | 1 |

The separate profile supplies leakage codes 0, 1 and 2. Code 0 is negative, 1 and 2 positive. Other profile fields identify evaluation groups. No profile column, cycle ID or row number is a predictive feature. The virtual channels are included because they are recorded measurement products. Their independent live availability and derivation must be verified before deployment.

The adapter averages each channel within seconds. It divides the cycle into six 10-second stages. In each stage, use seconds with offsets 2 through 8 inclusive. The first stage supplies a reference pressure. A stage with positive PS1 below 95% of that reference is treated as a comparable loaded stage. All qualifying stages receive equal weight. For each of the 17 channels the adapter uses exactly those same weights. This hand-designed rule is specific to this test program. Other systems require a justified rule for comparable segments. Original readings, including all other time intervals, remain in the archive.

| Held-out block | Cycle IDs | Cooler condition | Cycles | Fixed errors | Brier loss |
|---|---|---:|---:|---:|---:|
| A | 1–732 | 3% | 732 | 0 | 0.000090 |
| B | 733–1,464 | 20% | 732 | 0 | 0.001082 |
| C | 1,465–2,205 | 100% | 741 | 0 | 0.026628 |
| All held-out predictions | One per cycle | Three settings | 2,205 | 0 | 0.009337 |

Only block C follows the original chronological training direction. Blocks A and B measure out-of-condition transfer and train partly on later cycles. All are historical. There were 1,221 negative, 492 weak and 492 severe cycles. Repeated cycles from one rig are correlated. Do not treat the counts as 2,205 independent machine failures.

### Stress and negative controls

The following tests keep the entire schema intact. Stress operations change copies of measurements only. Virtual channels stay as recorded, so the drift tests simulate inconsistency in one stream. They do not simulate a complete physical change affecting every related channel.

| Verification | Measured outcome |
|---|---|
| Reorder complete aligned cycles before feature extraction, 100 seeds per block | All scores identical after restoration to original IDs |
| Score the 2,205 cycles individually | All scores identical to batch results |
| Permute training labels before fitting | 1,053 errors. The measurements and their labels need the correct pairing |
| Withhold both the test cooler setting and the test accumulator setting from training, 12 combinations | 49 false alarms, zero misses, 2,205 scored |
| Add or subtract 1°C on TS1 | Zero classification changes. Probability losses changed |
| Move FS1 one second earlier, holding the last endpoint | 47 false alarms |
| Move FS1 one second later, holding the first endpoint | Zero errors |
| Reduce FS1 by 1% | 205 false alarms |
| Increase FS1 by 1% | Zero errors |

**Highest priority for improvement.** Test clock alignment and gain calibration before enlarging the model. Estimate drift against independent reference measurements under known operating states. Preserve the original series and version any corrected view. Never automatically normalize a real, unverified fault back into the normal range. Verify both false alarms and missed faults on fresh, independently calibrated equipment.

### Learning how much history to use

The full-panel selector compared stage offsets 1–9, 2–8 and 3–7 inclusive, using a common interval across all channels. It selected the first option for A, the second for B and the third for C. A produced 15 false alarms and B and C produced zero errors. Each inner training comparison had only one cooler condition. All three selections are diagnostic and flagged `insufficient_group_diversity`.

The historical pressure and flow override generated 123 errors. Its sensor inputs, model and aggregation differed from the new design. These are separate historical benchmarks. The change in count cannot isolate the effect of the ordering fix. The direct ordering test compares the same current model against identical episodes in many sequences.

### UCI smartphone activity

All three axes of total acceleration, body acceleration and body angular velocity are present. Each of the nine series supplies a mean, standard deviation and root-mean-square first difference over four contiguous 32-sample segments. The three statistics per series produce 27 features. The archive contains 128 samples per window and 50% overlap. The official split has 21 training participants and nine test participants. No participant appears in both sets.

The selector compares pooling the same features into one, two or four segments. Training uses participant-level leave-one-out validation. The automatic choice was two segments for both tasks. The movement target combines walking, ascending stairs and descending stairs versus sitting, standing and lying. The posture target is restricted to sitting versus standing, with sitting positive.

| Task | Fixed errors | Selected errors | Selected false positives | Selected misses | Selected Brier loss |
|---|---:|---:|---:|---:|---:|
| Movement, 2,947 windows | 0 | 0 | 0 | 0 | 0.000128 |
| Posture, 1,023 windows | 140 | 128 | 30 | 98 | 0.081430 |

Posture accuracy improved from 86.31% to 87.49%. The 100-shuffle check was run on the fixed models for both tasks. The selected policy remains a research result. These tests evaluate motion classification and do not validate clinical inference.

## 9. Acceptance and release

### Engineering checks completed

The final patch applied to the pinned base and reproduced all nine changed files. The repository test run reported **200 passed**, with one unrelated FastAPI TestClient deprecation warning. Ruff passed for the source and test trees. Strict mypy passed for the SIRI source tree and the two new test modules. All checks ran under Python 3.12.16. The complete standalone runner also executed successfully. Repeated runs preserved every classification. In independent phone runs the maximum floating-point difference was approximately $1.1\times10^{-15}$. Within-run permutation checks required exact equality.

| Invariant | Implementation evidence | Release requirement |
|---|---|---|
| Sensor availability is independent of usefulness | A constant channel remains in the fit and receives zero weight. An omitted, reordered or extra column fails contract validation | Compare original source manifests and content hashes before and after every trial |
| Order does not affect independent scores | Intact cycle and window permutations plus single-cycle replay | Require zero per-ID decision changes on new domains and verify the numerical tolerance |
| Temporal memory has a physical basis | Batch tests cover trusted ordering, unknown sequence, gaps, stream boundaries, retries and conflicts | Require authentic source identity and sequence evidence, a bounded late-arrival policy and restart tests |
| Every target counts | The primary hydraulic replay scores all 2,205 cycles with one evaluation fold per cycle | Log invalid, missing and unresolved targets separately. Reject silent exclusions |
| Apparent gains survive a change in conditions | The joint holdout exposed 49 errors after a clean single-factor score | Require fresh systems and preregistered critical strata before any promotion |
| The research process can reject itself | The two-group hydraulic choice is flagged and cannot use the normal replication handoff | Independent evaluator verifies cross-system support, costs, critical errors and the frozen objective |

### Deployment sequence

1. **Record only.** Run the new path beside the existing estimator on authorized data. Keep the older system available for comparison. Never substitute arrival order for a physical transition.
2. **Test the adapter.** Verify identity, time alignment, calibration and availability for all channels, including derived channels. Pin the input contract separately from the model. A strict validation error stops the trial. Add an explicit missing-data capability before attempting operation with unavailable sensors.
3. **Run paired trials.** Choose an independent unit, decision threshold, minimum gain, critical-error limits, costs and review horizon before collecting final labels. Evaluate candidate and incumbent on the same targets. Estimate uncertainty over independent groups or episodes. Replicated calculations do not create independent observations.
4. **Distribute permitted work.** Keep raw recordings local when required. Send eligible training groups, feature versions and test assignments to authorized workers. Partition by fold, candidate, stress scenario and seed. Verify each result by its job digest. Aggregate disjoint counts and probability-loss sums, and retain group-level results for uncertainty. Deduplicate retries. A second worker may reproduce a calculation without adding a second outcome.
5. **Release only after confirmation.** An independent SIRI evaluator should check the complete input manifest, data permissions, no leakage, acceptable coverage, observed gain, uncertainty, failure subgroups and resource costs. The research candidate cannot change its own acceptance criteria. Existing live release logic is outside this patch.
6. **Rollback.** Persist the model, adapter, source contract and scorer together. Restore the previous accepted combination on integrity failure, unacceptable critical errors, calibration loss or broken required capabilities. Preserve the failed predictions for analysis and recompute affected evaluations under a new version.

### Evidence still required

The next meaningful test uses newly collected data from other machines, substantially different load sequences and independent reference instrumentation. Test unknown order, out-of-order delivery with reliable timestamps, onset of faults without a preceding severe event, correlated channel drift and simultaneous faults. A separate trial should measure whether the learner selects better research strategies with an equal compute budget. Verified conclusions about a failure chain require identified physical comparisons or independent evidence for its individual links.

### Data provenance

- N. Helwig, E. Pignanelli and A. Schütze. [Condition monitoring of hydraulic systems](https://doi.org/10.24432/C5CW21), UCI Machine Learning Repository. [Dataset description and signal definitions](https://archive.ics.uci.edu/dataset/447/condition+monitoring+of+hydraulic+systems). The replay aligns all supplied channels, computes new summaries and derives a binary internal leakage target.
- J. Reyes-Ortiz et al. [Human Activity Recognition Using Smartphones](https://doi.org/10.24432/C54S4K), UCI Machine Learning Repository. [Dataset description and participant partition](https://archive.ics.uci.edu/dataset/240/human+activity+recognition+using+smartphones). The replay derives two binary outcomes and per-axis summaries from all nine inertial time series.
- Both sources carry [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). This work provides derived scores, statistics and checks. The original archives remain available from UCI. Model behavior and error counts are results of these replays.
- [SIRI source at the tested base](https://github.com/pregenie/siri/tree/6ce1f80d51afb64af596ea38c54cbb0069ebc0cc) and [Learning from Outcomes v1.1](https://github.com/pregenie/siri/blob/6ce1f80d51afb64af596ea38c54cbb0069ebc0cc/docs/specs/SIRI_LEARNING_FROM_OUTCOMES_V1_1.md). The complete-panel rule here supersedes sensor subset selection for these tests.

## Appendix A. Complete source patch

Use `SIRI_All_Sensor.patch` from the package for direct application. The exact diff is reproduced below for line-by-line review. Apply it once against the specified base. Appendix B supplies the comparison runner and sample CSV files external to the repository.

```diff
diff --git a/src/siri/cli.py b/src/siri/cli.py
index 272319f0b9a58ac4818fb25f64d6a53a85c83f5f..e4c1a5a2ca8e7b2f431b8ec2f3c52df11cbc3fa4 100644
--- a/src/siri/cli.py
+++ b/src/siri/cli.py
@@ -2922,9 +2922,42 @@ def release_reproduce_bundle(
         )
 
 
+@observe_app.command("episode-replay")
+def observe_episode_replay(
+    train: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
+    test: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
+    manifest: Annotated[Path, typer.Option(exists=True, dir_okay=False, readable=True)],
+    out: Annotated[Path, typer.Option(help="Directory for episodes.csv and summary.json.")],
+) -> None:
+    """Fit a binary model and score independent numeric episodes from two CSV files."""
+    from siri.eval.episode_csv import run_episode_csv
+
+    try:
+        result = run_episode_csv(train, test, out, manifest)
+    except (OSError, ValueError) as e:
+        raise typer.BadParameter(str(e)) from e
+    console.print_json(data=result)
+
+
+@observe_app.command("hydraulic-replay")
+def observe_hydraulic_replay(
+    archive: Annotated[Path, typer.Argument(exists=True, dir_okay=False, readable=True)],
+    out: Annotated[Path, typer.Option(help="Directory for cycles.csv and summary.json.")],
+    shuffles: Annotated[int, typer.Option(min=1, max=1000)] = 100,
+) -> None:
+    """Score the original UCI 447 ZIP on three cooler blocks and shuffled raw cycles."""
+    from siri.eval.hydraulic import run_hydraulic_replay
+
+    try:
+        result = run_hydraulic_replay(archive, out, shuffles)
+    except (OSError, ValueError) as e:
+        raise typer.BadParameter(str(e)) from e
+    console.print_json(data={"status": result["status"], "pooled": result["pooled"]})
+
+
 @observe_app.command("outcome-audit")
 def observe_outcome_audit() -> None:
-    """Verify v1.1 Learning-from-Outcomes (T26-T30): binding, mediators, ablation & cohort guard."""
+    """Check fixed outcome fixtures. Use hydraulic-replay for raw UCI measurements."""
     from siri.observations.system_model import (
         BoundMeasurementRecord,
         CoupledMeasurementInput,
diff --git a/src/siri/eval/activity_replay.py b/src/siri/eval/activity_replay.py
new file mode 100644
index 0000000000000000000000000000000000000000..a9a9040320decfa0a7d6c5e67810170ac9444f3b
--- /dev/null
+++ b/src/siri/eval/activity_replay.py
@@ -0,0 +1,179 @@
+"""Transfer the episode classifier to all nine UCI HAR channels.
+
+The official train/test partition separates people. The two binary tasks are movement
+versus stationary and sitting versus standing. Adjacent windows overlap.
+"""
+
+from __future__ import annotations
+
+import argparse
+import csv
+import hashlib
+import io
+import json
+from pathlib import Path
+from zipfile import ZipFile
+
+import numpy as np
+from numpy.typing import NDArray
+
+from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
+
+ARCHIVE = "c00b803081a5c797cd5e4b83700a9810b38d53d9d84e01917e090e1fdbc81031"
+FloatArray = NDArray[np.float64]
+IntArray = NDArray[np.int64]
+CHANNELS = tuple(
+    f"{sig}_{axis}" for sig in ("total_acc", "body_acc", "body_gyro") for axis in "xyz"
+)
+FEATURES = tuple(
+    f"{name}_{stat}_{'rad_s' if name.startswith('body_gyro') else 'g'}"
+    for name in CHANNELS
+    for stat in ("mean", "std", "diff_rms")
+)
+
+
+def _load(z: ZipFile, split: str) -> tuple[FloatArray, IntArray, IntArray]:
+    def read(stem: str) -> FloatArray:
+        with z.open(f"UCI HAR Dataset/{split}/{stem}_{split}.txt") as f:
+            return np.asarray(np.loadtxt(f), dtype=np.float64)
+
+    xyz = np.stack([read(f"Inertial Signals/{name}") for name in CHANNELS], axis=-1)
+    labels = read("y").astype(np.int64)
+    subjects = read("subject").astype(np.int64)
+    if (
+        xyz.shape != (len(labels), 128, len(CHANNELS))
+        or labels.shape != subjects.shape
+        or not np.isfinite(xyz).all()
+        or not np.isin(labels, np.arange(1, 7)).all()
+    ):
+        raise ValueError("Invalid inertial windows or activity labels.")
+    return xyz, labels, subjects
+
+
+def activity_episodes(xyz: FloatArray) -> EpisodeBatch:
+    """Use every axis independently in four contiguous 32-sample segments."""
+    if xyz.shape[1:] != (128, len(CHANNELS)) or not np.isfinite(xyz).all():
+        raise ValueError("Expected complete finite windows from all nine inertial channels.")
+    a = xyz.reshape(len(xyz), 4, 32, len(CHANNELS))
+    rms = np.sqrt(np.mean(np.diff(a, axis=2) ** 2, axis=2))
+    values = np.stack((a.mean(axis=2), a.std(axis=2), rms), axis=3)
+    return EpisodeBatch(
+        values.reshape(len(xyz), 4, len(FEATURES)), np.ones((len(xyz), 4), dtype=np.bool_), FEATURES
+    )
+
+
+def _metrics(labels: IntArray, p: FloatArray) -> dict[str, float | int]:
+    if p.shape != labels.shape or not np.all((p >= 0) & (p <= 1)):
+        raise ValueError("Incomplete or invalid prediction vector.")
+    y, pred = labels > 0, p >= 0.5
+    return {
+        "cycles": len(y),
+        "positive": int(y.sum()),
+        "negative": int((~y).sum()),
+        "tp": int((y & pred).sum()),
+        "tn": int((~y & ~pred).sum()),
+        "fp": int((~y & pred).sum()),
+        "fn": int((y & ~pred).sum()),
+        "errors": int((y != pred).sum()),
+        "accuracy": float((y == pred).mean()),
+        "brier": float(np.mean((y - p) ** 2)),
+    }
+
+
+def run_activity_replay(source: Path, out: Path, shuffles: int = 100) -> dict[str, object]:
+    """Fit on the official training participants, then test shuffled raw windows."""
+    if not 1 <= shuffles <= 1000:
+        raise ValueError("shuffles must be in [1,1000].")
+    with source.open("rb") as f:
+        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVE:
+            raise ValueError("Expected the original UCI HAR archive. Digest mismatch.")
+        with ZipFile(f) as outer, ZipFile(io.BytesIO(outer.read("UCI HAR Dataset.zip"))) as z:
+            train, labels, train_people = _load(z, "train")
+            test, ref, test_people = _load(z, "test")
+    if np.intersect1d(train_people, test_people).size:
+        raise ValueError("Train and test subjects must be disjoint.")
+    training = activity_episodes(train)
+    posture_idx = np.flatnonzero(np.isin(labels, [4, 5]))
+    posture_test = np.isin(ref, [4, 5])
+    movement = EpisodeClassifier.fit(
+        training, (labels <= 3).astype(np.int64), required_features=FEATURES
+    )
+    posture = EpisodeClassifier.fit(
+        training.take(posture_idx),
+        (labels[posture_idx] == 4).astype(np.int64),
+        required_features=FEATURES,
+    )
+
+    # Compute scores before applying the ground-truth restriction for the binary posture task.
+    def score(raw: FloatArray) -> FloatArray:
+        episodes = activity_episodes(raw)
+        return np.column_stack((movement.predict(episodes), posture.predict(episodes)))
+
+    all_scores = score(test)
+    for seed in range(2026, 2026 + shuffles):
+        order = np.random.default_rng(seed).permutation(len(test))
+        restored = score(test[order])[np.argsort(order)]
+        if not np.array_equal(all_scores, restored):
+            raise RuntimeError(f"Scores changed under shuffle {seed}.")
+    p, s = all_scores.T
+    summary: dict[str, object] = {
+        "archive_sha256": ARCHIVE,
+        "status": "retrospective_research_only",
+        "channels": CHANNELS,
+        "features": FEATURES,
+        "fits": {
+            name: {
+                "center": m.center.tolist(),
+                "scale": m.scale.tolist(),
+                "intercept_then_weights": m.weights.tolist(),
+            }
+            for name, m in (("movement", movement), ("posture", posture))
+        },
+        "train_subjects": np.unique(train_people).tolist(),
+        "evaluation_subjects": np.unique(test_people).tolist(),
+        "train_cycles": len(labels),
+        "evaluation_cycles": len(ref),
+        "identical_raw_shuffles": shuffles,
+        "target": "walking or stairs versus sitting, standing or lying",
+        "pooled": _metrics((ref <= 3).astype(np.int64), p),
+        "sitting_vs_standing": {
+            "target": "sitting (positive) versus standing (negative), activities 4 and 5 only",
+            "train_cycles": len(posture_idx),
+            "evaluation_cycles": int(posture_test.sum()),
+            "pooled": _metrics((ref[posture_test] == 4).astype(np.int64), s[posture_test]),
+        },
+    }
+    out.mkdir(exist_ok=True, parents=True)
+    with (out / "cycles.csv").open("w", encoding="utf-8", newline="") as fp:
+        writer = csv.writer(fp)
+        writer.writerow(
+            [
+                "window",
+                "subject",
+                "activity_code",
+                "moving",
+                "score",
+                "predicted_moving",
+                "sitting",
+                "sitting_score",
+                "predicted_sitting",
+            ]
+        )
+        for i in range(len(ref)):
+            extra = [int(ref[i] == 4), s[i], int(s[i] >= 0.5)] if posture_test[i] else ["", "", ""]
+            writer.writerow(
+                [i + 1, test_people[i], ref[i], int(ref[i] <= 3), p[i], int(p[i] >= 0.5), *extra]
+            )
+    (out / "summary.json").write_text(
+        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
+    )
+    return summary
+
+
+if __name__ == "__main__":
+    parser = argparse.ArgumentParser(description=__doc__)
+    parser.add_argument("source", type=Path)
+    parser.add_argument("out", type=Path)
+    parser.add_argument("--shuffles", type=int, default=100)
+    args = parser.parse_args()
+    print(json.dumps(run_activity_replay(args.source, args.out, args.shuffles), indent=2))
diff --git a/src/siri/eval/episode_csv.py b/src/siri/eval/episode_csv.py
new file mode 100644
index 0000000000000000000000000000000000000000..a06a73a809cf723db64e893bee4bc26c8829d467
--- /dev/null
+++ b/src/siri/eval/episode_csv.py
@@ -0,0 +1,100 @@
+"""Replay binary outcomes with one or more measured segments per named episode."""
+
+from __future__ import annotations
+
+import csv
+import hashlib
+import json
+from pathlib import Path
+
+import numpy as np
+from numpy.typing import NDArray
+
+from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
+
+HEADER = ("episode_id", "group_id", "segment_id", "label", "supported")
+
+
+def _load_csv(path: Path) -> tuple[EpisodeBatch, list[str], set[str], NDArray[np.int64]]:
+    segments: dict[str, dict[str, tuple[bool, list[float]]]] = {}
+    meta: dict[str, tuple[str, int]] = {}
+    with path.open(newline="", encoding="utf-8-sig") as fp:
+        rows = csv.reader(fp)
+        header = tuple(x.strip() for x in next(rows, []))
+        if header[:5] != HEADER or len(header) < 6 or len(header) != len(set(header)):
+            raise ValueError(f"Expected {HEADER} followed by distinct named numeric features.")
+        for index, values in enumerate(rows, 2):
+            if len(values) != len(header):
+                raise ValueError(f"Invalid number of fields at row {index}.")
+            episode, group, part, label, valid = (x.strip() for x in values[:5])
+            if (
+                not (episode and group and part)
+                or label not in ("0", "1")
+                or valid not in ("0", "1")
+            ):
+                raise ValueError(f"Missing identifier or invalid binary field at row {index}.")
+            if meta.setdefault(episode, (group, int(label))) != (group, int(label)):
+                raise ValueError(f"Conflicting group or label for episode {episode}.")
+            bucket = segments.setdefault(episode, {})
+            if part in bucket:
+                raise ValueError(f"Duplicate segment {part} for episode {episode}.")
+            bucket[part] = (valid == "1", [float(v) for v in values[5:]])
+    if not segments:
+        raise ValueError("Empty episode file.")
+    ids = sorted(segments)
+    count = max(len(v) for v in segments.values())
+    x = np.zeros((len(ids), count, len(header) - 5))
+    mask = np.zeros((len(ids), count), dtype=bool)
+    for i, name in enumerate(ids):
+        for j, k in enumerate(sorted(segments[name])):
+            mask[i, j], x[i, j] = segments[name][k]
+    labels = np.array([meta[k][1] for k in ids], dtype=np.int64)
+    return EpisodeBatch(x, mask, header[5:]), ids, {g for g, _ in meta.values()}, labels
+
+
+def run_episode_csv(train: Path, test: Path, out: Path, manifest: Path) -> dict[str, object]:
+    """The split must be disjoint at both the episode and the declared group level."""
+    panel = json.loads(manifest.read_text(encoding="utf-8"))
+    if (
+        not isinstance(panel, list)
+        or not panel
+        or not all(isinstance(n, str) and n.strip() for n in panel)
+    ):
+        raise ValueError("A nonempty ordered JSON list of required input columns is required.")
+    fit, fit_ids, fit_groups, y_fit = _load_csv(train)
+    hold, ids, test_groups, y = _load_csv(test)
+    if set(fit_ids).intersection(ids) or fit_groups.intersection(test_groups):
+        raise ValueError("Training and evaluation cannot share episode or group IDs.")
+    if fit.feature_names != tuple(panel) or hold.feature_names != tuple(panel):
+        raise ValueError("Both CSV files must match the complete frozen feature manifest.")
+    model = EpisodeClassifier.fit(fit, y_fit, required_features=tuple(panel))
+    p = model.predict(hold)
+    alarm = p >= 0.5
+    summary: dict[str, object] = {
+        "status": "retrospective_research_only",
+        "training_episodes": len(fit_ids),
+        "evaluation_episodes": len(ids),
+        "features": list(model.feature_names),
+        "center": model.center.tolist(),
+        "scale": model.scale.tolist(),
+        "intercept_then_weights": model.weights.tolist(),
+        "sha256": {
+            k: hashlib.sha256(path.read_bytes()).hexdigest()
+            for k, path in (("train", train), ("test", test), ("manifest", manifest))
+        },
+        "errors": int((alarm != y).sum()),
+        "false_alarms": int((alarm & (y == 0)).sum()),
+        "missed": int((~alarm & (y == 1)).sum()),
+        "brier": float(np.mean((p - y) ** 2)),
+        "accuracy": float(np.mean(alarm == y)),
+    }
+    out.mkdir(parents=True, exist_ok=True)
+    with (out / "episodes.csv").open("w", encoding="utf-8", newline="") as f:
+        writer = csv.writer(f)
+        writer.writerow(["episode_id", "label", "score", "prediction", "eligible_segments"])
+        for i, key in enumerate(ids):
+            writer.writerow([key, y[i], p[i], int(alarm[i]), int(hold.supported[i].sum())])
+    (out / "summary.json").write_text(
+        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
+    )
+    return summary
diff --git a/src/siri/eval/hydraulic.py b/src/siri/eval/hydraulic.py
new file mode 100644
index 0000000000000000000000000000000000000000..ab8269540cad797efa1303c8a4ab0d83e348cc35
--- /dev/null
+++ b/src/siri/eval/hydraulic.py
@@ -0,0 +1,162 @@
+"""Full-panel UCI 447 research replay. All candidates use the same 17 input channels."""
+
+from __future__ import annotations
+
+import csv
+import hashlib
+import json
+from pathlib import Path
+from zipfile import ZipFile
+
+import numpy as np
+from numpy.typing import NDArray
+
+from siri.observations.episodes import EpisodeClassifier, FloatArray
+from siri.observations.hydraulic import CHANNELS, RATES, summarize_cycle
+
+ARCHIVE = "24128aad2ee45eea7e6b63ebbd9992cdf25d0483a2cebefbfc13bc69079af1f2"
+BLOCKS = {"C": (1464, 2205), "A": (0, 732), "B": (732, 1464)}
+IntArray = NDArray[np.int64]
+
+
+def read_panel(source: Path) -> tuple[FloatArray, IntArray]:
+    """Pin the immutable source, validate every raw channel, then align to one second."""
+    with source.open("rb") as f:
+        if hashlib.file_digest(f, "sha256").hexdigest() != ARCHIVE:
+            raise ValueError("Expected the original UCI 447 archive. Digest mismatch.")
+        with ZipFile(f) as z:
+            x = np.empty((2205, 60, len(CHANNELS)))
+            for j, name in enumerate(CHANNELS):
+                with z.open(name + ".txt") as data:
+                    raw = np.loadtxt(data)
+                hz = RATES[name]
+                if raw.shape != (2205, 60 * hz) or not np.isfinite(raw).all():
+                    raise ValueError(f"Invalid channel {name}.")
+                x[:, :, j] = raw.reshape(2205, 60, hz).mean(axis=2)
+            with z.open("profile.txt") as f0:
+                labels = np.loadtxt(f0, dtype=np.int64)
+    if labels.shape != (2205, 5) or not np.isin(labels[:, 2], [0, 1, 2]).all():
+        raise ValueError("Invalid profile.")
+    x.setflags(write=False)
+    return x, labels
+
+
+def metrics(y: IntArray, p: FloatArray) -> dict[str, int | float]:
+    if p.shape != y.shape or not np.all((p >= 0) & (p <= 1)):
+        raise ValueError("Incomplete or invalid score vector.")
+    alarm = p >= 0.5
+    return {
+        "cycles": len(y),
+        "false_alarms": int((alarm & (y == 0)).sum()),
+        "missed_weak": int((~alarm & (y == 1)).sum()),
+        "missed_severe": int((~alarm & (y == 2)).sum()),
+        "errors": int((alarm != (y > 0)).sum()),
+        "brier": float(np.mean((p - (y > 0)) ** 2)),
+    }
+
+
+def run_hydraulic_replay(source: Path, out: Path, shuffles: int = 100) -> dict[str, object]:
+    """One assessment per cycle with a different cooler condition held out in each fold."""
+    if not 1 <= shuffles <= 1000:
+        raise ValueError("shuffles must be in [1,1000].")
+    raw, profile = read_panel(source)
+    codes = profile[:, 2]
+    batch, weights = summarize_cycle(raw, CHANNELS)
+    ids = np.arange(len(codes), dtype=np.int64)
+    scores = np.full(len(ids), np.nan)
+    variants = {
+        key: scores.copy()
+        for key in (
+            "permuted_train_labels",
+            "temperature_minus_1C",
+            "temperature_plus_1C",
+            "flow_minus_1s",
+            "flow_plus_1s",
+            "flow_minus_1pct",
+            "flow_plus_1pct",
+        )
+    }
+    details: dict[str, object] = {}
+    groups = [""] * len(ids)
+    for block, (start, end) in BLOCKS.items():
+        test = ids[start:end]
+        train = ids[(ids < start) | (ids >= end)]
+        if np.intersect1d(profile[train, 0], profile[test, 0]).size:
+            raise ValueError("Cooler condition overlap.")
+        target = (codes[train] > 0).astype(np.int64)
+        model = EpisodeClassifier.fit(batch.take(train), target, required_features=CHANNELS)
+        baseline = model.predict(batch.take(test))
+        if np.isfinite(scores[test]).any():
+            raise RuntimeError("Overlapping evaluation blocks.")
+        scores[test] = baseline
+        groups[start:end] = [block] * len(test)
+        for seed in range(2026, 2026 + shuffles):
+            order = np.random.default_rng(seed).permutation(len(test))
+            # Shuffle whole aligned cycles before extracting phase features.
+            rows, _ = summarize_cycle(raw[test[order]], CHANNELS)
+            if not np.array_equal(model.predict(rows)[np.argsort(order)], baseline):
+                raise RuntimeError(f"Scores changed under shuffle {seed}.")
+        negative = EpisodeClassifier.fit(
+            batch.take(train),
+            np.random.default_rng(2026).permutation(target),
+            required_features=CHANNELS,
+        )
+        variants["permuted_train_labels"][test] = negative.predict(batch.take(test))
+        for sign, name in ((-1, "minus"), (1, "plus")):
+            for parameter, suffix in (("temperature", "1C"), ("flow", "1s"), ("flow", "1pct")):
+                copy = raw[test].copy()
+                col = CHANNELS.index("TS1" if parameter == "temperature" else "FS1")
+                if suffix == "1C":
+                    copy[:, :, col] += sign
+                elif suffix == "1pct":
+                    copy[:, :, col] *= 1 + sign * 0.01
+                else:
+                    copy[:, :, col] = copy[:, np.clip(np.arange(60) - sign, 0, 59), col]
+                variants[f"{parameter}_{name}_{suffix}"][test] = model.predict(
+                    summarize_cycle(copy, CHANNELS)[0]
+                )
+        details[block] = {
+            "train_cycles": len(train),
+            "first_cycle": start + 1,
+            "last_cycle": end,
+            "baseline": metrics(codes[test], baseline),
+            "controls": {k: metrics(codes[test], v[test]) for k, v in variants.items()},
+            "center": model.center.tolist(),
+            "scale": model.scale.tolist(),
+            "intercept_then_weights": model.weights.tolist(),
+        }
+    summary: dict[str, object] = {
+        "archive_sha256": ARCHIVE,
+        "status": "retrospective_research_only",
+        "channels_hz": RATES,
+        "virtual_channels": ["CE", "CP", "SE"],
+        "target": "any internal pump leakage, current completed cycle",
+        "blocks": details,
+        "pooled": metrics(codes, scores),
+        "identical_aligned_shuffles_per_block": shuffles,
+        "controls": {k: metrics(codes, v) for k, v in variants.items()},
+    }
+    out.mkdir(exist_ok=True, parents=True)
+    with (out / "cycles.csv").open("w", newline="", encoding="utf-8") as fp:
+        writer = csv.writer(fp)
+        writer.writerow(["cycle", "block", "leakage", "score", "alarm", *variants])
+        for i in range(len(ids)):
+            writer.writerow(
+                [
+                    i + 1,
+                    groups[i],
+                    codes[i],
+                    scores[i],
+                    int(scores[i] >= 0.5),
+                    *[v[i] for v in variants.values()],
+                ]
+            )
+    with (out / "features.csv").open("w", newline="", encoding="utf-8") as fp:
+        writer = csv.writer(fp)
+        writer.writerow(["cycle", *[f"stage_{s}_weight" for s in range(6)], *CHANNELS])
+        for i in range(len(ids)):
+            writer.writerow([i + 1, *weights[i], *batch.values[i, 0]])
+    (out / "summary.json").write_text(
+        json.dumps(summary, indent=2, allow_nan=False) + "\n", encoding="utf-8"
+    )
+    return summary
diff --git a/src/siri/observations/cycle_order.py b/src/siri/observations/cycle_order.py
new file mode 100644
index 0000000000000000000000000000000000000000..5cd6dee8c66e8905207d103ff651328bad8570f2
--- /dev/null
+++ b/src/siri/observations/cycle_order.py
@@ -0,0 +1,132 @@
+"""Plan a replay of complete cycles from one frozen, cutoff-eligible batch.
+
+A trusted sequence is the source's consecutive cycle counter within a stream and
+session. Arrival positions and row numbers assigned after shuffling are ineligible.
+Start a fresh filter for each run. A late cycle can produce a new replay version
+but must never silently revise an already committed decision.
+"""
+
+from __future__ import annotations
+
+from collections.abc import Iterable, Mapping
+from dataclasses import dataclass
+from math import isfinite
+from typing import TypeVar
+
+from siri.observations.state import MarkovTransitionModel, bayes_update_logspace, predict_belief
+
+_T = TypeVar("_T")
+
+
+@dataclass(frozen=True, slots=True)
+class CycleRef:
+    """Supply a verified digest of the payload excluding transport metadata."""
+
+    cycle_id: str
+    stream_id: str
+    session_id: str
+    payload_digest: str
+    sequence: int | None = None
+    trusted: bool = False
+
+    def __post_init__(self) -> None:
+        for value in (self.cycle_id, self.stream_id, self.session_id, self.payload_digest):
+            if not isinstance(value, str) or not value.strip():
+                raise ValueError("Cycle identifiers and digest must be non-empty strings.")
+        if type(self.trusted) is not bool:
+            raise ValueError("trusted must be a boolean.")
+        if self.sequence is not None and (type(self.sequence) is not int or self.sequence < 0):
+            raise ValueError("Cycle sequence must be a nonnegative integer or None.")
+
+
+@dataclass(frozen=True, slots=True)
+class CycleOrder:
+    """Each run contains one stream and session with no missing counter values."""
+
+    runs: tuple[tuple[CycleRef, ...], ...]
+    canonical_ids: tuple[str, ...]
+
+    def restore(self, results: Mapping[str, _T]) -> list[_T]:
+        """Return one result per input in arrival order. Expand idempotent retries."""
+        if set(results) != set(self.canonical_ids):
+            raise ValueError("Results must cover exactly the canonical cycle IDs.")
+        return [results[key] for key in self.canonical_ids]
+
+
+def order_cycles(refs: Iterable[CycleRef]) -> CycleOrder:
+    """Order trusted contiguous runs and isolate all other observations.
+
+    Cycle IDs must be globally unique except for identical retries. A trusted
+    stream/session/counter can have several transport IDs with the same payload.
+    The smallest ID represents that slot independently of arrival order.
+    """
+    by_id: dict[str, CycleRef] = {}
+    arrival: list[str] = []
+    for ref in refs:
+        if by_id.setdefault(ref.cycle_id, ref) != ref:
+            raise ValueError(f"Conflicting cycle ID {ref.cycle_id!r}.")
+        arrival.append(ref.cycle_id)
+
+    aliases: dict[str, str] = {}
+    slots: dict[tuple[str, str, int], CycleRef] = {}
+    isolated: list[tuple[CycleRef, ...]] = []
+    for key, ref in sorted(by_id.items()):
+        if not ref.trusted or ref.sequence is None:
+            isolated.append((ref,))
+            aliases[key] = key
+            continue
+        slot = (ref.stream_id, ref.session_id, ref.sequence)
+        canonical = slots.setdefault(slot, ref)
+        if canonical.payload_digest != ref.payload_digest:
+            raise ValueError(f"Conflicting payloads for cycle {slot!r}.")
+        aliases[key] = canonical.cycle_id
+
+    runs: list[list[CycleRef]] = []
+    previous: tuple[str, str, int] | None = None
+    for (stream, session, seq), ref in sorted(slots.items()):
+        if previous != (stream, session, seq - 1):
+            runs.append([])
+        runs[-1].append(ref)
+        previous = (stream, session, seq)
+
+    return CycleOrder(
+        runs=tuple(tuple(run) for run in runs) + tuple(isolated),
+        canonical_ids=tuple(aliases[key] for key in arrival),
+    )
+
+
+def filter_cycle_batch(
+    model: MarkovTransitionModel,
+    inputs: Iterable[tuple[CycleRef, tuple[float, ...]]],
+) -> list[tuple[float, ...]]:
+    """Compute contextual beliefs from one eligible batch of likelihoods, never arrival order.
+
+    Reorder only verified source sequences. With unknown chronology, each item uses the
+    original model prior. Return in the caller's input order, with identical retries restored.
+    """
+    refs: list[CycleRef] = []
+    likelihoods: dict[str, tuple[float, ...]] = {}
+    slots: dict[tuple[str, str, int], tuple[float, ...]] = {}
+    for ref, values in inputs:
+        if len(values) != len(model.prior) or not all(isfinite(x) and x >= 0 for x in values):
+            raise ValueError("Expected a finite non-negative likelihood for each state.")
+        if likelihoods.setdefault(ref.cycle_id, values) != values:
+            raise ValueError("Conflicting retry likelihoods.")
+        if (
+            ref.trusted
+            and ref.sequence is not None
+            and slots.setdefault((ref.stream_id, ref.session_id, ref.sequence), values) != values
+        ):
+            raise ValueError("Conflicting same-slot likelihoods.")
+        refs.append(ref)
+    plan = order_cycles(refs)
+    model.validate_stochastic()
+    scores: dict[str, tuple[float, ...]] = {}
+    for run in plan.runs:
+        belief = model.prior
+        for i, ref in enumerate(run):
+            if i:
+                belief = predict_belief(belief, model.transition_matrix)
+            belief = bayes_update_logspace(belief, likelihoods[ref.cycle_id])
+            scores[ref.cycle_id] = tuple(belief)
+    return plan.restore(scores)
diff --git a/src/siri/observations/episodes.py b/src/siri/observations/episodes.py
new file mode 100644
index 0000000000000000000000000000000000000000..f395233cba2d110b58b4ffb9d54629d8458e2c0e
--- /dev/null
+++ b/src/siri/observations/episodes.py
@@ -0,0 +1,175 @@
+"""Binary classification of independent episodes with any number of comparable segments.
+
+One episode is one prediction target. The adapter defines the measurements, units,
+time alignment and eligible segments. Each eligible training segment gets the binary
+label of its episode. All transforms fit on supported training data only.
+"""
+
+from __future__ import annotations
+
+from dataclasses import dataclass
+
+import numpy as np
+from numpy.typing import NDArray
+
+FloatArray = NDArray[np.float64]
+BoolArray = NDArray[np.bool_]
+
+
+@dataclass(frozen=True)
+class EpisodeBatch:
+    """Tensor [episode, segment, feature] plus an input-only validity mask and schema.
+
+    For a single observation use one segment. Pad ragged episodes with finite
+    placeholders and mark the padding unsupported. An empty episode cannot be scored.
+    Include units and measurement source in the ordered feature names.
+    """
+
+    values: FloatArray
+    supported: BoolArray
+    feature_names: tuple[str, ...]
+
+    def take(self, indices: NDArray[np.int64]) -> EpisodeBatch:
+        return EpisodeBatch(self.values[indices], self.supported[indices], self.feature_names)
+
+
+def _validate(stages: EpisodeBatch) -> None:
+    x, mask, names = stages.values, stages.supported, stages.feature_names
+    if (
+        x.ndim != 3
+        or min(x.shape) < 1
+        or x.shape[2] != len(names)
+        or len(set(names)) != len(names)
+        or any(not k.strip() for k in names)
+        or not np.isfinite(x).all()
+        or mask.shape != x.shape[:2]
+        or mask.dtype != np.bool_
+    ):
+        raise ValueError("Invalid episode features, names or support mask.")
+    if np.any(~mask.any(axis=1)):
+        raise ValueError("No comparable segment. Withhold the estimate and review the episode.")
+
+
+def _sigmoid(x: FloatArray) -> FloatArray:
+    return np.asarray(np.exp(-np.logaddexp(0.0, -x)), dtype=np.float64)
+
+
+@dataclass(frozen=True)
+class EpisodeClassifier:
+    """Standardized logistic fit using training stages only, with an unpenalized intercept."""
+
+    feature_names: tuple[str, ...]
+    center: FloatArray
+    scale: FloatArray
+    weights: FloatArray
+
+    @classmethod
+    def fit(
+        cls, stages: EpisodeBatch, labels: NDArray[np.int64], *, required_features: tuple[str, ...]
+    ) -> EpisodeClassifier:
+        if stages.feature_names != required_features:
+            raise ValueError(
+                "Complete frozen feature manifest required. Missing, extra or reordered input."
+            )
+        _validate(stages)
+        if labels.shape != (len(stages.values),) or not np.isin(labels, [0, 1]).all():
+            raise ValueError("Expected one binary label per training episode.")
+        rows = stages.values[stages.supported]
+        y = (labels > 0).repeat(stages.supported.sum(1)).astype(float)
+        if np.unique(y).size != 2:
+            raise ValueError("Training needs both binary classes.")
+        center, scale = rows.mean(0), rows.std(0)
+        scale[scale < 1e-12] = 1.0
+        design = np.column_stack((np.ones(len(y)), (rows - center) / scale))
+        # Newton iteration on summed logistic loss with unit L2 regularization.
+        reg = np.eye(design.shape[1])
+        reg[0, 0] = 0.0
+        weights = np.zeros(design.shape[1])
+        for _ in range(80):
+            p = _sigmoid(design @ weights)
+            grad = design.T @ (p - y) + reg @ weights
+            hess = design.T @ ((p * (1 - p))[:, None] * design) + reg
+            delta = np.linalg.solve(hess, grad)
+            weights -= delta
+            if np.max(np.abs(delta)) < 1e-9:
+                return cls(stages.feature_names, center, scale, weights)
+        raise ValueError("Episode classifier fit did not converge.")
+
+    def predict(self, stages: EpisodeBatch) -> FloatArray:
+        """Average eligible segment scores for each episode independently of arrival order."""
+        _validate(stages)
+        if self.feature_names != stages.feature_names:
+            raise ValueError("Feature names, units and order must match the fitted model.")
+        z = (stages.values - self.center) / self.scale
+        p = _sigmoid(np.sum(z * self.weights[1:], axis=2) + self.weights[0])
+        result = np.where(stages.supported, p, 0.0).sum(axis=1) / stages.supported.sum(axis=1)
+        if not np.isfinite(result).all():
+            raise ValueError("Non-finite episode score.")
+        return np.asarray(result, dtype=np.float64)
+
+
+@dataclass(frozen=True)
+class RepresentationChoice:
+    """Development scores from leave-one-group-out comparisons and the refitted winner."""
+
+    selected: str
+    mean_group_brier: dict[str, float]
+    classifier: EpisodeClassifier
+    training_groups: int
+
+    @property
+    def status(self) -> str:
+        # Holding one group out of two leaves just one environment per development fit.
+        if self.training_groups < 3:
+            return "insufficient_group_diversity"
+        return "research_only"
+
+    def candidate_for_replication(self) -> EpisodeClassifier:
+        """Permit further testing only. Even a supported choice cannot self-promote."""
+        if self.status != "research_only":
+            raise ValueError("Every inner training fit must include multiple groups.")
+        return self.classifier
+
+
+def select_representation(
+    candidates: dict[str, EpisodeBatch],
+    labels: NDArray[np.int64],
+    groups: NDArray[np.int64],
+    *,
+    required_features: tuple[str, ...],
+) -> RepresentationChoice:
+    """Rank proposals using only training groups. All rows must refer to the same episodes.
+
+    Generic example for exchangeable groups. Forecasting requires forward splits instead.
+    Reserve the final test data outside this function. Input transforms must be per episode
+    or fitted inside each training split.
+    """
+    if not candidates or groups.ndim != 1 or labels.shape != groups.shape:
+        raise ValueError("Expected aligned candidates, training labels and group IDs.")
+    if any(batch.feature_names != required_features for batch in candidates.values()):
+        raise ValueError("Every candidate must preserve the complete frozen feature manifest.")
+    unit_ids = np.unique(groups)
+    if len(unit_ids) < 2:
+        raise ValueError("At least two training groups are required.")
+    losses: dict[str, float] = {}
+    for name, batch in sorted(candidates.items()):
+        _validate(batch)
+        if batch.values.shape[0] != len(labels):
+            raise ValueError("All candidates must cover the same training episodes.")
+        group_loss: list[float] = []
+        for unit in unit_ids:
+            train = np.flatnonzero(groups != unit)
+            val = np.flatnonzero(groups == unit)
+            model = EpisodeClassifier.fit(
+                batch.take(train), labels[train], required_features=required_features
+            )
+            err = model.predict(batch.take(val)) - labels[val]
+            group_loss.append(float(np.mean(err**2)))
+        losses[name] = float(np.mean(group_loss))
+    best = min(losses, key=lambda k: (losses[k], k))
+    return RepresentationChoice(
+        best,
+        losses,
+        EpisodeClassifier.fit(candidates[best], labels, required_features=required_features),
+        len(unit_ids),
+    )
diff --git a/src/siri/observations/hydraulic.py b/src/siri/observations/hydraulic.py
new file mode 100644
index 0000000000000000000000000000000000000000..8eea1c7a8a1cd51256e7f13fb22bf2c5c4bfa985
--- /dev/null
+++ b/src/siri/observations/hydraulic.py
@@ -0,0 +1,55 @@
+"""Context-aligned processing of every recorded UCI 447 sensor channel."""
+
+from __future__ import annotations
+
+import numpy as np
+
+from siri.observations.episodes import EpisodeBatch, FloatArray
+
+RATES = {
+    "PS1": 100,
+    "PS2": 100,
+    "PS3": 100,
+    "PS4": 100,
+    "PS5": 100,
+    "PS6": 100,
+    "EPS1": 100,
+    "FS1": 10,
+    "FS2": 10,
+    "TS1": 1,
+    "TS2": 1,
+    "TS3": 1,
+    "TS4": 1,
+    "VS1": 1,
+    "CE": 1,
+    "CP": 1,
+    "SE": 1,
+}
+CHANNELS = tuple(RATES)
+RATIO_LIMIT = 0.95
+
+
+def summarize_cycle(
+    x: FloatArray, channels: tuple[str, ...], *, margin: int = 2
+) -> tuple[EpisodeBatch, FloatArray]:
+    """Use one common temporal weighting for all 17 channels. Never change the source.
+
+    x contains one-second means from the intact archive. The qualifying phases
+    derive only from PS1. Save the weights separately to make the result auditable.
+    """
+    if channels != CHANNELS or x.ndim != 3 or x.shape[1:] != (60, len(CHANNELS)):
+        raise ValueError("Complete ordered 17-channel measurement panel required.")
+    if not np.isfinite(x).all() or not 0 <= margin <= 4:
+        raise ValueError("Expected finite readings and a supported temporal margin.")
+    # Six ten-second stages. Zero-based [2,9) is the primary scoring interval.
+    a = x.reshape(len(x), 6, 10, len(CHANNELS))[:, :, margin : 11 - margin].mean(axis=2)
+    reference = a[:, 0:1, 0]
+    if np.any(reference <= 0):
+        raise ValueError("Invalid reference pressure.")
+    mask = (a[:, :, 0] > 0) & (a[:, :, 0] < RATIO_LIMIT * reference)
+    counts = mask.sum(axis=1, keepdims=True)
+    if np.any(counts == 0):
+        raise ValueError("No comparable stage. Withhold the estimate and review the episode.")
+    weights = mask.astype(np.float64) / counts
+    values = (a * weights[:, :, None]).sum(axis=1, keepdims=True)
+    return EpisodeBatch(values, np.ones((len(x), 1), dtype=np.bool_), CHANNELS), weights
diff --git a/tests/test_cycle_order.py b/tests/test_cycle_order.py
new file mode 100644
index 0000000000000000000000000000000000000000..266b1ab6da8445b18e67bc08b6e92c84aab40481
--- /dev/null
+++ b/tests/test_cycle_order.py
@@ -0,0 +1,82 @@
+"""Cycle history may flow only through verified contiguous source counters."""
+
+from dataclasses import replace
+from random import Random
+
+import pytest
+
+from siri.observations.cycle_order import CycleRef, order_cycles
+
+
+def _ref(i: int) -> CycleRef:
+    return CycleRef(f"cycle-{i}", "rig", "session-a", f"digest-{i}", sequence=i, trusted=True)
+
+
+def test_late_cycles_and_retries_are_ordered_before_filtering() -> None:
+    ordered = [_ref(i) for i in range(12)]
+    alias = replace(ordered[5], cycle_id="retry")
+    rng = Random(2026)
+    for _ in range(100):
+        batch = [*ordered, ordered[4], alias]
+        rng.shuffle(batch)
+        plan = order_cycles(batch)
+        assert plan.runs == (tuple(ordered),)
+        scores = {ref.cycle_id: i for i, ref in enumerate(plan.runs[0])}
+        assert plan.restore(scores) == [ref.sequence for ref in batch]
+
+
+def test_gaps_sessions_and_streams_start_fresh_runs() -> None:
+    a, b, c = _ref(0), _ref(1), _ref(3)
+    restarted = replace(a, cycle_id="restart", session_id="session-b")
+    other = replace(a, cycle_id="new-stream", stream_id="rig-2")
+    plan = order_cycles([other, c, restarted, b, a])
+    assert plan.runs == ((a, b), (c,), (restarted,), (other,))
+
+
+def test_unknown_order_is_always_independent_and_does_not_merge_equal_values() -> None:
+    a = CycleRef("a", "rig", "session", "same", 0)
+    b = replace(a, cycle_id="b", sequence=1)
+    c = replace(a, cycle_id="c", sequence=None, trusted=True)
+    plan = order_cycles([c, b, a, a])
+    assert plan.runs == ((a,), (b,), (c,))
+    assert plan.restore({"a": 1, "b": 2, "c": 3}) == [3, 2, 1, 1]
+
+
+def test_conflicting_id_or_trusted_slot_is_rejected() -> None:
+    ref = _ref(0)
+    with pytest.raises(ValueError, match="Conflicting cycle ID"):
+        order_cycles([ref, replace(ref, sequence=1)])
+    with pytest.raises(ValueError, match="Conflicting payloads"):
+        order_cycles([ref, replace(ref, cycle_id="copy", payload_digest="changed")])
+
+
+def test_invalid_metadata_and_unmatched_results_fail_closed() -> None:
+    with pytest.raises(ValueError, match="sequence"):
+        replace(_ref(0), sequence=-1)
+    with pytest.raises(ValueError, match="sequence"):
+        replace(_ref(0), sequence=True)
+    with pytest.raises(ValueError, match="digest"):
+        replace(_ref(0), payload_digest=" ")
+    with pytest.raises(ValueError, match="canonical"):
+        order_cycles([_ref(1)]).restore({"cycle-2": 0})
+    assert order_cycles([]).restore({}) == []
+
+
+def test_history_changes_only_with_verified_continuity() -> None:
+    from siri.observations.cycle_order import filter_cycle_batch
+    from siri.observations.state import MarkovTransitionModel
+
+    m = MarkovTransitionModel(
+        state_names=["no", "yes"], prior=[0.5, 0.5], transition_matrix=[[0.99, 0.01], [0.01, 0.99]]
+    )
+    first = (_ref(0), (0.99, 0.01))
+    second = (_ref(1), (0.1, 0.9))
+    ref = filter_cycle_batch(m, [first, second])
+    assert ref[1][1] < 0.5
+    assert filter_cycle_batch(m, [second, first, second]) == [ref[1], ref[0], ref[1]]
+    for other in (replace(_ref(1), trusted=False), _ref(3), replace(_ref(1), session_id="next")):
+        assert filter_cycle_batch(m, [first, (other, second[1])])[1][1] == pytest.approx(0.9)
+    with pytest.raises(ValueError, match="Conflicting"):
+        filter_cycle_batch(m, [first, (_ref(0), (0.1, 0.9))])
+    with pytest.raises(ValueError, match="finite"):
+        filter_cycle_batch(m, [(_ref(0), (float("nan"), 0.2))])
diff --git a/tests/test_episodes.py b/tests/test_episodes.py
new file mode 100644
index 0000000000000000000000000000000000000000..a017b5c4605e47e5e9200a678dceabde04a5fcba
--- /dev/null
+++ b/tests/test_episodes.py
@@ -0,0 +1,138 @@
+from pathlib import Path
+
+import numpy as np
+import pytest
+
+from siri.eval.activity_replay import activity_episodes
+from siri.eval.episode_csv import run_episode_csv
+from siri.eval.hydraulic import run_hydraulic_replay
+from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
+from siri.observations.hydraulic import CHANNELS, summarize_cycle
+
+
+def test_generic_schema_mask_and_batch_independence() -> None:
+    for features in (1, 2, 6):
+        x = np.random.default_rng(37).normal(size=(40, 4, features))
+        mask = np.ones((40, 4), dtype=bool)
+        mask[:, 3] = False
+        names = tuple(f"x-{i}" for i in range(features))
+        batch = EpisodeBatch(x, mask, names)
+        y = (x[:, 0, 0] > 0).astype(np.int64)
+        model = EpisodeClassifier.fit(batch, y, required_features=names)
+        scores = model.predict(batch)
+        order = np.random.default_rng(174).permutation(40)
+        assert np.array_equal(scores[order], model.predict(batch.take(order)))
+        for i in order:
+            assert model.predict(batch.take(np.array([i])))[0] == scores[i]
+        x[:, 3] = 54321
+        assert np.array_equal(model.predict(batch), scores)
+        with pytest.raises(ValueError, match="Feature names"):
+            model.predict(EpisodeBatch(x, mask, tuple(n + "-new" for n in names)))
+        with pytest.raises(ValueError, match="binary label"):
+            EpisodeClassifier.fit(batch, y + 1, required_features=names)
+        mask[3] = False
+        with pytest.raises(ValueError, match="No comparable"):
+            model.predict(batch)
+
+
+def test_sensors_preserve_cycle_integrity_and_reject_invalid_data(tmp_path: Path) -> None:
+    raw = np.ones((2, 60, len(CHANNELS)))
+    raw[:, :, 0] = 160.0
+    raw[:, :10, 0] = 190
+    raw[0, 20:30, 0] = 190
+    before = raw.copy()
+    batch, weights = summarize_cycle(raw, CHANNELS)
+    assert np.array_equal(raw, before)
+    assert batch.feature_names == CHANNELS
+    assert np.allclose(weights[0], [0, 0.25, 0, 0.25, 0.25, 0.25])
+    assert np.allclose(weights[1], [0, 0.2, 0.2, 0.2, 0.2, 0.2])
+    with pytest.raises(ValueError, match="17-channel"):
+        summarize_cycle(raw[:, :, :-1], CHANNELS[:-1])
+    with pytest.raises(ValueError, match="17-channel"):
+        summarize_cycle(raw, CHANNELS[::-1])
+    raw[1, 1, 16] = np.nan
+    with pytest.raises(ValueError, match="finite"):
+        summarize_cycle(raw, CHANNELS)
+    bad = tmp_path / "invalid.zip"
+    bad.write_bytes(b"wrong archive")
+    with pytest.raises(ValueError, match="Digest mismatch"):
+        run_hydraulic_replay(bad, tmp_path)
+
+
+def test_motion_preserves_every_axis() -> None:
+    a = np.random.default_rng(31).normal(size=(8, 128, 9))
+    assert activity_episodes(a).values.shape == (8, 4, 27)
+    with pytest.raises(ValueError, match="nine"):
+        activity_episodes(a[:, :, :8])
+
+
+def test_constant_sensor_is_kept_with_zero_influence() -> None:
+    values = np.array([[[0.0, 7.0]], [[1.0, 7.0]], [[3.0, 7.0]], [[4.0, 7.0]]])
+    before = values.copy()
+    names = ("a", "constant")
+    mask = np.ones((4, 1), dtype=bool)
+    batch = EpisodeBatch(values, mask, names)
+    model = EpisodeClassifier.fit(batch, np.array([0, 0, 1, 1]), required_features=names)
+    assert model.weights[2] == 0 and model.center[1] == 7
+    assert model.feature_names == names and np.array_equal(values, before)
+    assert np.array_equal(
+        model.predict(batch),
+        model.predict(EpisodeBatch(values + np.array([0.0, 100.0]), mask, names)),
+    )
+    with pytest.raises(ValueError, match="Feature names"):
+        model.predict(EpisodeBatch(values[:, :, :1], mask, ("a",)))
+
+
+def test_csv_replay_is_order_invariant_and_rejects_overlap(tmp_path: Path) -> None:
+    train, test = tmp_path / "train.csv", tmp_path / "test.csv"
+    hdr = "episode_id,group_id,segment_id,label,supported,power_W\n"
+    train.write_text(hdr + "a,h1,x,0,1,0\nb,h1,x,1,1,10\nb,h1,y,1,0,0\n")
+    rows = ["c,h2,x,1,1,9\n", "d,h2,x,0,1,1\n", "c,h2,y,1,1,8\n"]
+    test.write_text(hdr + "".join(rows))
+    manifest = tmp_path / "channels.json"
+    manifest.write_text('["power_W", "unreported"]')
+    with pytest.raises(ValueError, match="manifest"):
+        run_episode_csv(train, test, tmp_path / "rejected", manifest)
+    manifest.write_text('["power_W"]')
+    result = run_episode_csv(train, test, tmp_path / "a", manifest)
+    assert result["errors"] == 0 and result["evaluation_episodes"] == 2
+    test.write_text(hdr + "".join(reversed(rows)))
+    again = run_episode_csv(train, test, tmp_path / "b", manifest)
+    # Reordering changes the original file digest, never the learned scores.
+    assert again.pop("sha256") != result.pop("sha256")
+    assert again == result
+    assert (tmp_path / "a/episodes.csv").read_bytes() == (tmp_path / "b/episodes.csv").read_bytes()
+    test.write_text(hdr + rows[0].replace("h2", "h1"))
+    with pytest.raises(ValueError, match="cannot share"):
+        run_episode_csv(train, test, tmp_path / "x", manifest)
+    test.write_text(hdr + rows[0] * 2)
+    with pytest.raises(ValueError, match="Duplicate"):
+        run_episode_csv(train, test, tmp_path / "x", manifest)
+
+
+def test_select_representation_on_independent_training_groups() -> None:
+    from siri.observations.episodes import select_representation
+
+    labels = np.array([0, 1] * 10)
+    groups = np.repeat([1, 2, 3, 4, 5], 4)
+    mask = np.ones((len(labels), 1), dtype=bool)
+    useful = EpisodeBatch(labels.astype(float)[:, None, None] * 2 - 1, mask, ("position",))
+    flat = EpisodeBatch(np.zeros((len(labels), 1, 1)), mask, ("position",))
+    r = select_representation(
+        {"a": flat, "b": useful}, labels, groups, required_features=("position",)
+    )
+    assert r.selected == "b"
+    assert r.candidate_for_replication() is r.classifier
+    small = select_representation(
+        {"b": useful}, labels, groups % 2, required_features=("position",)
+    )
+    assert small.status == "insufficient_group_diversity"
+    with pytest.raises(ValueError, match="multiple groups"):
+        small.candidate_for_replication()
+    assert r.mean_group_brier["b"] < r.mean_group_brier["a"]
+    with pytest.raises(ValueError, match="two training groups"):
+        select_representation({"a": flat}, labels, groups * 0, required_features=("position",))
+    with pytest.raises(ValueError, match="manifest"):
+        select_representation(
+            {"all_missing_one": flat}, labels, groups, required_features=("position", "temperature")
+        )
```

## Appendix B. Runners and examples

Save these files alongside the patch in a separate working folder. The Python script imports the patched repository through its installed virtual environment.

### run_all.sh

```bash
#!/usr/bin/env bash
set -euo pipefail
if [ "$#" -ne 4 ]; then
  echo "usage: bash run_all.sh PATCHED_CHECKOUT HYDRAULIC_ZIP HAR_ZIP NEW_RESULTS_DIR" >&2
  exit 2
fi
ROOT="$(cd "$(dirname "$0")" && pwd)"
SIRI="$(cd "$1" && pwd)"
PY="$SIRI/.venv/bin/python"
COMMAND="$SIRI/.venv/bin/siri"
OUT="$4"
if [ -e "$OUT" ]; then echo "Choose an unused output directory." >&2; exit 2; fi
mkdir -p "$OUT"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
"$COMMAND" observe episode-replay "$ROOT/example/train.csv" "$ROOT/example/test.csv" --manifest "$ROOT/example/channels.json" --out "$OUT/example"
"$COMMAND" observe hydraulic-replay "$2" --out "$OUT/hydraulic" --shuffles 100
"$PY" -m siri.eval.activity_replay "$3" "$OUT/activity" --shuffles 100
"$PY" "$ROOT/checks.py" "$2" "$3" "$OUT"
```

### checks.py

```python
"""Additional all-channel verification and grouped representation search."""

import csv
import hashlib
import io
import json
import sys
from pathlib import Path
from zipfile import ZipFile

import numpy as np
from siri.eval.activity_replay import FEATURES, _load, activity_episodes
from siri.eval.hydraulic import BLOCKS, metrics, read_panel
from siri.observations.episodes import (
    EpisodeBatch,
    EpisodeClassifier,
    select_representation,
)
from siri.observations.hydraulic import CHANNELS, summarize_cycle


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def compare(name, bank, y, g, i, j, required, out):
    train = {k: v.take(i) for k, v in bank.items()}
    choice = select_representation(train, y[i], g[i], required_features=required)
    p = choice.classifier.predict(bank[choice.selected].take(j))
    with (out / (name + ".csv")).open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["record", "label", "score", "decision"])
        for idx, score in zip(j, p, strict=True):
            w.writerow([int(idx) + 1, y[idx], score, int(score >= 0.5)])
    return {
        "winner": choice.selected,
        "status": choice.status,
        "groups": choice.training_groups,
        "development": choice.mean_group_brier,
        "records": len(p),
        "errors": int(((p >= 0.5) != y[j]).sum()),
        "brier": float(np.mean((p - y[j]) ** 2)),
    }


def run(hyd, har, root):
    out = root / "checks"
    out.mkdir(parents=True, exist_ok=True)
    log = {}
    sources = [hyd, har]
    before = [sha(p) for p in sources]
    raw, profile = read_panel(hyd)
    codes = profile[:, 2]
    target = (codes > 0).astype(np.int64)
    candidates = {
        f"margin_{k}": summarize_cycle(raw, CHANNELS, margin=k)[0] for k in (1, 2, 3)
    }
    batch = candidates["margin_2"]
    rows = read(root / "hydraulic/cycles.csv")
    saved = np.array([float(r["score"]) for r in rows])
    assert [int(r["cycle"]) for r in rows] == list(range(1, len(codes) + 1))
    assert np.array_equal(codes, [int(r["leakage"]) for r in rows])
    assert np.array_equal(saved >= 0.5, [int(r["alarm"]) for r in rows])
    log["independent_recount"] = metrics(codes, saved)
    rec = np.full(len(codes), np.nan)
    for k, (a, b) in BLOCKS.items():
        j = np.arange(a, b)
        i = np.setdiff1d(np.arange(len(codes)), j)
        model = EpisodeClassifier.fit(
            batch.take(i), target[i], required_features=CHANNELS
        )
        rec[j] = [
            model.predict(summarize_cycle(raw[r : r + 1], CHANNELS)[0])[0] for r in j
        ]
        log["hydraulic_" + k] = compare(
            "hydraulic_" + k, candidates, target, profile[:, 0], i, j, CHANNELS, out
        )
    assert np.array_equal(rec, saved)
    log["singleton_predictions_verified"] = len(rec)
    joint = np.full(len(codes), np.nan)
    for a in np.unique(profile[:, 0]):
        for b in np.unique(profile[:, 3]):
            train = np.where((profile[:, 0] != a) & (profile[:, 3] != b))[0]
            held = np.where((profile[:, 0] == a) & (profile[:, 3] == b))[0]
            assert len(held) > 0 and np.isnan(joint[held]).all()
            model = EpisodeClassifier.fit(
                batch.take(train), target[train], required_features=CHANNELS
            )
            joint[held] = model.predict(batch.take(held))
    log["unseen_cooler_and_accumulator"] = metrics(codes, joint)
    with (out / "joint.csv").open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["cycle", "leakage", "score"])
        for idx, score in enumerate(joint):
            w.writerow([idx + 1, codes[idx], score])
    with ZipFile(har) as z, ZipFile(io.BytesIO(z.read("UCI HAR Dataset.zip"))) as sub:
        a, ya, ga = _load(sub, "train")
        b, yb, gb = _load(sub, "test")
    assert not np.intersect1d(ga, gb).size
    # Each alternative retains all nine source channels and all three descriptors.
    # Only pooling across time changes. Held-out participants are never used for choice.
    x = activity_episodes(np.concatenate([a, b]))
    y = np.r_[ya, yb]
    groups = np.r_[ga, gb]
    bank = {}
    for count in [1, 2, 4]:
        vals = x.values.reshape(len(y), count, 4 // count, len(FEATURES)).mean(2)
        bank[str(count) + "_segments"] = EpisodeBatch(
            vals, np.ones((len(vals), count), dtype=bool), FEATURES
        )
    ar = read(root / "activity/cycles.csv")
    assert [int(r["activity_code"]) for r in ar] == yb.tolist()
    for name, mask, limit, truth, col in [
        ("moving", np.ones(len(y), bool), 3, "moving", "score"),
        ("posture", np.isin(y, [4, 5]), 4, "sitting", "sitting_score"),
    ]:
        i = np.where(mask & (np.arange(len(y)) < len(a)))[0]
        j = np.where(mask & (np.arange(len(y)) >= len(a)))[0]
        target = (y <= limit).astype(np.int64)
        actual = [r for r in ar if r[truth] != ""]
        assert np.array_equal(target[j], [int(r[truth]) for r in actual])
        model = EpisodeClassifier.fit(x.take(i), target[i], required_features=FEATURES)
        p = model.predict(x.take(j))
        assert np.allclose(p, [float(r[col]) for r in actual], rtol=0, atol=1e-12)
        log[name + "_fixed_errors"] = int(((p >= 0.5) != target[j]).sum())
        log[name] = compare(name, bank, target, groups, i, j, FEATURES, out)
    assert before == [sha(p) for p in sources]
    log["unchanged_input_sha256"] = before
    (out / "summary.json").write_text(json.dumps(log, indent=2, allow_nan=False) + "\n")
    print(json.dumps(log, indent=2))


if __name__ == "__main__":
    run(*(Path(x) for x in sys.argv[1:]))
```

### example/channels.json

```json
["power_W","vibration_mm_s"]
```

### example/train.csv

```csv
episode_id,group_id,segment_id,label,supported,power_W,vibration_mm_s
a,rig1,s1,0,1,22,0.5
a,rig1,s2,0,1,23,0.6
b,rig1,s1,1,1,43,1.6
b,rig1,s2,1,1,44,1.7
c,rig2,s1,0,1,24,0.6
d,rig2,s1,1,1,46,1.5
e,rig3,s1,0,1,28,0.7
f,rig3,s1,1,1,45,1.4
```

### example/test.csv

```csv
episode_id,group_id,segment_id,label,supported,power_W,vibration_mm_s
g,rig4,s1,0,1,25,0.6
g,rig4,s2,0,0,0,0
h,rig4,s1,1,1,42,1.5
h,rig4,s2,1,1,41,1.4
```
