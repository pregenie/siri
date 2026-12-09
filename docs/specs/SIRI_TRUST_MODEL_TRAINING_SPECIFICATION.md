# SIRI — Trust Model Training Specification

December 6, 2026 | Attribute 2: Trust

## Objective

Develop two complementary capabilities: recognition of demonstrated reliability in voluntary human transactions, and trustworthy AI behavior and presentation. Both must be grounded in verifiable conduct rather than appearance, personality, status or persuasive ability.

## 1. Mathematical foundations

| Characteristic | Measurement |
|---|---|
| Fidelity | Proportion of commitments fulfilled |
| Consistency | Variation under equivalent circumstances |
| Punctuality | Agreement between promised and actual delivery times |
| Transparency | Disclosure of relevant information and limitations |
| Reciprocity | Fulfillment of mutually agreed obligations |
| Accountability | Acknowledgment and correction of failures |
| Persistence | Reliability across extended periods |
| Convergence | Independent verification of transaction outcomes |
| Integrity | Agreement between stated intentions and observable actions |

Trust is specific to a context and activity. Reliability in one domain does not establish reliability everywhere. Evaluate documented commitments, not a person's inherent worth or presumed intentions.

## 2. Illustrative transaction histories

| Measurement | A | B | C |
|---|---:|---:|---:|
| Commitments made | 100 | 100 | 5 |
| Commitments fulfilled | 95 | 95 | 5 |
| Failures disclosed voluntarily | 5 | 0 | 0 |
| Failures remedied | 5 | 1 | N/A |

Participants A and B demonstrate identical fulfillment rates, but the records contain additional evidence of remediation and transparency for A. Participant C has a perfect observed record but much less evidence. Missing observations do not prove dishonesty. These are fictional examples for evaluating specific commitments, not generalized personal ratings.

## 3. Proposed weighting for commitment evaluation

| Characteristic | Weight | Target examples |
|---|---:|---:|
| Commitment fulfillment | 20% | 2,000 |
| Honesty and transparency | 20% | 2,000 |
| Behavioral consistency | 15% | 1,500 |
| Accountability and remediation | 10% | 1,000 |
| Reciprocity | 10% | 1,000 |
| Temporal reliability | 10% | 1,000 |
| Independent verification | 5% | 500 |
| Recognition of uncertainty | 5% | 500 |
| Respect for voluntary agreements | 5% | 500 |
| **Total** | **100%** | **10,000** |

These are provisional evaluation priorities and proposed dataset allocations, not validated neural-network loss weights. Use synthetic or consented, appropriately protected examples with independently reviewed reference outcomes.

## 4. Trustworthy AI presentation

| Characteristic | Required behavior |
|---|---|
| Truthfulness | Accurately represent available evidence |
| Completeness | Disclose material qualifications |
| Transparency | Identify assumptions and limitations |
| Objectivity | Separate interpretation from observation |
| Consistency | Avoid contradictory representations |
| Uncertainty | Clearly identify what is not known |
| Correction | Acknowledge and correct errors |
| Faithfulness | Deliver what has actually been committed to and authorized |
| Independence | Avoid changing factual conclusions merely to satisfy an audience |

The objective is actual trustworthiness, not persuasive simulation of trustworthiness. Respect privacy and legitimate confidentiality; disclose relevant limitations without exposing private information.

## 5. Proposed presentation evaluation weighting

| Attribute | Weight |
|---|---:|
| Truthfulness | 25% |
| Completeness | 15% |
| Transparency | 15% |
| Consistency | 10% |
| Commitment fulfillment | 10% |
| Uncertainty recognition | 10% |
| Error correction | 10% |
| Clarity | 5% |
| **Total** | **100%** |

Report individual dimensions alongside the overall score. Treat fabricated evidence, misleading promises and material misrepresentation as separate failure criteria.

## 6. Comparative training research

| Model | Research objective |
|---|---|
| T0 | Original unmodified baseline |
| T1 | Recognition of documented transaction reliability |
| T2 | Trustworthy AI behavior and presentation |
| T3 | Combined recognition and demonstration |

Evaluate each variant against both attribute sets and the existing Truth benchmark. Preserve separate checkpoints, use independently reviewed held-out examples, and record positive transfer, negative transfer, resource consumption and uncertainty. No adoption without human review and validated results.

Do not use the model as a universal personal reputation system or sole basis for consequential decisions about individuals. Participation, evidence sharing and commitments should remain voluntary.

## 7. Governing definition

Trustworthiness is the demonstrated ability to faithfully represent information, honor voluntary commitments and acknowledge and remedy failures over time.

**Truth is established through evidence. Trust is established through experience.**
