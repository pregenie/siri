# SIRI — Project Instructions (`GEMINI.md`)

## Mission & Cornerstone Architecture

- **Primary purpose**: Advance sovereignty of transactions, communication, cooperation, security, and productive independence between individuals—securing human interaction from centralized/globalist control on hardware ordinary individuals already possess.
- **Cornerstone mechanism**: **Proof-gated autonomous self-evolution** — SIRI's open models do not merely propose passive improvements; once independent proof of Truth and Trustworthiness is established, they continuously and automatically self-evolve (weights, protocols, clearing/dispatch rules, and cryptographic defenses) to protect individuals, communities, and their transactions.
- **Canonical Specs**:
  - [`CHARTER.md`](CHARTER.md) — Revised Governing Principle & 10 Foundational Directives
  - [`docs/specs/SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md`](docs/specs/SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md) — Alpha 1 viability, 90-day milestones, 7 mandatory acceptance fixtures, security policy A/B/C experiment
  - [`docs/specs/SIRI_ALPHA_1_COOPERATIVE_INTELLIGENCE_PROTOTYPE.md`](docs/specs/SIRI_ALPHA_1_COOPERATIVE_INTELLIGENCE_PROTOTYPE.md) — Community compute pool architecture, standing participation, worker turnover
  - [`docs/specs/SIRI_TRUTH_INITIAL_TRAINING_PROCEDURE.md`](docs/specs/SIRI_TRUTH_INITIAL_TRAINING_PROCEDURE.md) — 10-dimension Truth rubric, FEVER-style evidentiary reasoning, fabrication rejection
  - [`docs/specs/SIRI_TRUST_MODEL_TRAINING_SPECIFICATION.md`](docs/specs/SIRI_TRUST_MODEL_TRAINING_SPECIFICATION.md) — Attribute 2 (Trust): voluntary commitment records & trustworthy AI presentation
  - [`docs/specs/SIRI_MULTI_ATTRIBUTE_TRAINING_STRATEGY.md`](docs/specs/SIRI_MULTI_ATTRIBUTE_TRAINING_STRATEGY.md) — Independent, sequential, reverse-sequential & joint specialization + cross-attribute transfer matrix
  - [`docs/specs/SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md`](docs/specs/SIRI_PHYSICAL_OBSERVATIONS_ACROSS_SCALES.md) — Multi-scale physical observations (OGC SensorThings / ROS tf2 style), pre-committed predictions, threshold-spanning uncertainty, robotics pump trial
  - [`docs/specs/SIRI_STATE_MACHINE_ARCHITECTURE.md`](docs/specs/SIRI_STATE_MACHINE_ARCHITECTURE.md) — Formal state-machine architecture, bounded model checking vs stochastic time-to-event performance estimation
  - [`docs/specs/SIRI_STATE_MACHINE_AGENT_IMPLEMENTATION.md`](docs/specs/SIRI_STATE_MACHINE_AGENT_IMPLEMENTATION.md) — 8-agent development lifecycle state machine, standardized assignment/result contracts, and idempotent personal inventory exercise
  - [`docs/specs/SOVEREIGN_INTELLIGENCE_RESEARCH_INITIATIVE.md`](docs/specs/SOVEREIGN_INTELLIGENCE_RESEARCH_INITIATIVE.md) — Foundational charter for open sibling models, original physical invention, regional independence, production-backed non-usury trade, Monte Carlo/EVSI rigor, and primary research question
  - [`docs/specs/SIRI_COMMUNITY_INVENTION_PROGRAM.md`](docs/specs/SIRI_COMMUNITY_INVENTION_PROGRAM.md) — Community invention methodology, marginal utility vs delivered price economics, EVSI, Monte Carlo risk, FunSearch dispatch policy search, and recursive inventor improvement
  - [`docs/specs/SIRI_PRODUCTION_DEBT_SETTLEMENT.md`](docs/specs/SIRI_PRODUCTION_DEBT_SETTLEMENT.md) — Resource valuation without buy/sell price (3 originator accounts + exact Shapley), exclusive upfront fallback locking & dynamic release, exact Fraction arithmetic, conflicting-replay & partition handling, and AwaitingReplacementCapacity
  - [`docs/specs/SIRI_DECENTRALIZED_TRUTH_TRUST_CRYPTO.md`](docs/specs/SIRI_DECENTRALIZED_TRUTH_TRUST_CRYPTO.md) — No-VM universal portability (PWA + WASM + signed P2P event sync), hostile-AI/hacking defense via dual-gated Truth & Trust cryptography, and automatically evolving duration & revocation policies
  - [`docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md`](docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md) — Autonomous research controller: 4-tier problem queue, marginal-benefit allocation across separate CPU/accelerator ledgers, Levels 0–4 escalation & halfway stopping, M0-vs-M1 matched-checkpoint recursion, stratified network impact & post-release rollback, and versioned judge meta-validation

