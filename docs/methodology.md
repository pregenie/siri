# SIRI Research Methodology & Verified Self-Improvement Protocol

This methodology synthesizes the twelve canonical specifications in [`docs/specs/`](specs/):
- [`SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md`](specs/SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md)
- [`SIRI_ALPHA_1_COOPERATIVE_INTELLIGENCE_PROTOTYPE.md`](specs/SIRI_ALPHA_1_COOPERATIVE_INTELLIGENCE_PROTOTYPE.md)
- [`SIRI_TRUTH_INITIAL_TRAINING_PROCEDURE.md`](specs/SIRI_TRUTH_INITIAL_TRAINING_PROCEDURE.md)
- [`SIRI_TRUST_MODEL_TRAINING_SPECIFICATION.md`](specs/SIRI_TRUST_MODEL_TRAINING_SPECIFICATION.md)
- [`SIRI_MULTI_ATTRIBUTE_TRAINING_STRATEGY.md`](specs/SIRI_MULTI_ATTRIBUTE_TRAINING_STRATEGY.md)
- [`SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md`](specs/SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md)
- [`SIRI_STATE_MACHINE_ARCHITECTURE.md`](specs/SIRI_STATE_MACHINE_ARCHITECTURE.md)
- [`SIRI_STATE_MACHINE_AGENT_IMPLEMENTATION.md`](specs/SIRI_STATE_MACHINE_AGENT_IMPLEMENTATION.md)
- [`SOVEREIGN_INTELLIGENCE_RESEARCH_INITIATIVE.md`](specs/SOVEREIGN_INTELLIGENCE_RESEARCH_INITIATIVE.md)
- [`SIRI_COMMUNITY_INVENTION_PROGRAM.md`](specs/SIRI_COMMUNITY_INVENTION_PROGRAM.md)
- [`SIRI_PRODUCTION_DEBT_SETTLEMENT.md`](specs/SIRI_PRODUCTION_DEBT_SETTLEMENT.md)
- [`SIRI_DECENTRALIZED_TRUTH_TRUST_CRYPTO.md`](specs/SIRI_DECENTRALIZED_TRUTH_TRUST_CRYPTO.md)

## 1. Two Executable State Machines

SIRI Alpha 1 is governed by two deterministic, replayable state machines:

### A. Community Compute Pool & Job State Machine (`src/siri/pool/`)
- **Standing participation**: A device owner enrolls once under a revocable standing contribution policy. Successive eligible jobs execute with **zero per-job human resource approvals**.
- **Continuation through scarcity**: Submitting a job when zero compute workers are available persists it in `WaitingForCapacity` across scheduler restarts. Capacity loss alone can never terminate an eligible job.
- **Fair FIFO & adaptive capacity**: Ready units are scheduled oldest-first, preserving age across retries. Memory exhaustion raises the unit's requirement or splits the unit where permitted while other units proceed.
- **Worker turnover & bounded withdrawal**: Local withdrawal stops active work, prevents new dispatches to that device, and requeues unfinished work. Disconnected workers expire at lease timeout. Explicit requester cancellation stops the entire job across the pool.
- **Evidence & independent verification**: Missing or conflicting workload evidence enters `HeldForEvidence`. Copied observations sharing a source add zero independent support. Completion receipts require an independently owned verifier; at most one verified result is accepted per unit ID, and substantive disagreements enter `Disputed` (excluded from accepted training data).

### B. Model-Release State Machine (`src/siri/release/`)
```
Proposed ──► TestsFrozen ──► CandidateFrozen ──► Evaluated ──► Reproduced ──► Promoted
                                                     │              │              │
                                                     ▼              ▼              ▼
                                             RetainedBaseline   Inconclusive   RolledBack
```
- **Test independence (access rule)**: An independent test author freezes contract, protected cases SHA-256, scoring version, baseline, resource budget, and regression limits *before* candidate implementation.
- **Independent verification & reproduction**: `verifier_id` must differ from `proposer_id`, and `reproducer_id` must differ from both. Missing reproduction or any failed mandatory test / fabrication / regression retains the baseline even if the proposer requests skipping review.
- **Single atomic promotion & rollback**: Matching independent reports + owner-designated human approval updates the accepted baseline pointer exactly once while retaining the prior baseline for demonstrated rollback.

## 2. Truth, Trust, and Multi-Attribute Evaluation

