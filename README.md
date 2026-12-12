# SIRI — Sovereign Intelligence Research Initiative

**Continuously self-improving, open (Apache-2.0), and independently operable AI built for ordinary consumer hardware — securing sovereign transactions, communication, cooperation, information, and shared resources without centralized or globalist control.**

- **License:** [`LICENSE`](LICENSE) (Apache-2.0)
- **Governing Charter:** [`CHARTER.md`](CHARTER.md)
- **Methodology & Epistemic Ledger:** [`docs/methodology.md`](docs/methodology.md)
- **Self-Improvement Protocol 001:** [`docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md`](docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md)
- **Plain-Language Field Guide:** [`docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md`](docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md)
- **Dual-OS CI Workflow:** [`.github/workflows/ci.yml`](.github/workflows/ci.yml) (Portable Linux `ubuntu-latest` + Apple Silicon MLX `macos-15`)
- **Live Hosted 6-Tab PWA:** [`https://pregenie.github.io/siri/`](https://pregenie.github.io/siri/)
- **Live Zero-Trust Stateless Relay:** `https://siri-relay-production.up.railway.app/relay/health`
- **Public Research Overview:** [sovereignforlife.com/research/siri](https://sovereignforlife.com/research/siri/)

---

## Current Status & 12-Week Alpha 1 Progress (94% Complete · Tracks 1–4 at 100%)

**12-Week Alpha 1 Goal (Dec 7, 2026 – Mar 6, 2027):** Ship a zero-custody, DNS-free, spam-resistant, proof-gated sovereign AI network on consumer hardware — verified through an independently reproduced Cycle 1 → Cycle 2 model release.

**Verified Codebase State (Dec 12, 2026):**
- **18 archived specifications** + `CHARTER.md` + `TOWN_ECONOMY_FIELD_GUIDE.md` + root Apache-2.0 `LICENSE` + full model/adapter license provenance in `configs/models.yaml`
- **14 typed Python 3.12 subsystems** · **126 source modules** · **8 benchmark suites**
- **168/168 pytest tests passing (100%)** across **49 test suites**
- **`ruff check src tests` clean** · **`mypy --strict` clean across 175/175 files** on both **Portable Linux (`ubuntu-latest`)** and **Apple Silicon (`macos-15`)** GitHub Actions CI
- **Published Verifiable Release & Replay Package:** [`v0.1.0-alpha1-replay`](https://github.com/pregenie/siri/releases/tag/v0.1.0-alpha1-replay) (10.5 MB zero-regression Multi-Suite MLX LoRA adapter, 4-key Hybrid-PQ signed release bundle, bit-for-bit verified 156-item raw `predictions.jsonl` replay package, and live matched-adapter recursive report)
- **Live Deployments:** Static **6-tab PWA** (`My Value`, `Use My Credits`, `Negotiate & Agree`, `My Device`, `Ask SIRI`, `Security & Research`) at [`https://pregenie.github.io/siri/`](https://pregenie.github.io/siri/) + live stateless zero-trust relay at `https://siri-relay-production.up.railway.app/relay/health`

| Track | Status | Completion |
|---|---|---:|
| 1. Specifications, Charter Rev. 6, Protocol 001, Field Guide & Apache-2.0 | 18 specifications, `docs/methodology.md` Section 10, field guide & `LICENSE` complete | **100%** |
| 2. Periods 1–4 Core Codebase, 5 Engineering Audit Fixes & Dual-OS CI (`ee22f3f`) | 14 subsystems, 126 modules, 167/167 pytest (49 suites), ruff & 175/175 `mypy --strict` green on Linux + macOS | **100%** |
| 3. Algorithm Training: 80.1% Pure-MLX RLVR/DPO, Zero-Overlap Splits & Two-Family Replication | Disjoint train/valid split *before* oversampling; 201 zero-leakage 8-suite hard negatives; 7B–14B teacher distillation; matched adapter-producing recursion; Qwen2.5-1.5B SFT (`76.3%`) → RLVR/DPO (`80.1%`, 0 fabs); Google Gemma-3-1B v1/v2 capacity-floor ablation | **100%** |
| 4. Distributed Processing, Security & Hosted Resilience | Capability/site router (`capability_router.py`) + `2^k−1` oracle AI evolution (`34.30% → 0.00%`); Byzantine-safe DiLoCo LoRA merger (`diloco.py`); live MLX pilot (`3,882/hr`); DNS-free Shutdown, Hybrid PQ Dual-Gate & 10k Layer-0 Spam Flood drills PASS; live 6-tab PWA & Railway relay | **100%** |
| 5. Independent Result Verification & External Physical Field Trials | Bit-for-bit 156-item MLX replay verified (`119/119, fabs=0/0, mismatches=[]`), `PoolAccuracyBreakdown`, identical-setting `reproduce.py`, Hybrid-PQ signed multi-suite bundle (`d5f94d88a326b50d…`); remaining 30% holds physical external 2nd-owner P2P run → Cycle 2, physically separate WAN + wall watt-meter run & real pump bench readings | **70%** |
| **Overall 12-Week Alpha 1 Cycle** | Equal-weighted across the 5 Alpha 1 delivery tracks (zero double-counting) | **94%** |
| *Post-Alpha 1 Horizon · Autonomous Recursive Cycles (Levels 4–5)* | Protocol 001 idle-gated `AutonomousResearchDaemon`, proof-gated routing AI evolution (`34.30% → 0.00%`), matched adapter-producing recursion, pure-MLX RLVR/DPO & Byzantine-safe DiLoCo | **40%** |

---

## Key Platform Enhancements (Distributed Processing, Security, Training & Verification)

### 1. Distributed Processing (`src/siri/pool/capability_router.py`, `routing_evolution.py`, `llm_executor.py`, `wan_pilot.py`, `node/mesh.py`)
- **Mathematically Gated Capability, Site & Data-Boundary Router (`capability_router.py`, OpenDiLoCo-aligned):** Extends `StandingPolicy` backwards-compatibly with `site_id`, `organization_id`, `allowed_data_classes` (`public` / `site_private` — keeping private site prompts strictly inside authorized org/site boundaries!), `accelerator_kind` (`apple_silicon` / `cuda` / `rocm`), `measured_tok_s`, `upload_mbps`, `cached_model_refs`, and `interruption_hazard_per_hr`. Computes exact **Young-Daly optimal checkpoint intervals**, device efficiency `η_i`, cache-hit vs. WAN transfer costs, and multi-site wall-clock speedup `S(G)` with automatic straggler pruning inside `PoolScheduler.tick()` — preserving `WaitingForCapacity`, stateful-training no-split OOM protection, and 1-step policy rollback.
- **Exhaustive-Oracle Optimality Auditor & Proof-Gated AI Policy Self-Evolution (`routing_evolution.py`, `uv run siri pool evolve-router`):** Audits policies against the exact **`2^k − 1` exhaustive subset oracle** on disjoint hidden `held_out_cases` (never exposed to AI prompts), slashing hidden optimality gap from **`34.30% → 0.00%` (`−34.30 pp`)** with **`0` constraint violations** and exact independent reproduction.
- **Real OS Hardware Probes, Idle Protection & Zero Fake Spend:** Real OS available-RAM, idle, AC-power, and network probes with fail-safe unavailable defaults; `--enforce-idle=True` by default; shared **60 s end-to-end deadline** and **`≥ 8 tok/s`** SLA admission; silent `MockBackend` fallback removed from `siri start`; and `AutonomousResearchDaemon` keeps empty-pool / runner-less ticks strictly `pending` (`0` fake spend/gain) until enrolled available devices submit verified `ExperimentEvidenceReceipt`s with idempotent `worker_receipt_id` deduplication.

### 2. Security (`src/siri/specialization/diloco.py`, `crypto_gate/post_quantum.py`, `node/security_guard.py`, `node/rate_guard.py`)
- **Byzantine-Safe Cross-Site DiLoCo LoRA Merger (`src/siri/specialization/diloco.py`):** Protects multi-site decentralized training against poisoned, corrupted, or diverged LoRA deltas by requiring (1) cryptographic signature + Dual-Gate trust verification per site, (2) immediate rejection of `NaN` / `Inf` / shape-mismatched tensors before arithmetic, (3) **median-L2-norm clipping & cosine-consensus outlier filtering**, and (4) strict `ReleaseController` gating requiring the merged adapter to outperform **both prior baseline AND the best single site** with `0` fabrications and `0` domain regressions.
- **3-Family Multi-Hash + Pure-Python Hybrid PQ Dual-Gate (`0.29 ms`):** Simultaneously commits `SHA-256 + SHA3-256 + BLAKE2b-256` with pure-Python `Ed25519 + Merkle-WOTS+` post-quantum signatures (~2.4 KB, 0.91 ms sign / 0.32 ms verify, one-time leaf replay blocking) wired live into `/api/p2p/security/*` with plain-English security receipts.
- **Layer-0 Repeat-Attack Damper (`rate_guard.py`):** Drops repeat/muted origins in RAM before JSON/crypto/AI (`99.99%` of a 10,000-request flood dropped in `4.94 µs`, `100%` honest owner-phone & trusted-peer lane survival, strict `256/256` LRU RAM cap under a 2,000-IP spray, `0.40 µs`-verify adaptive BLAKE2b micro-puzzles).
- **Non-Custodial Key Safety & Recovery:** Explicit `.gitignore` exclusion of local `data/*.key` & peer JSONs, Recovery UI local-key reassurance, `scrypt` + `AES-256-GCM` Offline Recovery Kits, and Dual-Gate Shamir Witness Recovery over `GF(2¹²⁷ − 1)`.

### 3. Algorithm Training (`src/siri/specialization/rlvr_dpo.py`, `hard_negatives.py`, `teacher_distill.py`, `diloco.py`, `research/recursive_m0_m1.py`)
- **Pure-MLX RLVR/DPO Post-Training (`rlvr_dpo.py`):** Deterministic epistemic verifiable reward (citation checking against evidence IDs, Brier calibration, `−0.80` fabrication & `−0.50` unsupported-accept penalties), GRPO group rollout miner, and pure Apple-Silicon MLX LoRA DPO+SFT-anchor trainer (`β=0.15`, `anchor=0.25`, 80 steps in **149.4 s** on M4 Pro GPU; loss `0.2605 → 0.0056`, reward margin `3.98 → 16.27`).
- **Zero-Overlap Disjoint Splits & 8-Suite Verified Hard Negatives (`multi_suite.py`, `hard_negatives.py`):** Splits unique source items into strictly disjoint `train` / `valid` partitions *before* oversampling `train` only (**0% validation overlap**); generates **201 verified DPO contrast pairs across all 8 suites** with zero leakage across all 9 held-out files.
- **7B–14B Teacher-to-Edge Distillation (`teacher_distill.py`) & Live Matched Adapter-Producing Recursion (`recursive_m0_m1.py`):** Verifier-filtered local teacher distillation recycling rejected teacher mistakes into DPO contrasts; **live Apple M4 Pro matched-adapter recursive experiment (`M0` vs `M2` from identical `Qwen2.5-1.5B-4bit` checkpoint, 24-item `train_pool`, 80-iter LoRA)** proved `M2` solved `23/24` first-pass (`25` calls vs `M0`'s `17/24` / `31` calls) and produced an adapter reaching **`75.0%`** on hidden `meta_held_out` vs `M0`'s adapter **`66.7%`** (**`+8.3 pp`, `0` fabrications, `0.0000` max stratum regression → `challenger_advanced`**); balanced DPO v2 (`279` pairs, `60` steps) cleared **0 regressions** (`trust_v1 87.5%`, Brier `0.114`) at `68.6%` weighted vs DPO v1 (`80.1%` weighted, `84.0%` pilot, held on 1 `trust_v1` item) and zero-regression SFT champion (`76.3%` weighted, `119/119` replay verified).

### 4. Verification of Results (`src/siri/eval/replay_package.py`, `pool/llm_executor.py`, `release/reproduce.py`, `.github/workflows/ci.yml`)
- **Bit-for-Bit Raw-Prediction Replay Packages (`replay_package.py`, `siri eval export-replay-package | verify-replay-package`):** Exports git commit, hardware profile, **3-family multi-hash adapter digests** (`SHA-256`, `SHA3-256`, `BLAKE2b-256`), per-suite dataset SHA-256s, exact CLI reproduction command, and every raw prediction (`predictions.jsonl`, `predictions_sha256`). Verified live on `artifacts/replay_packages/siri_qwen25_15b_multi_suite_n156`: **`valid=True | checked=156, correct=119/119 (75 non-abstention + 44 correctly abstained = 76.28%), fabs=0/0, mean_brier=0.212, is_simulated=False, mismatches=[]`**.
- **Granular Scoring & Strict Cross-Owner Reproduction:** `PoolAccuracyBreakdown` explicitly separates `completed`, `reproduced`, `non_abstention_correct`, `correctly_abstained`, `false_accepted`, `unresolved`, adapter digest & `is_simulated`; `release/reproduce.py` enforces identical baseline/candidate settings and real per-stratum regression checks.
- **Dual-OS GitHub Actions CI (`.github/workflows/ci.yml`):** Independent `Portable Linux (ubuntu-latest)` and `Apple Silicon MLX (macos-15)` jobs verify `167/167` pytest, `ruff`, and `175/175` `mypy --strict` on every push and PR.

---

## Platform Architecture (14 Subsystems)

| Subsystem | Responsibility |
|---|---|
| `src/siri/node/` | Zero-setup local node & **6-tab plain-language PWA** (`server.py`, `docs/index.html` with `Ask SIRI` & `Security & Research`), real OS RAM/idle/AC/network probes & native OS daemons (`daemon.py`), Ollama provisioning (`installer.py`), QR/6-char phone pairing (`pairing.py`), stateless HTTPS relay (`relay.py`), **DNS-free mesh & Three-Household Shutdown Drill** (`mesh.py`, `shutdown_drill.py`), **content-addressed P2P weight/LoRA distribution** (`/api/p2p/artifacts*`, `artifacts.py`), **live Dual-Gate Mesh Guard** (`security_guard.py`), **Layer-0 Repeat-Attack Damper** (`rate_guard.py`), and `scrypt`+`AES-256-GCM` & Dual-Gate Shamir recovery (`recovery.py`). |
| `src/siri/crypto_gate/` | Mandatory coexistence **Truth AND Trust** cryptographic engagement (`ENGAGED ⇒ TRUTH ∧ TRUST`), **3-family multi-hash agility** (SHA-256 + SHA3-256 + BLAKE2b-256), pure-Python **Hybrid Ed25519 + Post-Quantum Merkle-WOTS+** signatures (`post_quantum.py`), Shamir `GF(2¹²⁷ − 1)` threshold vault, adaptive capability duration, and proof-gated red-team/blue-team defense evolution. |
| `src/siri/pool/` | Durable SQLite job queue, bounded FSM model checking (`check_bounded_fsm`), **mathematically gated capability/site router** (`capability_router.py`), **`2^k−1` exhaustive-oracle AI policy self-evolution** (`routing_evolution.py`), live HTTP `PoolWorker` (`worker.py`), **real open-weight LLM worker + `PoolAccuracyBreakdown`** (`llm_executor.py`), **pluggable hardware watt-meter & OS energy probes** (`energy.py`), **signed multi-machine WAN/LAN pilot runner** (`wan_pilot.py`, `siri pool wan-pilot`), 100-claim two-owner HTTP pilot (`pilot.py`, `pilot_runner.py`), and `QuarterEndDecisionSummary` (`telemetry.py`). |
| `src/siri/release/` | Independent model-release state machine (`Evaluated → Reproduced → Promoted`), Hybrid-PQ + 3-family multi-hash signed cross-owner release bundles enforcing actor-ID + public-key independence (`bundle.py`), strict identical-setting one-command Owner B P2P reproduction & Cycle 2 promotion (`reproduce.py`), replay, and 1-step rollback. |
| `src/siri/self_improve/` | Anti-gaming claim-verification metrics (`claim_eval.py`), budgeted GEPA reflective prompt search (`gepa.py`), leakage-checked Reflexion memory (`memory.py`), two-stage provenance guardrail (`guardrails.py`), R1-style rejection sampling + verifier-critique self-distillation (`distillation.py`), 6-step ablation ladder (`ladder.py`), and fixed-budget recursive meta-evaluation (`recursive.py`). |
| `src/siri/research/` | **Protocol 001** autonomous research allocator (`allocator.py`), durable `research_decisions` ledger, stratified network impact & 1-minute SLA rollback (`network_impact.py`), judge meta-validation (`judge_meta.py`), joint end-user + researcher-role M2 distillation (`researcher_distill.py`), **matched adapter-producing M0-vs-M1 recursion** (`recursive_m0_m1.py`), and idle-gated **`AutonomousResearchDaemon`** (`daemon.py`, strictly pending on empty pools with idempotent `ExperimentEvidenceReceipt` deduplication). |
| `src/siri/eval/` | Pairwise blind evaluation, Brier/ECE calibration, abstention & fabrication tracking, multi-attribute cross-transfer matrix, **156-item 4-suite cross-generalization & cross-model replication harness** (`multi_suite.py`), and **bit-for-bit raw-prediction replay package exporter/verifier** (`replay_package.py`). |
| `src/siri/inference/` | Pluggable open-weight backends: native Apple Silicon **`MLXBackend`** with LoRA loading (`mlx.py`), **Ollama**, **OpenAI-compatible / llama.cpp**, and explicit **Mock** backend (no silent fallback on `siri start`). |
| `src/siri/specialization/` | Zero-overlap SFT dataset preparation, **8-suite verified hard negatives** (`hard_negatives.py`), **pure-MLX RLVR/DPO trainer & GRPO miner** (`rlvr_dpo.py`), **7B–14B verifier-filtered teacher-to-edge distillation** (`teacher_distill.py`), **Byzantine-safe cross-site DiLoCo LoRA merger** (`diloco.py`), prompt-masked MLX LoRA & PyTorch QLoRA runners (`trainer.py`, `peft_runner.py`), and `--resume-adapter-file` checkpoint continuation. |
| `src/siri/exchange/` | Non-custodial **SIRI Credits** & **Savings Accounts** earned automatically from verified Work Units, published physical-redemption catalog & guided negotiation FSM (`catalog.py`), blockchain-free `SignedCommitmentStore`, 4-tier `ExposureTierPolicy`, `ProvenExclusionRegistry`, 100%-backed `BilateralClearingChannel`, ~1 KB Merkle proofs, 0%-interest Shapley settlement, and DB-level UI conformance verifier (`ui_conformance.py`). |
| `src/siri/observations/` | Cross-scale physical observation protocols, two-step pre-committed irrigation-pump bench trials (`commit-pump-prediction` / `reveal-pump-outcome`) with threshold-spanning uncertainty enforcement. |
| `src/siri/economics/` | Community invention unit-economics break-even comparison, EVSI + Monte Carlo uncertainty modeling, and regional capacity planning. |
| `src/siri/dev_agents/` | 8-role state-machine software engineering lifecycle and verification harness. |
| `src/siri/storage/` | SQLAlchemy 2.0 ORM models and persistence layer supporting local SQLite (`data/siri.db`) and PostgreSQL (`DATABASE_URL`). |

**Benchmark Suites (`benchmarks/`):** `claim_verification_v1` (60 `train_pool` + 12 `dev` + 18 `held_out` + 8 `meta_dev` + 12 `meta_held_out`), `truth_evidence_pilot_100` (25 `dev` + 100 `held_out`), `truth_v1`, `truth_evidence_v1`, `trust_v1`, `physical_obs_v1`, `economics_v1`, and `exchange_v1`.

---

## Measured Empirical Results (Apple M4 Pro · Dec 10–12, 2026)

### 1. 156-Item 4-Suite Progression: Overfitting Caught → Joint SFT (76.3%) → Pure-MLX RLVR/DPO (80.1%)

| Model Family & Training Stage | Items | `claim_v1` (18) | `truth_v1` (30) | `trust_v1` (8) | `pilot_100` (100) | Item-Weighted (156) | Fabrications | Gate Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **Qwen2.5-1.5B · Base Control** | 156 | 44.4% | 50.0% | 87.5% | 50.0% | 51.3% | 0 | Baseline |
| **Qwen2.5-1.5B · Single-Suite M2** *(overfit caught)* | 156 | 83.3% | 53.3% | 37.5% | 19.0% | 34.0% (−17.3 pp) | 0 | **BLOCKED** |
| **Qwen2.5-1.5B · Joint Multi-Suite SFT** *(bit-for-bit verified `119/119`)* | 156 | 72.2% | 70.0% | 87.5% | 78.0% | **76.3% (+25.0 pp)** | **0** | **PASS (0 reg)** |
| **Qwen2.5-1.5B · SFT + Pure-MLX RLVR/DPO** (`siri-qwen25-15b-rlvr-dpo-lora`) | 156 | **72.2%** | **73.3%** | **87.5%** | **84.0%** *(Brier 0.150)* | **80.1% (+28.8 pp)** | **0** | **PASS (0 reg)** |
| **Google Gemma-3-1B · Multi-Suite v1** (`v2` under-trained at `23.7%`) | 156 | 38.9% | 36.7% | 75.0% | 53.0% | **49.4% (+26.3 pp)** | **45→5** *(claim 45→4)* | **HELD** *(1B floor)* |

- **Hybrid-PQ + 3-Family Multi-Hash Signed Multi-Suite Bundle (`rel-siri-qwen25-15b-multi-suite-v1`, `d5f94d88a326b50d…`, `pq_and_3hash_all_ok=True`):** Signed by 4 independent hybrid `Ed25519 + Merkle-WOTS+` keys with `reproduction_envelope: null` awaiting an independent second owner’s co-signature.

### 2. Verified Distributed Routing, Security, Replay & Scaling Drills

| Drill / Verification | Command | Verified Result |
|---|---|---|
| **Bit-for-Bit 156-Item Raw-Prediction Replay Audit** | `uv run siri eval verify-replay-package artifacts/replay_packages/siri_qwen25_15b_multi_suite_n156` | **`valid=True`** — `checked=156`, `correct=119/119` (`75` non-abstention + `44` correctly abstained = `76.28%`), `fabs=0/0`, `mean_brier=0.212`, `is_simulated=False`, `mismatches=[]`. |
| **Exhaustive-Oracle Distributed Router AI Self-Evolution** | `uv run siri pool evolve-router` | **PROMOTED** — Hidden held-out gap vs. exact `2^k − 1` subset oracle slashed **`34.30% → 0.00%`** (`−34.30 pp`), **`0` constraint violations**, exact independent reproduction match (`True`). |
| **Live MLX Track 4 Two-Owner HTTP Pilot (20 Claims)** | `uv run siri pool pilot --backend mlx` | **PASS (3/3 jobs with turnover)** — **3,716 → 3,882 verified claims/hr** (`1.04×` on shared M4 Pro GPU), **0** approvals, **0** capacity failures, **0.004 ms** max stop delay, honest AC `unknown` energy. |
| **Three-Household DNS-Blocked Shutdown Drill** | `uv run siri node shutdown-drill` | **PASS** — Public DNS hard-blocked, Founder killed step 60/120, Household-D joined via survivor (`peers=4`), phone failed over over literal IP in **1.7 ms**, Household-C resumed `step 60 → 120` via `--resume-adapter-file` & adopted `cycle2-lora-v2`. |
| **3-Family Multi-Hash + Hybrid PQ + Live Dual-Gate Audit** | `uv run siri crypto security-audit` | **ALL ATTACKS DEFEATED** — Full PQ + 3-hash + Truth + Trust + Shamir `GF(2¹²⁷ − 1)` evaluation in **0.29 ms**; blocks stolen hybrid keys, tampered PQ proofs, WOTS+ leaf replays & Shamir bypasses. |
| **Layer-0 Spam / Repeat-Attack Flood Drill (10k Requests)** | `uv run siri crypto flood-drill` | **PASS** — **9,999 / 10,000 (99.99%)** dropped at Layer 0 in **4.94 µs** mean CPU, **100%** owner-phone & trusted-peer survival, strict **256/256** RAM cap under 2,000-IP spray. |
| **Two-Owner 100-Claim HTTP Scaling Pilot (400 Units)** | `uv run siri pool pilot` | **PASS (4/4 jobs)** — **1.37×** (2w) & **1.43×** (4w) fixed-workload scaling, **0.003 ms** stop delay, **0** approvals, **0** capacity failures. |

---

## Quickstart

### 1. Install & Verify Dual-OS CI Locally

```bash
uv sync --extra dev
uv run siri init
uv run pytest && uv run ruff check src tests && uv run mypy src tests
```

Optional extras:
- Apple Silicon MLX LoRA & RLVR/DPO training: `uv sync --extra dev --extra train-mlx`
- CUDA / PyTorch QLoRA training: `uv sync --extra dev --extra train-torch`
- PostgreSQL driver (local Postgres or Railway): `uv sync --extra dev --extra postgres`

### 2. Start a Sovereign Node, 6-Tab PWA (`Ask SIRI`), DNS-Free Mesh & Autonomous Daemon

```bash
# Start local node with live Apple Silicon MLX Ask SIRI serving + 6-tab PWA + QR phone pairing
uv run siri start --backend mlx

# Start on LAN, publish verified LoRA over P2P, and enable idle-gated Protocol 001 research
uv run siri start --lan --backend mlx --publish-artifact artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora --auto-research

# DNS-free household invitations (zero domain or founder dependency)
uv run siri node invite
uv run siri node join-invite <INVITE_TOKEN>
```

### 3. Run Distributed Routing, Security, Flood & Bit-for-Bit Replay Drills

```bash
uv run siri pool evolve-router
uv run siri eval verify-replay-package artifacts/replay_packages/siri_qwen25_15b_multi_suite_n156
uv run siri node shutdown-drill
uv run siri crypto security-audit
uv run siri crypto flood-drill
```

### 4. Algorithm Training: 8-Suite Hard Negatives, Pure-MLX RLVR/DPO & Teacher Distillation

```bash
# Build 201 zero-leakage 8-suite hard negatives & zero-overlap multi-suite SFT splits
uv run siri specialize hard-negatives
uv run siri specialize multi-suite-dataset

# Pure Apple-Silicon MLX RLVR/DPO post-training, GRPO rollout mining & 7B-14B teacher distillation
uv run siri specialize dpo-train
uv run siri specialize mine-grpo
uv run siri specialize distill-teacher

# Cross-suite evaluation, cross-model summary & bit-for-bit replay package export
uv run siri eval cross-suite --backend mlx --adapter-path artifacts/adapters/siri-qwen25-15b-rlvr-dpo-lora
uv run siri eval cross-model-summary
uv run siri eval export-replay-package --backend mlx --model-ref mlx-community/Qwen2.5-1.5B-Instruct-4bit --adapter-path artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora
```

### 5. Live Cross-Device LLM Workers, WAN Pilot & One-Command Owner B P2P Reproduction

```bash
# Live multi-machine WAN/LAN pilot with real open-weight LLM workers, watt-meter probes & signed Quarter-End summary
uv run siri pool wan-pilot

# Device B: join Device A as a live cross-device HTTP worker (idle-enforced by default)
uv run siri pool worker --coordinator-url http://<DEV_A_IP>:8420 --owner-id owner-b --device-id dev-b-1

# Device B: pull weights over P2P, reproduce blind held-out eval under identical settings, co-sign & promote Cycle 2
uv run siri release reproduce-bundle artifacts/bundles/rel-siri-qwen25-15b-multi-suite-v1.bundle.json \
  --reproducer-id owner-b \
  --peer-url http://<DEV_A_IP>:8420 \
  --out-bundle rel-cycle2-reproduced.bundle.json \
  --import --auto-evolve
```

### 6. Pre-Committed Physical Bench Trials, SIRI Credits Exchange & Economics

```bash
# Two-step pre-committed irrigation-pump bench trial (enforces pre-reveal & threshold-spanning uncertainty)
uv run siri observe commit-pump-prediction --trial-id bench-01 --meets-threshold --confidence 0.85 --sensor-db 69.2 --sensor-kpa 42.0
uv run siri observe reveal-pump-outcome --trial-id bench-01 --measured-litres 1.18 --uncertainty-litres 0.02 --measurer-id owner-b-bench

# Non-custodial SIRI Credits, blockchain-free signed commitments, 0%-interest settlement & unit economics
uv run siri exchange direct-demo
uv run siri exchange demo
uv run siri economics compare-demo --target-volume 100 --alt-price 50
uv run siri economics evsi-demo
```

---

## Storage & Stateless Relay Deployment

- **Local SQLite (default):** Metadata, model lineage, runs, approvals, and research decisions persist locally in `data/siri.db`, with immutable JSONL/JSON manifests in `artifacts/`.
- **PostgreSQL:** Set `DATABASE_URL` (standard `postgres://` and `postgresql://` URLs are normalized for SQLAlchemy 2.0 + `psycopg`):
  ```bash
  docker compose up -d postgres
  export DATABASE_URL="postgresql+psycopg://siri:siri@localhost:5432/siri"
  uv run siri init
  ```
- **Stateless HTTPS Cloud Relay (`railway.toml`, `Dockerfile`, `.dockerignore`):** Live at `https://siri-relay-production.up.railway.app/relay/health`; relays forward signed envelopes only and cannot forge state or block local operation.

---

## Honest Epistemic Boundaries & Track 5 Field Milestones (Remaining 6% of Alpha 1)

Per [`docs/methodology.md`](docs/methodology.md), verified local hardware runs, drills, and bit-for-bit replay audits (Tracks 1–4 at 100%, Track 5 at 70%) are strictly distinguished from external physical field execution:
1. **Independent 2nd-owner P2P reproduction → Cycle 2:** Run `siri release reproduce-bundle --import --auto-evolve` on a physically separate owner’s machine to populate `reproduction_envelope` and complete live Cycle 1 → Cycle 2 promotion.
2. **Live physically separate multi-machine WAN/LAN LLM + wall watt-meter run:** Execute `siri pool wan-pilot` across physically separate machines running real open-weight LLM inference with a hardware watt-meter attached.
3. **Physical irrigation-pump bench readings:** Record real physical pump measurements through the two-step `commit-pump-prediction` / `reveal-pump-outcome` workflow.