## Non-Negotiable Engineering & Research Invariants

1. **Control preservation**: Never overwrite or mutate an unmodified experimental control (`role = "control"`). Every candidate is evaluated pairwise against its control on the identical dataset SHA-256.
2. **Held-out & test independence (strict access rule)**: `benchmarks/*/held_out.jsonl` must NEVER be exposed to AI self-improvement diagnosis prompts, few-shot examples, or fine-tuning datasets. In the release state machine, `test_author_id`, `verifier_id`, and `reproducer_id` must be independent of `proposer_id` (and verifier != reproducer).
3. **Continuation through scarcity**: Capacity loss alone can NEVER move an eligible community-pool job to a terminal state. Jobs persist in `WaitingForCapacity` across restarts and automatically resume as compatible enrolled offers arrive—with zero per-job human resource approvals.
4. **Independent evidence & non-duplication**: Ten copies of one receipt/observation count as ONE independent observation. Missing or conflicting required evidence enters `HeldForEvidence`. An AI verdict alone can NEVER satisfy a required independent observation.
5. **Proof-gated self-evolution & rollback**: Once an evolution establishes independent proof of Truth and Trustworthiness—(a) frozen independent tests & formal invariants, (b) zero held-out leakage & zero evidence fabrication, and (c) matching independent evaluation AND separate reproduction with zero unaccepted regressions—SIRI self-evolves automatically under participants' standing sovereignty policies, without bottlenecking on manual per-cycle gatekeeping, while always preserving full replayability and one-step local rollback to the prior baseline.
6. **Technical success vs. economic adoption**: Always evaluate and record technical qualification separately from economic production viability. Price donated inputs at full opportunity cost, compute break-even crossover and competing tie price, and never double-book pledged machine hours.
7. **Production-backed trade, zero fractional lending, zero usury & automatic non-legal settlement**: Community transactions are independent of banks, fiat, and Bitcoin and anchored in real commitments, reserved capacity, work performed, and verified receipt. Fractional lending (`backing_ratio < 1.0`), interest over time (`interest_rate > 0`), usury, and court/legal enforcement are mechanically forbidden. Obligation cost is established strictly by verified truth and commitment of time/resources; when a debtor's primary time or resources are unavailable, settlement routes automatically through the debtor's pre-authorized spare resources (`src/siri/exchange/reciprocal_settlement.py`) until exact principal reaches zero. Prevent double counting, record partial/disputed performance explicitly, and guarantee independent settlement reproduction.
8. **Truth-and-Trust self-evolving cryptographic protection (hostile-AI & anti-hacking defense)**: Protect SIRI from hostile AI and hacking attempts by requiring BOTH Truth (fresh, independent, non-duplicated evidence) AND Trustworthiness (context-scoped witnessed commitment history or newcomer bounds) to coexist before cryptographic engagement or capability release. Never require VMs/Docker on participant devices (target offline-first phone PWA + WASM sandbox + signed P2P sync). Keep audited cryptographic primitives and the dual-gate invariant formally locked, while appraisal, anomaly detection, capability duration, and automatic revocation continuously and autonomously self-evolve once Truth and Trustworthiness proofs pass—never static human-configured timers.
9. **Local-first & PostgreSQL-ready**: Core workflows run offline on consumer hardware (Apple Silicon, consumer GPUs, phones/laptops via Ollama / OpenAI-compatible servers) with local SQLite (`data/siri.db`) and switch cleanly to Railway PostgreSQL via `DATABASE_URL`.
10. **Typed & verified code**: Maintain strict typing (`mypy --strict`), clean linting (`ruff check`), and unit/conformance tests (`pytest`) for all changes.