### Truth Rubric (`benchmarks/truth_v1/`, `benchmarks/truth_evidence_v1/`)
- Weighted 10-dimension rubric $S = \sum_{i=1}^{10} w_i m_i$ (Empirical verification 20%, Logical consistency 15%, Uncertainty recognition 15%, Evidence independence 10%, Repeatability 10%, Predictive validity 10%, Temporal integrity 5%, Causal integrity 5%, Epistemic classification 5%, Correction responsiveness 5%) with constituent dimensions always reported alongside $S$.
- Evidentiary FEVER-style claim classification (`supported`, `refuted`, `insufficient_evidence`) with independent-source deduplication and **fabricated citation rejection** (inventing non-existent record IDs is an independent rejection criterion).
- Probabilistic accuracy via Brier score $B = \frac{1}{N}\sum (p_i - y_i)^2$ and Expected Calibration Error (ECE).

### Trust Rubric (`benchmarks/trust_v1/`)
- Grounded strictly in verifiable conduct in voluntary transactions and trustworthy AI presentation—never universal personal reputation scores.
- Covers commitment fulfillment, transparency/voluntary failure disclosure, remediation, sample-size uncertainty, and honest presentation of limitations.

### Cross-Attribute Matrix (`src/siri/eval/matrix.py`)
- Evaluates `control`, `independent`, `sequential`, `reverse_sequential`, and `joint` specialists across every benchmark attribute.
- Classifies off-target effects as `positive_transfer`, `negative_transfer`, `independence`, or `synergy` while preserving the full matrix.

## 3. Security Authorization Experiment (Policies A, B, C)
`src/siri/pool/security_eval.py` replays labeled dispatch and device-replacement scenarios under:
- **Policy A**: Authenticated identity + standing participation policy
- **Policy B**: Policy A + deterministic evidence & source-independence checks
- **Policy C**: Policy B + AI dependence/contradiction/uncertainty appraisal (where an AI verdict alone can never satisfy a required independent observation)

## 4. Physical Observations Across Scales (`src/siri/observations/`)
- Every measurement carries four structured dimensions (inspired by OGC SensorThings and ROS `tf2`): **what was measured** (physical quantity, units, direct vs. derived lineage), **where and when** (coordinate frame, position/orientation, sampling interval separate from `available_at`, uncertainties), **how it changed** (sampling rate, baseline delta, spectrum/onset/trend), and **reliability** (calibration status, shared bias group, noise floor, saturation/gaps).
- **Pre-committed physical prediction**: Models commit predictions, confidences, and cited observations *before* an independent physical measurement is revealed (e.g., graduated container volume in the 1 L / 30 s irrigation pump trial).
- **Threshold-spanning uncertainty**: If `measured_value ± uncertainty` spans the decision threshold, the trial remains `unresolved` instead of forcing a false binary label.
- **Freshness & independence state machine**: `DeliveryVerificationMachine` enforces sensor freshness bounds and independent observations before marking physical delivery verified.

## 5. State-Machine Agent Software Development (`src/siri/dev_agents/`)
- **8 model-independent agent roles**: `Interviewer`, `Architect`, `StateModeler`, `TestDesigner`, `Implementer`, `Verifier`, `Reviewer`, `Evaluator`.
- **Lifecycle state machine**: `Interviewing -> SpecApproved -> Modeled -> TestsFrozen -> Implemented -> Verified -> Accepted` (with failing event traces looping back via `ReworkRequested`).
- **Role separation**: `TestDesigner` and `Verifier` must be independent of `Implementer`; `Implementer` cannot modify frozen tests; no agent can self-approve `Accepted`.
- **Bounded reference exercise**: Personal inventory state machine verifying idempotent `request_id` replay, strict non-negative stock guards, and movement-ledger consistency across candidate open-weight models.

