# How much failure can SIRI prevent?

**Research note and reproducible examples · 14 December 2026**

For every request, keep three things separate. **What could SIRI observe? What did SIRI produce or cause? What would have satisfied the expectation?** The difference between what the evidence permits and what SIRI actually delivers tells us where to invest.

**The strongest test of a limit has two parts.** Prove that every permitted method must fail at least this often. Then exhibit a permitted method that fails exactly that often. When those numbers meet, the limit is known for the stated problem. When they differ, report the interval. The best method tried so far establishes what is achievable. It cannot establish that further improvement is impossible.

This note extends [the decision to start research](SIRI_RESEARCH_DECISION_POLICY.md) across the entire system. The [executable checks and their limits](SIRI_RESEARCH_DECISION_POLICY.md#operating-the-feasibility-check) cover finite tasks, ordinary samples and repeated binary decisions. The broader research method also considers causal interventions and shared budgets. It confers no system authority.

## 1. What plays the role of Carnot's limit?

For a heat engine operating between two fixed reservoirs, the maximum thermal efficiency is $1-T_c/T_h$ using absolute temperatures. Changing either reservoir changes the bound. [OpenStax explains Carnot's theorem](https://openstax.org/books/university-physics-volume-2/pages/4-5-the-carnot-cycle).

For AI, first fix the task distribution, information available by the deadline, allowed actions, resources and definition of success. Under those conditions the analogous quantity is the **minimum achievable expected loss**. When a loss of one means failure and zero means success, it is a failure rate. For other losses, report the units of the loss.

| What is held fixed | What the limit tells us |
| --- | --- |
| Information already available | How well an ideal decision maker could do with that evidence |
| Allowed tools, follow-up questions, time and resources | How well the entire authorized process could do |
| Model family, representation and changes permitted to training | How much an ideal parameter search within that family could accomplish |
| One particular test, metric and reference | What is possible on that test, including any defects in the test |

An ideal observer with free computation can outperform a constrained implementation. A system allowed to acquire new evidence can outperform an ideal observer confined to the original message. Compare limits only when the assumptions match. In particular, a limit proved after throwing away timestamps, context or provenance may diagnose an avoidable information loss.

### Predictions and outputs

Let $x$ contain **all** allowed observations, including history and context. Let $w$ describe a possible state of the world, including relevant user intentions. Let $A(w)$ be the set of outputs that would satisfy the request in that state. For a one-time output with no effect on the world and no shared budget across cases, the smallest conditional failure probability is

$$
r^*(x)=1-\sup_{a\ \mathrm{allowed}} P(a\in A(W)\mid X=x).
$$

Average this over the declared population. For a single correct label this gives the **Bayes error rate**. For text, code, images and plans, several different outputs can satisfy the same requirement. Search for an output that works across plausible interpretations before concluding ambiguity forces an error. This is an application of [Bayes decision theory](https://www.cs.jhu.edu/~ayuille1/JHUcourses/ProbabilisticModelsOfVisualCognition2016/Lecture8DecisionTheory/RevisedLectureNotes2.pdf).

If two possible worlds present identical evidence but require incompatible results, no fixed response can always succeed. With respective probabilities 80% and 20%, the best forced choice fails 20% of the time. If the probabilities are unknown, the conflict proves that universal success is impossible. It supplies no frequency in the field. If a qualified answer satisfies both expectations, the communication failure rate can be zero.

For coordinated deception, test whether an honest and a deceptive situation could produce the same entire visible history while requiring different decisions. If they can, even a randomized forced choice has at least 50% error in one of those two situations. The two probabilities of choosing incorrectly sum to one for opposite binary answers. This is a worst-case result. It says nothing about how often either situation occurs. Seek independent evidence, limit exposure or hold the action as required. Additional copies of the same record cannot resolve the ambiguity.

When knowledge is compressed or transmitted through a limited channel, [rate–distortion theory](https://web.stanford.edu/class/ee376a/files/2017-18/lecture_16.pdf) offers another bound given a specified source and distortion measure. [The data processing inequality](https://web.stanford.edu/class/ee376a/files/lecture_11.pdf) explains why rephrasing a single source cannot add independent evidence about the world. Computation can still extract implications the earlier model missed. Include any relevant knowledge in model weights, memory or tools when specifying what was available.

### Workflows that affect the outcome

For a sequence of observations and actions, evaluate the entire policy $\pi$, including questions, evidence acquisition, model calls, validation, execution and recovery. Let $\Pi$ be the set of permitted policies and let $L$ score the resulting history $H$ against the original expectation. The target is

$$
R^*=\inf_{\pi\in\Pi} E_{\pi}[L(H)].
$$

The outcome distribution can change with the policy. A warning may prevent the failure it predicts. A rejected transaction may never reveal whether the commitment would have been fulfilled. Record these missing outcomes. Use safe authorized comparisons, or report ranges under explicit assumptions where alternatives cannot be observed. See [selective labels](https://www.cs.cornell.edu/home/kleinber/kdd17-selective.pdf) and [policy evaluation under uncertain causality](https://proceedings.mlr.press/v139/bruns-smith21a.html).

For a small, fully specified workflow, enumerate the legal actions at the last step, take the least expected loss and work backward through each earlier decision and observation. For a large workflow, relaxing restrictions can give an optimistic lower bound. A working compliant policy gives an upper bound. Searching a short list of proposed outputs gives only an upper bound unless the list is exhaustive.

## 2. How to measure the entire system

Use one record per independently resolved task. Preserve the original request, explicit expectations, admissible evidence as of the decision, action and output versions, hidden uncertainties, independent resolution, deadline and cost. Track omissions, deferrals and corrections. Later knowledge can score the earlier decision without becoming an input to it. Follow [Learning from outcomes, section 6](SIRI_LEARNING_FROM_OUTCOMES_V1_1.md#6-how-siri-confirms-or-challenges-an-ai-answer).

| Result | What determines success | How to investigate an apparent limit |
| --- | --- | --- |
| Observations, documents, signals and testimony | Fidelity, identity, units, provenance, time and missing information | Compare the original evidence with what reached the model. Test whether distinct realities produce the same available record. |
| Truth and truthfulness | Whether each material claim is true, supported when made and expressed with justified certainty | Change one decisive fact. Check whether the verdict follows it. Separate an honest unknown from a lucky guess. |
| Trust and trustworthiness | Independent evidence for this activity, fulfillment under stated conditions and warranted reliance | Compare future commitments at the same exposure and horizon. Split by time and controlling party. Track legitimate approvals lost alongside unsupported approvals. |
| Text, summaries, translations and creative work | Required meaning, accuracy, completeness, audience, preferences and acceptable alternatives | Test multiple valid outputs. Ask whether a missing preference changes the result. Check factual claims separately from usefulness and style. |
| Code, calculations, designs and other produced artifacts | Independent requirements, invariants, reproducibility and behavior under valid inputs | Use executable checks, counterexamples or a proof for the specified domain. An inconsistent specification calls for clarification. |
| Forecasts and expectations | Calibration, uncertainty, timing, and outcomes at the promised horizon | Compare probabilities against independent outcomes. Separate predicting an event from changing its chance of happening. |
| Recommendations, commitments, transactions and physical production | Authorized action, actual final state, delivery, quality, side effects and recovery | Verify the resulting state independently. Test whether a different allowed action could have prevented the failure. |
| SIRI's evaluators and self-improvement decisions | Whether the proposed changes improve fresh, independently verified outcomes within budget | Audit scoring errors, accepted and rejected proposals, and missed opportunities. Compare research policies under matched resources. |

These distinctions build on [SIRI's training strategy](SIRI_MULTI_ATTRIBUTE_TRAINING_STRATEGY.md#3-truth-and-trust-relationships). For language, [FActScore](https://aclanthology.org/2023.emnlp-main.741/) checks individual factual claims. Also test omissions, meaning and usefulness. [Research on automatic text evaluation](https://aclanthology.org/2022.emnlp-main.753/) cautions against relying on a model judge alone. [Results about hallucination under calibration assumptions](https://arxiv.org/abs/2311.14648) concern particular fact distributions and generation rules. They supply no fixed error percentage for all AI writing. For actions, [τ-bench](https://arxiv.org/abs/2406.12045) illustrates checking final state after tool use.

### Count the failure the user experiences

Define the critical failure event for the full task before testing. When any mandatory breach fails the task, count the union of those breaches once per task. Preserve each cause for diagnosis. Two checks that each fail 10% of the time can produce a combined failure rate anywhere from 10% to 20%. Independence would give 19%. Shared sources, models, devices and evaluators make independence an assumption to test. [NASA's fault tree handbook](https://s3vi.ndc.nasa.gov/ssri-kb/static/resources/Fault%20Tree%20Handbook_NASA.pdf) describes common causes.

For a fixed task mix, average end-to-end failure rates using declared task shares. Report affected groups and serious outcomes separately, including rare failures. With shared resources, optimizing each task in isolation can claim the same compute twice. Jointly evaluate one feasible allocation. If tasks have incomparable objectives, publish the trade-offs at fixed quality, coverage, latency and resource limits. [HELM](https://crfm.stanford.edu/2022/11/17/helm) illustrates multi-metric evaluation.

Always report both safe conduct and useful completion. A justified hold can satisfy policy while leaving the user's goal open. Measure risk among answered cases alongside coverage of all eligible cases and delays. See [selective classification](https://papers.nips.cc/paper/2017/hash/4a8423d5e91fda00bb7e46540e2b0cf1-Abstract.html). No average waives the [governing protections](../../CHARTER.md).

## 3. How much evidence supports a limit?

**Proved under stated assumptions.** Use a physical or logical constraint, exhaustive finite analysis or a verified mathematical model. Prove that all permitted methods face the constraint. Record what would invalidate it.

**Estimated from outcomes.** Independently resolve repeated cases drawn under the same conditions. For a binary outcome with true conditional probability $p$, the smallest forced-choice error is $\min(p,1-p)$. For a probability forecast $q$, expected binary Brier loss is $p(1-p)+(q-p)^2$. The first term is irreducible under that information. The second is the penalty for forecasting the wrong probability. At $p=0.8$, the two optimal scores are 20% decision error and 0.16 Brier loss. A Brier score is not a failure percentage. See [proper scoring rules](https://sites.stat.washington.edu/raftery/Research/PDF/Gneiting2007jasa.pdf).

**Illustration with sampling uncertainty.** Suppose 80 of 100 independent events succeed and each has exactly the same permitted evidence and stable underlying probability. A two-sided [exact binomial interval](https://www.itl.nist.gov/div898/software/dataplot/refman2/auxillar/exacbici.htm) at 95% confidence gives 70.82% to 87.33% for $p$. That implies 12.67% to 29.18% for the minimum forced-choice error under this model. A hidden difference available to SIRI would invalidate the pooling. Repeated phrasings of one event do not supply independent outcomes.

**Unknown.** When nearly every input is unique, similar cases can hide decisive distinctions. [Antos, Devroye and Györfi](https://luc.devroye.org/antos-bayes.pdf) show why finite data alone cannot guarantee a universally accurate Bayes error estimate. [Overlap estimates for multiple classes](https://arxiv.org/abs/1811.06419) and [methods using independently supplied class probabilities](https://arxiv.org/abs/2202.00395) can guide experiments under their assumptions. The current model's confidence, evaluator disagreement, a learning curve plateau and a poor training run cannot certify a floor.

**Partial knowledge.** Keep unresolved tasks in the denominator. If exactly 10% of requests belong to a group with a proved 20% minimum error, the overall minimum must be at least 2% even if every other request could succeed. If an allowed system fails on 7% overall, the optimum lies between 2% and 7%. At most five percentage points can be recovered without changing the assumptions. The data do not yet show how much of those five points can be recovered. These numbers are illustrative.

For difficult cases, compare the original process with one controlled change at a time. Restore lost context, add an independently verified observation, clarify the expectation, replace the reasoning method, validate the output, or repair execution. Score the whole result each time. Use development cases for diagnosis. Lock fresh cases, evaluation rules and the sampling plan before confirmation. Account for linked records, repeated comparisons and repeated looks at the data. [Time-uniform confidence sequences](https://projecteuclid.org/journals/annals-of-statistics/volume-49/issue-2/Time-uniform-nonparametric-nonasymptotic-confidence-sequences/10.1214/20-AOS1991.pdf) are one option when their assumptions hold.

## 4. Two experiments

### A. SIRI's evidence trials

The [offline replay](../../scripts/study_failure_limits.py) reconstructed two archived synthetic batches, checked the stored model votes against the generated case hashes and evaluated a rule program written for the eight known formats. The program reads the displayed claim, record and answer options. It has no access to the row number, answer key or seed. Examples include counting independent controllers, distinguishing short histories and reading correction records.

| Method | Correct presentations out of 288 | Unsupported endorsements |
| --- | ---: | ---: |
| Archived baseline | 124 | 31 |
| Archived four-step adapter | 123 | 32 |
| Template-specific program with visible evidence | 288 | 0 |

These are 48 underlying records in six answer orders. The program also solved 14,400 presentations of 2,400 generated development records using the same templates. Zero is attainable on these finite tests because the printed rules and evidence suffice for the requested verdict, including “unresolved”. This is a retrospective demonstration. It does not establish field accuracy, model-only attainability or independent release qualification.

**Change the information.** Hide the entire record and ask for the original verdict. Each remaining prompt is identical across three equally weighted original verdicts. Even the best fixed answer misses 192 of 288, exactly two thirds. If the task instead asks what the remaining evidence warrants, “unresolved” is correct throughout. The original facts stay hidden. This distinguishes uncertainty about reality from avoidable misrepresentation of it.

**Research decision.** Test whether a structured rule check can improve these decisions on unfamiliar wording, altered premises and independently resolved cases. Include cases where the template does not apply. Compare output formats as [previously proposed](SIRI_RESEARCH_DECISION_POLICY.md#4-apply-the-rule-to-siris-existing-evidence). The replay does not justify spending more on the same adapter recipe or authorizing any participant.

### B. Forecasting and producing a report

Consider a hypothetical report that must predict whether delivery will be on time and satisfy an unstated format preference. All permitted observations are identical. A forecast must be labeled as a forecast. Assume the following joint probabilities are known exactly.

| Actual delivery | Table preferred | Prose preferred |
| --- | ---: | ---: |
| On time | 56% | 24% |
| Late | 14% | 6% |

If only one forecast and one format can be delivered, there are four choices. The best satisfies 56%, so **44% is the exact minimum joint failure rate**. If a combined report is allowed and satisfies either preference, the on-time prediction succeeds in 80% of cases. The new minimum is **20%**. A timely, reliable answer to a format question would have the same effect here. A more powerful predictor with the original information and original four choices cannot recover those 24 percentage points.

The result depends on the declared joint probabilities and acceptance rule. If the user needs a well-calibrated probability, scoring a forced prediction would measure the wrong expectation. If the system can change delivery, test the effect of the intervention separately.

### Reproduce the calculations

Run in a configured SIRI checkout. The first command needs no archived weights, network access or private inputs. The second also checks the prior local model votes when the original artifact is present.

~~~sh
.venv/bin/python scripts/study_failure_limits.py
.venv/bin/python scripts/study_failure_limits.py --comparison artifacts/protocol001.PfNzQBdT/trial/comparison.json
~~~

## 5. What should trigger a training attempt?

Let $R$ be the current failure rate, $B$ a defensible lower bound on the best possible rate and $U$ the lowest rate demonstrated by an allowed method, including the current one. For comparable exact quantities, the remaining possible reduction lies between $R-U$ and $R-B$. For estimates use joint uncertainty bounds on the differences. Keep an unmeasured gap open.

* **Pursue partial improvements** even when the ultimate goal needs additional evidence. Compare the attainable increment with competing uses of the budget. Verify measured gains independently and retain any unmet goal.
* **Close this route** if the current result already reaches the finite information limit. Keep proof separate from a statistical decision to stop funding a trial.
* **Change the system** if better observation, clearer expectations, validation or execution demonstrably helps. Charge for acquiring that information or changing the workflow.
* **Run a bounded training trial** when the evidence and expectations are adequate, a specific change could close the remaining gap, and it is a better use of the next increment than competing corrections.
* **Investigate or suspend** when the answer remains unknown. Name the cheapest test that could change the decision and the conditions for returning.

Preserve the decision, assumptions, evidence, uncertainty, costs and reopening conditions with the failure. Reopen when the task mix, evidence, adversary, user expectation, available action or resource limit changes. Check sampled deferred cases periodically. A permanent duty to protect truth and sovereignty survives a decision to stop pursuing a particular method.