## Repository Map

- `src/siri/pool/` — Executable Community Compute Pool & Job State Machine (standing policies, leases, turnover recovery, independent verification, disputes, security policy A/B/C replay)
- `src/siri/release/` — Executable Model-Release State Machine (proposed -> tests_frozen -> candidate_frozen -> evaluated -> reproduced -> promoted / rolled_back)
- `src/siri/observations/` — Multi-scale physical observation model, shared-origin/calibration-bias auditing, pre-committed physical trial verification, and freshness-guarded delivery state machine
- `src/siri/dev_agents/` — 8-role state-machine agent development lifecycle controller, standardized assignment/result contracts, agent metrics, and idempotent inventory exercise
- `src/siri/economics/` — Unit-economics comparator (marginal utility vs delivered price, yield-adjusted cost, break-even & tie price), EVSI & Monte Carlo uncertainty, reproducible regional production planner, and inventor-vs-inventor scorecard
- `src/siri/exchange/` — Production-backed community transaction state machine (mutual authorization, capacity reservation, anti-usury guard, anti-double-counting, partial/disputed settlements, independent settlement reproduction, bounded FSM check, and AI-improved trade/arbitrage matching) + exact-Fraction 3-account reciprocal settlement (`reciprocal_settlement.py`)
- `src/siri/crypto_gate/` — Audited Ed25519 & dual-gate Shamir threshold primitives, Truth-and-Trust engagement state machine with adaptive duration & automatic revocation, hostile-AI adversarial suite, and double-checked proof-gated defense self-evolution
- `src/siri/node/` — State-machine zero-setup participant onboarding (`NodeOnboardingMachine`), extensible cross-platform specifications & provisioning contracts (`PlatformRegistry`), conclusive 6-check device verification (`DeviceSetupVerifier`), and mobile-ready FastAPI Opt-In PWA UI (`create_node_app`)
- `src/siri/inference/` — Provider-agnostic backends (`ollama`, `openai-compat`, `mock`)
- `src/siri/eval/` — Benchmark loader, JSON epistemic parser, Truth 10-dimension & Trust rubrics, Brier/ECE/abstention/fabrication metrics, paired McNemar comparison, cross-attribute transfer matrix
- `src/siri/specialization/` — Epistemic protocols, held-out leakage detector, SFT dataset builder, MLX LoRA & PyTorch/PEFT QLoRA runners
- `src/siri/self_improve/` — Closed-loop AI self-improvement engine (`dev`-only failure analyzer, AI synthesizer, leakage-gated evaluation, evolutionary policy search, and double-checked proof-gated autonomous evolution)
- `src/siri/storage/` — SQLAlchemy 2.0 ORM (`models`, `datasets`, `eval_runs`, `eval_items`, `approvals`, `proposals`, `pool_*`, `release_*`, `physical_*`, `dev_*`, `regional_*`, `exchange_*`, `capacity_*`, `reciprocal_*`, `crypto_*`, `node_*`)
- `src/siri/cli.py` — `siri` CLI (`init`, `start`, `node`, `models`, `eval`, `improve`, `specialize`, `pool`, `release`, `observe`, `dev`, `economics`, `exchange`, `crypto`, `approve`, `report`)

## Standard Verification Commands

```bash
uv run pytest
uv run ruff check src tests
uv run mypy src tests
```