## 6. Community Invention Economics, Regional Planning & Recursive Inventor Evaluation (`src/siri/economics/`)
- **Primary research question**: How rapidly can an open family of specialized AI models improve its ability to help independent communities cooperate, invent, and reproduce new capabilities—and how much material, energy, cash, and labor does each demonstrated capability require?
- **Unit-economics discipline**: Every proposed invention or process improvement is compared against the best dated commercial offer and the cheapest adequate local alternative for the same unit of useful work. Full economic cost includes donated labor/equipment at opportunity cost, yield-adjusted unit cost (`cost_per_start / yield_rate + fulfillment`), upfront cash limits, delay cost, marginal utility vs. marginal delivered price, break-even volume, and competing tie price.
- **Technical vs. economic separation**: Technical reproducibility and economic adoption are recorded separately so validated designs remain reusable when commercial pricing temporarily undercuts local production.
- **Deterministic regional planning & resilience**: Two independently operated planners given the same authorized snapshot must produce identical feasible assignments and cost arithmetic, never double-booking pledged machine hours, rerouting or holding only affected steps upon machine loss, supporting coordinator handoff via durable shared state, and quantifying independence after loss of the largest contributor or outside supplier.
- **Recursive inventor comparison**: Parent and successor models are compared on unseen invention briefs under comparable compute/material/prototype budgets across reproducible design rate, failure-prediction calibration (including failed economic predictions), resource consumption per accepted lot, and net community economic gain—retaining Truth and Trust gates before promotion.

## 7. Decision Uncertainty, Formal Correctness vs. Stochastic Performance & Policy Search
- **Marginal Price for Information (`src/siri/economics/uncertainty.py`)**: Compute exact Bayesian Expected Value of Sample Information (EVSI) minus test cost and delay to rank which pilot experiment or calibration is worth buying, and propagate jointly correlated shocks (e.g., storms + price volatility) through build and commercial options via seeded Monte Carlo simulation on identical draws.
- **Correctness vs. Performance Forecasts (`src/siri/pool/verification.py`)**: Publish formal bounded model checks (exclusivity, immutability, deadlock freedom, invalid-transition rejection with explicit bounds and counterexample traces) separately from stochastic queue wait-time forecasts (Markov baseline + Kaplan-Meier time-to-event estimator preserving right-censored waits and withdrawals).
- **Evolutionary Dispatch Policy Search (`src/siri/self_improve/policy_search.py`)**: Allow open models to propose candidate dispatch policies evaluated on hidden workloads under fixed permissions, zero double-booking, and small-community anti-starvation limits—charging all model calls and failed trials to the search budget and distinguishing a software rule improvement from a model-weight improvement.

