# SIRI — Multi-Attribute Training Strategy

December 6, 2026 | Companion to the SIRI Truth initial training procedure

## Objective

Train independently, evaluate independently, and investigate combined training. Determine whether specialized attributes reinforce or interfere with one another through controlled, human-reviewed experiments on benign factual and cooperative tasks.

## 1. Independent specialization

Begin with identical copies of the original open model, preserving the baseline.

| Model | Specialized objective |
|---|---|
| M0 | Unmodified reference model |
| M1 | Truth and empirical verification |
| M2 | Trust and fulfilled commitments |
| M3 | Calibration and uncertainty |
| M4 | Temporal reasoning and pattern recognition |
| M5 | Combined attributes |

Each specialist should have separately versioned adaptations and independently maintained evaluation datasets.

## 2. Cross-attribute evaluation

Evaluate every specialist against every attribute, not merely its own training objective.

The following values are hypothetical examples, not experimental measurements:

| Model | Truth | Trust | Uncertainty | Temporal reasoning |
|---|---:|---:|---:|---:|
| Baseline | 70% | 65% | 60% | 72% |
| Truth trained | 85% | 72% | 75% | 74% |
| Trust trained | 74% | 87% | 65% | 78% |
| Uncertainty trained | 79% | 69% | 89% | 72% |
| Combined | 88% | 89% | 86% | 83% |

- **Positive transfer:** specialization improves another attribute.
- **Negative transfer:** specialization degrades another attribute.
- **Independence:** specialization has little measurable effect on another attribute.
- **Synergy:** combined specialization yields benefits beyond individual training under comparable conditions.

## 3. Truth and trust relationships

- Truth concerns the validity of a proposition.
- Truthfulness concerns accurate representation of evidence, knowledge and uncertainty.
- Trustworthiness concerns demonstrated reliability over time.
- Trust concerns justified expectations of future reliability.

An incorrect statement can be made honestly; a correct statement alone does not establish trustworthiness. Use voluntary, non-sensitive or synthetic commitment records, not generalized personal reputation scores.

## 4. Comparative training strategies

| Strategy | Research comparison |
|---|---|
| Independent | Separate attribute-specific adaptations |
| Sequential | Truth followed by trust |
| Reverse sequential | Trust followed by truth |
| Joint | Both attributes considered simultaneously |

Training order may affect interference or forgetting. Joint training can introduce competing objectives as well as positive transfer. Compare against the unchanged baseline and use comparable data and resource budgets. Report uncertainty and negative results.

## 5. Preserving specialization

Investigate separate LoRA adapters where supported to preserve the original checkpoint and enable independent comparison and replacement of each specialization. Adoption requires human approval and independent evaluation. Document compatibility, memory, energy and performance costs.

## 6. Long-term attribute interaction matrix

Extend the research to truth, trust, cooperation, economics, engineering and efficiency, with independently evaluated objectives appropriate to each domain.

**Research question:** Does improving one fundamental attribute produce measurable benefits or regressions across other attributes, and which combinations support reliable and resource-efficient performance?

Preserve the full evaluation matrix, rather than relying on a single aggregate score, and retain the ability to revert unsuccessful adaptations.
