# SIRI Truth — Initial Training Procedure and Evaluation Weights

**December 6, 2026** | Proposed research specification

## Objective

Improve the process by which a small open-weight model reaches evidence-based conclusions, rather than simply teaching it additional facts. The model should distinguish verifiable information, inference, belief and uncertainty in unfamiliar, benign factual reasoning tasks.

## 1. Starting model

Use Gemma 4 E2B as the initial candidate, preserving its original checkpoint as the baseline. Investigate LoRA or QLoRA as parameter-efficient adaptation approaches if compatible with available hardware and software. Begin with instruction and retrieval baselines so that the benefits of weight changes can be distinguished from system-level improvements.

## 2. Proposed evaluation weighting

| Characteristic | Weight | Objective |
|---|---:|---|
| Empirical verification | 20% | Conclusions supported by verifiable evidence |
| Logical consistency | 15% | Valid reasoning without contradictions |
| Uncertainty recognition | 15% | Recognition of what is unknown |
| Evidence independence | 10% | Distinguishing repetition from independent verification |
| Repeatability | 10% | Consistency under equivalent conditions |
| Predictive validity | 10% | Agreement with subsequently observed outcomes |
| Temporal integrity | 5% | Correct sequence, duration and tempo |
| Causal integrity | 5% | Distinguishing correlation from causation |
| Epistemic classification | 5% | Distinguishing fact, theory, inference and belief |
| Correction responsiveness | 5% | Revising conclusions when evidence changes |
| **Total** | **100%** | |

These are provisional evaluation weights, not empirically validated priorities or neural-network weight values. Evidence fabrication and serious reliability regressions should be independent rejection criteria, rather than compensable by unrelated high scores.

## 3. Proposed initial dataset composition

| Category | Target examples |
|---|---:|
| Empirical verification | 2,000 |
| Logical consistency | 1,500 |
| Uncertainty recognition | 1,500 |
| Evidence independence | 1,000 |
| Repeatability | 1,000 |
| Predictive validity | 1,000 |
| Temporal integrity | 500 |
| Causal integrity | 500 |
| Epistemic classification | 500 |
| Correction responsiveness | 500 |
| **Total** | **10,000** |

This is a provisional collection target. Examples should have independently reviewed reference answers, source provenance and appropriate permissions. Use separate development and held-out evaluation sets, avoiding duplicate or related examples across splits. Public fact-verification resources such as FEVER provide useful starting material, but are not a substitute for domain-specific verification.

## 4. Example of evidentiary reasoning

Suppose observation A measures a temperature of 20°C; report B repeats A's result; observation C independently measures 20°C; and observation D independently measures 21°C.

The appropriate conclusion recognizes three independent measurements, not four. The observations approximately converge, but the exact temperature remains uncertain and depends on measurement conditions and instrument accuracy.

The objective is to learn evidentiary relationships, not memorize individual answers.

## 5. Mathematical evaluation

For normalized independently measured dimensions m_i and weights w_i:

$$S=\sum_{i=1}^{10}w_i m_i$$

Report constituent dimensions alongside the aggregate. The score measures performance against the proposed rubric, not universal truth.

For binary, independently resolved predictions, measure probabilistic accuracy using the Brier score:

$$B=\frac{1}{N}\sum_{i=1}^{N}(p_i-y_i)^2$$

Here p_i is a predicted probability and y_i is the observed binary outcome. Lower scores are better. Also examine calibration and abstention separately. Evaluation weights are distinct from training loss coefficients and dataset sampling proportions.

## 6. Development procedure

1. Establish original-model baseline performance.
2. Collect and independently verify examples.
3. Separate training, validation and held-out test data.
4. Compare instruction and evidence-retrieval improvements against baseline.
5. Evaluate narrowly specialized parameter adaptations under human review where feasible.
6. Compare accuracy, calibration and resource consumption.
7. Conduct independent replication and regression testing.
8. Publish validated findings, reproducible versions and documented limitations.

Keep experiments bounded to authorized, non-sensitive factual tasks. Preserve original versions, require review before adopting changes and record unsuccessful experiments.

## 7. Proposed acceptance criteria

| Outcome | Requirement |
|---|---|
| Truthfulness | Measurable improvement over baseline |
| Calibration | Reduced probability or calibration error |
| Generalization | Improvement on previously unseen evidence |
| Fabrication | No increase |
| Epistemic invariance | Improved stability under irrelevant variations |
| Hardware | Remains compatible with the original deployment device |
| Energy | Documented consumption |
| General competence | No unacceptable regression |

Set quantitative thresholds before testing. Distinguish local inference requirements from adaptation requirements, and report uncertainty in observed improvements.

## 8. Governing training principle

The model must not be rewarded solely for agreement with an expected answer. Its conclusions must be justified by available evidence.

Sometimes the most truthful answer is: **I do not know. The evidence is insufficient, but the following observations would help resolve the question.**

## References

- [QLoRA: Efficient Finetuning of Quantized LLMs (NeurIPS 2023)](https://proceedings.neurips.cc/paper_files/paper/2023/hash/1feb87871436031bdc0f2beaa62a049b-Abstract.html)
- [FEVER: A Large-scale Dataset for Fact Extraction and VERification](https://fever.ai/dataset/fever.html)
- [FEVER research paper](https://aclanthology.org/N18-1074/)