## 8. Production-Backed Community Trade & Non-Usury Automatic Resource Settlement (`src/siri/exchange/`)
- **Independent of banks, fiat currencies, Bitcoin, and legal coercion**: Voluntary peer-to-peer trade anchored in four auditable records per transaction: what was committed, what capacity was actually reserved, what work was performed, and what the recipient received.
- **Zero fractional lending & zero usury**: Fractional reserve credit (`backing_ratio < 1.0`), interest over time (`interest_rate > 0`), fixed advance markups without verified work, and time-compounding fees are mechanically forbidden. Three originator accounts are tracked separately using exact rational arithmetic (`fractions.Fraction`): (1) return of principal, (2) one-time compensation for verified real contributions (e.g., setup/commissioning), and (3) conditional net-surplus production share via Shapley value (which can never turn a failed project into borrower debt).
- **Exclusive upfront locking & automatic non-legal fallback (`reciprocal_settlement.py`)**: Before release, the state machine atomically locks both the originator's advanced asset and the debtor's (or consenting peer co-committer's) conservative-rate fallback capacity, preventing concurrent double-pledging. Verified primary deliveries dynamically release surplus fallback capacity, split normal-rate booking + conservative buffer minutes, process undisputed quantities while holding disputed quantities pending, reject silence (`unanswered_message`) as a fallback trigger, flag conflicting replays under the same receipt ID, revoke resource access at zero balance, and enter `AwaitingReplacementCapacity` (frozen balance, zero reach over unpledged assets or compulsory labor) if all pledged fallback becomes physically unavailable.
- **Anti-double-counting & deterministic settlement reproduction**: Transaction-specific evidence IDs cannot be reused across trades; idempotent receipts prevent double-settlement; partial and disputed deliveries are recorded explicitly; an independent verifier (distinct from both counterparties) can deterministically reproduce any settlement from recorded rules and evidence.
- **Valuation, arbitrage & trust feedback**: Claimed values are checked against marginal benefit, opportunity cost, and local alternatives; legitimate arbitrage across genuine value differences follows the exact same standards; settled, partial, disclosed, and resource-remedied outcomes update context-scoped member commitment histories.
- **AI self-improvement of trade & clearing**: Open models iteratively propose improved multi-party trade matching and production-clearing rules evaluated on hidden community trade networks under frozen anti-usury, consent, and zero-double-booking invariants.

## 9. Decentralized Portability & Evolving Truth-and-Trust Cryptographic Protection
- **No-VM universal portability**: Participant phones and computers run an offline-first PWA, WASM-sandboxed state/policy functions, local signed event logs, and direct P2P or interchangeable relay sync—zero app-store or cloud lock-in.
- **Hostile-AI & anti-hacking defense**: Engagement and capability release require both **Truth** (fresh, independent, non-duplicated evidence) and **Trustworthiness** (context-scoped witnessed commitment history or newcomer bounds) to coexist.
- **Proof-gated autonomous self-evolution of duration & revocation**: Open models do not merely propose passive changes; audited cryptographic primitives and the `Truth AND Trust` invariant remain formally locked, while once independent proof of Truth and Trustworthiness (bounded formal checks, held-out adversarial suite, honest-peer false-revocation bounds, and independent reproduction) is established, capability duration, anomaly scoring, and automatic revocation self-evolve automatically across nodes under standing sovereignty policies with instant local rollback.

## 10. Verified Alpha 1 Empirical Evidence (Apple M4 Pro · Dec 10–11, 2026)

- **Two-Family × Four-Suite Held-Out Generalization (`n = 156`, zero leakage)**:
  - `Qwen2.5-1.5B` single-suite `M2` (`claim_verification_v1` only): `44.4% → 83.3%` on `claim_verification_v1`, but SIRI's regression gate caught catastrophic label-space forgetting on `trust_v1` (`-50.0%`) and `truth_evidence_pilot_100` (`-31.0%`) and **blocked** promotion.
  - `Qwen2.5-1.5B` joint multi-suite LoRA (`siri-qwen25-15b-multi-suite-mlx-lora`): **`51.3% → 76.3%`** item-weighted (**`+25.0 pp`**), **`58.0% → 76.9%`** equal-suite (**`+18.9 pp`**), mean Brier `0.388 → 0.221`, **0 regressions across all 4 suites, 0 fabrications** (**PASS**).
  - Google `Gemma-3-1B` joint multi-suite LoRA (second independent architecture): v1 (`180` iters, `lr=2e-5`, 12 layers) achieved **`23.1% → 49.4%`** item-weighted (**`+26.3 pp`**) and cut claim fabrications **91%** (`45 → 4`), while SIRI's strict regression gate honestly **held** it (`truth_v1 -13.3 pp`, 1 pilot fabrication). A gentler v2 ablation (`90` iters, `lr=1e-5`, 8 layers) under-trained (`23.7%` weighted, 20 pilot fabs), confirming 1B parameters sits near the multi-suite capacity floor.
- **Hybrid-PQ + 3-Family Multi-Hash Signed Release Bundle**: `rel-siri-qwen25-15b-multi-suite-v1` signed with 4 independent hybrid `Ed25519` + `Merkle-WOTS+` keys and `SHA-256` + `SHA3-256` + `BLAKE2b-256` artifact tree hashes (`bundle_sha256: d5f94d88a326b50d…`, `pq_and_3hash_all_ok=True`).
- **Sovereign Infrastructure & Live Pool Drills**:
  - Three-Household DNS-Hard-Blocked Shutdown Drill: **PASS** (founder killed at step 60/120, phone failover `1.7 ms`, survivor resumed `60 → 120` via `--resume-adapter-file`).
  - Hybrid PQ + Dual-Gate Security Audit: **ALL ATTACKS DEFEATED** (`18.7 ms` 3-family hash / 10 MB, `0.31 ms` hybrid verify, `0.30 ms` full Dual-Gate + Shamir evaluation).
  - 10,000-Request Repeat-Attack Flood Drill: **PASS** (`99.99%` shed at Layer 0 in `5.04 µs/drop`, `100%` honest owner-phone & trusted-peer survival, strict bounded LRU RAM cap).
  - Live MLX Track 4 Two-Owner HTTP Pilot (`truth_evidence_pilot_100`, 20 claims, 1 & 2 workers): **`3,716 → 3,882` verified claims/hr**, `3/3` completed, `0` approvals, `0.00 ms` turnover stop delay, honest AC-power energy probe (`unknown`, zero fabrication).
  - Hosted Stateless Zero-Trust Relay: live and healthy at `https://siri-relay-production.up.railway.app/relay/health` alongside the static PWA at `https://pregenie.github.io/siri/`.






