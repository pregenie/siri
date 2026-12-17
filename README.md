# Sifris — Sovereign Intelligence for Real-World Inquiry and Solutions

Created by [Philip Regenie](https://crossformdev.com/about.html#philip-regenie), founder of [Crossform Systems](https://crossformdev.com/work.html).

**Continuously self-improving, open (Apache-2.0), and independently operable AI built for ordinary consumer hardware — securing sovereign transactions, communication, cooperation, information, and shared resources without centralized or globalist control.**

- **Public GitHub Release:** [`v0.1.0-alpha1-replay`](https://github.com/pregenie/siri/releases/tag/v0.1.0-alpha1-replay) (5 SHA-256-verified downloadable artifacts)
- **License:** [`LICENSE`](LICENSE) (Apache-2.0) · **Model Provenance:** [`configs/models.yaml`](configs/models.yaml)
- **Governing Charter:** [`CHARTER.md`](CHARTER.md)
- [Download and install Sifris](docs/workspace/INSTALLATION.md) explains how to start on a computer, tablet or phone, ask a first question and find verified work.
- [Sifris Local and Sifris Public](docs/workspace/PUBLIC_SERVICE.md) covers the private trial, prepaid model choices, verified contributions and sharing approved improvements. The trial runs locally with simulated units.
- **[Open Live observations](https://pregenie.github.io/siri/live/)** on a phone, tablet or computer. Use the microphone, camera, available device sensors or external instruments directly in the browser. No pairing is needed. [Device controls, offline models and desktop setup](docs/specs/SIRI_REAL_TIME_DESIGN.md) · [Capability contract](docs/specs/SIRI_REAL_TIME_CONTRACT.md).
- **Methodology & Epistemic Ledger:** [`docs/methodology.md`](docs/methodology.md)
- **Self-Improvement Protocol 001:** [`docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md`](docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md)
- [Community credits and verified outcomes](docs/guides/COMMUNITY_CREDITS.md) covers the reference basket, signed work, independent review and metering.
- **Plain-Language Field Guide:** [`docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md`](docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md)
- **[CI workflow](.github/workflows/ci.yml)** covers Linux and macOS, focused Windows media tests and Chromium, Firefox and WebKit browser checks.
- **Use installed AI on this computer.** Run `.venv/bin/siri workspace` from a configured checkout, or double-click [Open_SIRI.command](scripts/Open_SIRI.command) on macOS. [Open local Sifris](http://127.0.0.1:8421/) to chat. Run `.venv/bin/siri workspace --inspect` to check available memory, storage and installed models without downloading weights.
- [Visit Sifris](https://pregenie.github.io/siri/) or [open the Sifris workspace](https://pregenie.github.io/siri/app.html) for Chat, Monitor and CLI view. [Workspace setup and validation](docs/workspace/README.md) · [Classic interface](https://pregenie.github.io/siri/classic.html)
- **Live Zero-Trust Stateless Relay:** `https://siri-relay-production.up.railway.app/relay/health`
- **Public Research Overview:** [sovereignforlife.com/research/siri](https://sovereignforlife.com/research/siri/)

---

## Current Status & 12-Week Alpha 1 Progress (95% Complete · Release `v0.1.0-alpha1-replay` Live)

**12-Week Alpha 1 Goal (Dec 7, 2026 – Mar 6, 2027):** Ship a zero-custody, DNS-free, spam-resistant, proof-gated sovereign AI network on consumer hardware — verified through an independently reproduced Cycle 1 → Cycle 2 model release.

**Verified Codebase State (Dec 12–13, 2026 · Release `v0.1.0-alpha1-replay` + Temporal / Learning-from-Outcomes / All-Sensor Replay):**
- **16 archived specifications** in `docs/specs/` + `CHARTER.md` + `docs/methodology.md` + `TOWN_ECONOMY_FIELD_GUIDE.md` + `configs/models.yaml` license provenance + root Apache-2.0 `LICENSE`
- **14 typed Python 3.12 subsystems** · **133 source modules** (148 Python files) · **8 benchmark suites**
- **200/200 pytest tests passing (100%)** across **54 test suites**
- **`ruff check src tests` clean** · **`mypy --strict` clean across 202/202 files** on both **Portable Linux (`ubuntu-latest`)** and **Apple Silicon (`macos-15`)** GitHub Actions CI
- [Browser workspace](https://pregenie.github.io/siri/app.html) and [relay health](https://siri-relay-production.up.railway.app/relay/health). The static workspace keeps guest data in the browser. Sifris Public requires a separately configured service. GitHub Pages has no checkout.

| Track | Status | Completion |
|---|---|---:|
| 1. Specifications, Charter Rev. 6, Protocol 001, Model Provenance & Apache-2.0 | 16 specifications in `docs/specs/` (incl. Temporal v1.0, Learning from Outcomes v1.1 & All-Sensor Replay v1.2), `docs/methodology.md` Section 10, `configs/models.yaml` provenance, field guide & `LICENSE` complete | **100%** |
| 2. Periods 1–4 Core Codebase, 5 Audit Fixes & Dual-OS CI | 14 subsystems, 133 source modules, 200/200 pytest (54 suites), ruff & 202/202 `mypy --strict` green on Linux + macOS | **100%** |
| 3. Algorithm Training, Compression & Symbolic Cascade | Zero-overlap splits; 279 balanced zero-leakage 8-suite hard negatives; 80.1% pure-MLX RLVR/DPO (0 fabs); live matched-adapter recursion (`M0 66.7% → M2 75.0%`); Phases 1–4 SVD rank `8→4` (`−49.94%` size, `99.1%` acc retained), ASVD (`>75%` MSE drop), live Top-K KL MLX distillation & Level-4 symbolic cascade (`72.2% → 83.3%`, `1.48×`) | **100%** |
| 4. Distributed Processing, Data Sovereignty & Security | Capability/site router + `site_private` org/site boundaries + `2^k−1` oracle AI evolution (`34.30% → 0.00%`); Byzantine-safe DiLoCo LoRA merger (`diloco.py`); live MLX pilot (`3,882/hr`); DNS-free Shutdown, Hybrid PQ Dual-Gate & 10k Layer-0 Spam Flood drills PASS; live 6-tab PWA & Railway relay | **100%** |
| 5. Public Release `v0.1.0-alpha1-replay`, Bit-for-Bit Verification & External Physical Field Trials | 5 SHA-256-verified public release artifacts live on GitHub (bit-for-bit 156-item replay `119/119, mismatches=[]`, Hybrid-PQ bundle `d5f94d88a326b50d…`, multi-suite LoRA & live matched-adapter proof); remaining 25% holds external 2nd-owner physical P2P run → Cycle 2, physically separate WAN + wall watt-meter run & real pump bench readings | **75%** |
| **Overall 12-Week Alpha 1 Cycle** | Equal-weighted across the 5 Alpha 1 delivery tracks (zero double-counting) | **95%** |
| *Post-Alpha 1 Horizon · Autonomous Recursive Cycles (Levels 4–5)* | First live matched-adapter recursive proof (`M0 66.7% → M2 75.0%`, `challenger_advanced`), proof-gated router AI evolution (`34.30% → 0.00%`), Page-Hinkley online drift detection, pure-MLX RLVR/DPO + Top-K KL + Level-4 symbolic cascade & Byzantine-safe DiLoCo | **45%** |

---

## Public Release [`v0.1.0-alpha1-replay`](https://github.com/pregenie/siri/releases/tag/v0.1.0-alpha1-replay) (5 Verified Artifacts)

Any third party can download and independently verify Sifris’s Apple M4 Pro empirical evidence bit-for-bit:

1. **`siri-qwen25-15b-multi-suite-mlx-lora.tar.gz`** (`27.91 MiB`) — Promoted zero-regression 4-suite MLX LoRA adapter over `mlx-community/Qwen2.5-1.5B-Instruct-4bit` (Apache-2.0) with 3-family tree digests (`SHA-256`, `SHA3-256`, `BLAKE2b-256`).
2. **`rel-siri-qwen25-15b-multi-suite-v1.bundle.json`** (`29.67 KiB`) — 4-key Hybrid-PQ (`Ed25519` + `Merkle-WOTS+`) + 3-family multi-hash signed release bundle (`bundle_sha256=d5f94d88a326b50d…`, `pq_and_3hash_all_ok=True`), preserved for historical replay. Use the [v2 four-suite qualification procedure](docs/guides/FIELD_QUALIFICATION.md) for a promotion decision.
3. **`siri_qwen25_15b_multi_suite_n156_replay.tar.gz`** (`17.12 KiB`) — Complete `manifest.json` + raw per-item `predictions.jsonl` across all 156 unseen held-out cases (`valid=True | checked=156 | correct=119/119 [75 non-abstention + 44 abstained = 76.28%] | fabs=0/0 | mismatches=[] | simulated=False`).
4. **`matched_adapter_m0_vs_m2.json`** (`2.38 KiB`) — First live Apple M4 Pro matched adapter-producing recursive proof (identical checkpoint, 24-item `train_pool`, 80-iter LoRA recipe, bare hidden `meta_held_out`): Baseline **`58.3%`** → Parent `M0` (`31` calls): **`66.7%`** → Challenger `M2` (`25` calls): **`75.0%` (`+8.3 pp`, `0` fabrications, `0.0000` max stratum regression → `challenger_advanced`)**.
5. **`SHA256SUMS.txt`** (`432 B`) — Cryptographic SHA-256 integrity sums for every asset.

```bash
tar -xzf siri_qwen25_15b_multi_suite_n156_replay.tar.gz
uv run siri eval verify-replay-package siri_qwen25_15b_multi_suite_n156
```

---

## Key Platform Enhancements (Compression, Distributed Processing, Security, Training & Verification)

### 1. Phases 1–4 Mathematical Compression, Temporal Drift, Top-K KL & Symbolic Cascade (`b3d177c`)
- **Time-Aware Compression TCO & Online Drift (`src/siri/specialization/compression.py`):** Computes time-decayed compression TCO `J(M; N_eff(T, γ))` alongside a **Page-Hinkley online temporal drift detector**.
- **Level-1 Exact Thin-QR / SVD LoRA Compression (`siri specialize compress-lora`):** Exact compression of 84 real MLX LoRA safetensors layers from **rank `8 → 4`** cut adapter size **`−49.94%`** (`15.8 MB → 7.9 MB`) while retaining **`99.1%` accuracy across 156 unseen items with zero retraining** (`truth_evidence_pilot_100` improved `78% → 80%`); rank `8 → 2` cuts size `−74.92%` (`3.97 MB`).
- **Level-2 Activation-Aware SVD (ASVD) Subspace Compression:** Achieves **`> 75%` MSE reduction** compared to unweighted SVD.
- **Level-3 Verifier-Filtered Top-K (`K=16`) Logit KL Distillation (`src/siri/specialization/logit_kl.py`, `siri specialize kl-distill`):** Captures verifier-filtered Top-K teacher logits and runs pure-MLX hybrid CE + temperature-scaled `D_KL` student distillation verified live on Apple M4 Pro (`kl_loss 1.5005 → 1.3856`, `total_loss 1.1987 → 1.0848` in `3.67 s`).
- **Level-4 Verified Symbolic + Neural Escalation Cascade (`src/siri/specialization/symbolic_cascade.py`, `siri eval symbolic-cascade`):** Deterministic provenance fast-path + neural escalation lifted live blind `held_out` from **`72.2% → 83.3% (+11.1 pp)`** with **`100%` symbolic accuracy**, **`0` fabrications**, and **`1.48×` speedup**.

### 2. Distributed Processing & Data Sovereignty (`capability_router.py`, `routing_evolution.py`, `70c28f9`, `ee22f3f`)
- **Mathematically Gated Capability/Site Router + `site_private` Org Boundaries:** Extends `StandingPolicy` and `TrainingJobCapabilitySpec` with `DataClass` (`public | site_private`), `organization_id`, `allowed_data_classes`, `site_id`, `accelerator_kind`, `measured_tok_s`, `upload_mbps`, `cached_model_refs`, and `interruption_hazard_per_hr`. Computes exact **Young-Daly checkpoint intervals**, device efficiency `η_i`, and multi-site speedup `S(G)` with straggler pruning while mechanically enforcing `authorized_site_boundary`, `WaitingForCapacity`, stateful no-split OOM protection, and 1-step rollback inside `PoolScheduler.tick()`.
- **Exhaustive `2^k − 1` Oracle Auditor & Proof-Gated AI Policy Self-Evolution (`uv run siri pool evolve-router`):** Slashed hidden held-out optimality gap from **`34.30% → 0.00%`** with **`0` constraint violations** and exact independent reproduction.
- **Real OS Probes, Idle Default & Zero Fake Spend:** Real OS available-RAM/idle/AC/network probes with fail-safe defaults, default `--enforce-idle=True`, shared **60 s deadline** & **`≥ 8 tok/s`** SLA admission, no silent `MockBackend` fallback on `siri start`, and strict pending-only daemon ticks until enrolled devices submit idempotent `ExperimentEvidenceReceipt`s.

### 3. Security & Governance (`diloco.py`, `post_quantum.py`, `security_guard.py`, `rate_guard.py`, `configs/models.yaml`)
- **Byzantine-Safe Cross-Site DiLoCo LoRA Merger (`src/siri/specialization/diloco.py`):** Enforces cryptographic signature + Dual-Gate trust verification per site, rejects `NaN`/`Inf`/shape mismatches before arithmetic, applies **median-L2-norm clipping & cosine-consensus outlier filtering**, and promotes via `ReleaseController` only if merged weights beat **both baseline AND best single site** (`0` fabs, `0` regressions).
- **3-Family Multi-Hash + Pure-Python Hybrid PQ Dual-Gate (`0.29 ms`):** Simultaneously commits `SHA-256 + SHA3-256 + BLAKE2b-256` with pure-Python `Ed25519 + Merkle-WOTS+` PQ signatures (~2.4 KB, 0.91 ms sign / 0.32 ms verify, leaf replay blocking) live on `/api/p2p/security/*`.
- **Layer-0 Repeat-Attack Damper (`rate_guard.py`):** Drops **`99.99%`** of a 10,000-request spam flood in **`4.94 µs`** mean CPU before JSON/crypto/AI, preserves **`100%`** honest owner-phone & trusted-peer survival, enforces a strict **`256/256`** LRU RAM cap under 2,000-IP spray, and issues `0.40 µs`-verify adaptive BLAKE2b micro-puzzles.
- **Model License Provenance & Key Safety:** Explicit `license`, `redistribution_terms`, `source_url`, and `training_recipe` across all models/adapters in `configs/models.yaml`, root Apache-2.0 `LICENSE`, `.gitignore` exclusion of local `data/*.key` & peer JSONs, and `scrypt`/`AES-256-GCM` + Dual-Gate Shamir recovery.

### 4. Algorithm Training & Verification of Results (`rlvr_dpo.py`, `hard_negatives.py`, `teacher_distill.py`, `replay_package.py`)
- **Pure-MLX RLVR/DPO (`80.1%`) + 279 Balanced Zero-Leakage Hard Negatives:** Zero-overlap train/valid partitioning *before* oversampling; **279 balanced zero-leakage DPO pairs** across all 8 suites; pure-MLX DPO+SFT-anchor (`β=0.15`) lifted 156 unseen items to **`80.1%`** (`pilot_100` `84.0%`, Brier `0.150`, `truth_v1` `73.3%`, `0` fabrications) alongside 7B–14B verifier-filtered teacher-to-edge distillation (`teacher_distill.py`).
- **Bit-for-Bit Replay Audits, Granular Scoring & Dual-OS CI:** `replay_package.py` + `PoolAccuracyBreakdown` + strict identical-setting `release/reproduce.py` + Dual-OS GitHub Actions CI (`ubuntu-latest` + `macos-15`) passing **200/200 pytest (54 suites)**, `ruff`, and **202/202 `mypy --strict`**.

---

## Platform Architecture (14 Subsystems)

| Subsystem | Responsibility |
|---|---|
| `src/siri/node/` | Zero-setup local node & **6-tab plain-language PWA** (`server.py`, `docs/app.html`), real OS probes & native OS daemons (`daemon.py`), Ollama provisioning (`installer.py`), QR/6-char phone pairing (`pairing.py`), stateless HTTPS relay (`relay.py`), **DNS-free mesh & Three-Household Shutdown Drill** (`mesh.py`, `shutdown_drill.py`), **content-addressed P2P weight/LoRA distribution** (`artifacts.py`), **live Dual-Gate Mesh Guard** (`security_guard.py`), **Layer-0 Repeat-Attack Damper** (`rate_guard.py`), and `scrypt`+`AES-256-GCM` & Dual-Gate Shamir recovery (`recovery.py`). |
| `src/siri/crypto_gate/` | Mandatory coexistence **Truth AND Trust** engagement (`ENGAGED ⇒ TRUTH ∧ TRUST`), **3-family multi-hash agility**, pure-Python **Hybrid Ed25519 + Post-Quantum Merkle-WOTS+** signatures (`post_quantum.py`), Shamir `GF(2¹²⁷ − 1)` threshold vault, adaptive capability duration, and proof-gated defense evolution. |
| `src/siri/pool/` | Durable SQLite job queue, bounded FSM model checking, **mathematically gated capability/site router + `site_private` boundaries** (`capability_router.py`), **`2^k−1` exhaustive-oracle AI policy self-evolution** (`routing_evolution.py`), live HTTP `PoolWorker` (`worker.py`), **real open-weight LLM worker + `PoolAccuracyBreakdown`** (`llm_executor.py`), **hardware watt-meter probes** (`energy.py`), **signed WAN pilot runner** (`wan_pilot.py`), 100-claim two-owner HTTP pilot (`pilot.py`, `pilot_runner.py`), and `QuarterEndDecisionSummary` (`telemetry.py`). |
| `src/siri/release/` | Independent model-release state machine (`Evaluated → Reproduced → Promoted`), Hybrid-PQ + 3-family multi-hash signed cross-owner bundles (`bundle.py`), strict identical-setting one-command Owner B P2P reproduction & Cycle 2 promotion (`reproduce.py`), replay, and 1-step rollback. |
| `src/siri/self_improve/` | Anti-gaming claim metrics (`claim_eval.py`), budgeted GEPA (`gepa.py`), leakage-checked Reflexion memory (`memory.py`), two-stage provenance guardrail (`guardrails.py`), rejection sampling + critique self-distillation (`distillation.py`), 6-step ablation ladder (`ladder.py`), and fixed-budget recursive meta-evaluation (`recursive.py`). |
| `src/siri/research/` | **Protocol 001** autonomous research allocator (`allocator.py`), durable `research_decisions` ledger, stratified network impact & 1-minute SLA rollback (`network_impact.py`), judge meta-validation (`judge_meta.py`), joint M2 distillation (`researcher_distill.py`), **matched adapter-producing M0-vs-M2 recursion** (`recursive_m0_m1.py`), and idle-gated **`AutonomousResearchDaemon`** (`daemon.py`). |
| `src/siri/eval/` | Pairwise blind evaluation, Brier/ECE calibration, abstention & fabrication tracking, multi-attribute cross-transfer matrix, **156-item 4-suite cross-generalization & cross-model replication harness** (`multi_suite.py`), **bit-for-bit raw-prediction replay exporter/verifier** (`replay_package.py`), temporal verification (`temporal.py`), and full-panel sensor/episode replay (`episode_csv.py`, `hydraulic.py`, `activity_replay.py`). |
| `src/siri/inference/` | Pluggable open-weight backends: native Apple Silicon **`MLXBackend`** (`mlx.py`), **Ollama**, **OpenAI-compatible / llama.cpp**, and explicit **Mock** backend. |
| `src/siri/specialization/` | Zero-overlap SFT dataset builder, **279-pair 8-suite hard negatives** (`hard_negatives.py`), **pure-MLX RLVR/DPO & GRPO miner** (`rlvr_dpo.py`), **7B–14B teacher-to-edge distillation** (`teacher_distill.py`), **Byzantine-safe DiLoCo merger** (`diloco.py`), **time-aware TCO, Page-Hinkley drift & exact SVD/ASVD compression** (`compression.py`), **Top-K KL MLX distillation** (`logit_kl.py`), **Level-4 symbolic cascade** (`symbolic_cascade.py`), MLX/PEFT training runners, and `--resume-adapter-file` resumption. |
| `src/siri/exchange/` | Non-custodial **Sifris Credits** & **Savings Accounts**, published physical-redemption catalog & guided negotiation FSM (`catalog.py`), blockchain-free `SignedCommitmentStore`, 4-tier `ExposureTierPolicy`, `ProvenExclusionRegistry`, 100%-backed `BilateralClearingChannel`, ~1 KB Merkle proofs, 0%-interest Shapley settlement, and DB-level UI conformance verifier (`ui_conformance.py`). |
| `src/siri/observations/` | Cross-scale physical observation protocols, two-step pre-committed irrigation-pump bench trials (`commit-pump-prediction` / `reveal-pump-outcome`), Temporal State Estimation & Learning from Outcomes T01–T30 (`streams`, `features`, `state`, `forecast`, `claims`, `system_model`), and complete-panel order-invariant episode classification & trusted cycle ordering (`episodes.py`, `cycle_order.py`, `hydraulic.py`). |
| `src/siri/economics/` | Community invention unit-economics break-even comparison, EVSI + Monte Carlo uncertainty modeling, and regional capacity planning. |
| `src/siri/dev_agents/` | 8-role state-machine software engineering lifecycle and verification harness. |
| `src/siri/storage/` | SQLAlchemy 2.0 ORM models and persistence layer supporting local SQLite (`data/siri.db`) and PostgreSQL (`DATABASE_URL`). |

**Benchmark Suites (`benchmarks/`):** `claim_verification_v1` (60 `train_pool` + 12 `dev` + 18 `held_out` + 8 `meta_dev` + 12 `meta_held_out`), `truth_evidence_pilot_100` (25 `dev` + 100 `held_out`), `truth_v1`, `truth_evidence_v1`, `trust_v1`, `physical_obs_v1`, `economics_v1`, and `exchange_v1`.

---

## Measured Empirical Results (Apple M4 Pro · Dec 10–12, 2026)

### 1. 156-Item 4-Suite Progression, SVD Compression & Level-4 Symbolic Cascade

| Model Family & Stage | Items | `claim_v1` (18) | `truth_v1` (30) | `trust_v1` (8) | `pilot_100` (100) | Item-Weighted (156) | Fabrications | Verdict |
|---|---:|---:|---:|---:|---:|---:|---:|---|
| **Qwen2.5-1.5B · Base Control** | 156 | 44.4% | 50.0% | 87.5% | 50.0% | 51.3% | 0 | Baseline |
| **Qwen2.5-1.5B · Single-Suite M2** *(overfit caught)* | 156 | 83.3% | 53.3% | 37.5% | 19.0% | 34.0% (−17.3 pp) | 0 | **BLOCKED** |
| **Qwen2.5-1.5B · Joint Multi-Suite SFT** *(Release `v0.1.0`)* | 156 | 72.2% | 70.0% | 87.5% | 78.0% | **76.3% (+25.0 pp)** | **0** | **PASS (119/119)** |
| **Qwen2.5-1.5B · Exact SVD Rank 8→4** *(−49.94% size, 0 retrain)* | 156 | — | — | — | **80.0%** | **99.1% retained** | **0** | **PASS** |
| **Qwen2.5-1.5B · SFT + Pure-MLX RLVR/DPO** | 156 | **72.2%** | **73.3%** | **87.5%** | **84.0%** *(Brier 0.150)* | **80.1% (+28.8 pp)** | **0** | **PASS (0 reg)** |
| **Google Gemma-3-1B · Multi-Suite v1** (`v2` `23.7%`) | 156 | 38.9% | 36.7% | 75.0% | 53.0% | **49.4% (+26.3 pp)** | **45→5** *(claim 45→4)* | **HELD** *(1B floor)* |

- **Level-4 Symbolic Cascade (`siri eval symbolic-cascade`):** Live blind `held_out` **`72.2% → 83.3% (+11.1 pp)`**, **`100%` symbolic accuracy**, **`0` fabrications**, **`1.48×` speedup**.
- **Matched-Adapter Recursive Proof (`matched_adapter_m0_vs_m2.json`):** Baseline **`58.3%`** → Parent `M0` (`31` calls) **`66.7%`** → Challenger `M2` (`25` calls) **`75.0%` (`+8.3 pp`, `0` fabs, `0.0000` max regression → `challenger_advanced`)**.

### 2. Verified Distributed Routing, Security, Replay & Scaling Drills

| Drill / Verification | Command | Verified Result |
|---|---|---|
| **Bit-for-Bit 156-Item Raw-Prediction Replay Audit** | `uv run siri eval verify-replay-package artifacts/replay_packages/siri_qwen25_15b_multi_suite_n156` | **`valid=True`** — `checked=156`, `correct=119/119` (`75` non-abstention + `44` abstained = `76.28%`), `fabs=0/0`, `mean_brier=0.212`, `is_simulated=False`, `mismatches=[]`. |
| **Exhaustive-Oracle Distributed Router AI Evolution** | `uv run siri pool evolve-router` | **PROMOTED** — Hidden gap vs. `2^k − 1` subset oracle slashed **`34.30% → 0.00%`**, **`0` constraint violations**, exact reproduction (`True`). |
| **Live MLX Track 4 Two-Owner HTTP Pilot (20 Claims)** | `uv run siri pool pilot --backend mlx` | **PASS (3/3 jobs with turnover)** — **3,716 → 3,882 verified claims/hr**, **0** approvals, **0** capacity failures, **0.004 ms** max stop delay, honest AC `unknown` energy. |
| **Three-Household DNS-Blocked Shutdown Drill** | `uv run siri node shutdown-drill` | **PASS** — Public DNS hard-blocked, Founder killed step 60/120, Household-D joined via survivor (`peers=4`), **1.7 ms** literal-IP failover, resumed `step 60 → 120` & adopted `cycle2-lora-v2`. |
| **3-Family Multi-Hash + Hybrid PQ + Live Dual-Gate Audit** | `uv run siri crypto security-audit` | **ALL ATTACKS DEFEATED** — Full PQ + 3-hash + Truth + Trust + Shamir `GF(2¹²⁷ − 1)` evaluation in **0.29 ms**. |
| **Layer-0 Spam / Repeat-Attack Flood Drill (10k Requests)** | `uv run siri crypto flood-drill` | **PASS** — **9,999 / 10,000 (99.99%)** dropped at Layer 0 in **4.94 µs**, **100%** honest survival, strict **256/256** RAM cap under 2,000-IP spray. |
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
- Apple Silicon MLX LoRA, RLVR/DPO & Top-K KL: `uv sync --extra dev --extra train-mlx`
- CUDA / PyTorch QLoRA: `uv sync --extra dev --extra train-torch`
- PostgreSQL driver: `uv sync --extra dev --extra postgres`

### 2. Start a Sovereign Node, 6-Tab PWA (`Ask Sifris`), DNS-Free Mesh & Autonomous Daemon

```bash
uv run siri start --backend mlx
uv run siri start --lan --backend mlx --publish-artifact artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora --auto-research
uv run siri node invite
uv run siri node join-invite <INVITE_TOKEN>
```

### 3. Run Distributed Routing, Security, Flood, Symbolic Cascade & Bit-for-Bit Replay Drills

```bash
uv run siri pool evolve-router
uv run siri eval verify-replay-package artifacts/replay_packages/siri_qwen25_15b_multi_suite_n156
uv run siri eval symbolic-cascade
uv run siri node shutdown-drill
uv run siri crypto security-audit
uv run siri crypto flood-drill
```

### 4. Training, Compression, Top-K KL Distillation & Cross-Suite Evaluation

```bash
# Build 279 balanced zero-leakage 8-suite hard negatives & zero-overlap multi-suite SFT splits
uv run siri specialize hard-negatives
uv run siri specialize multi-suite-dataset

# Pure-MLX RLVR/DPO, GRPO rollout mining, 7B-14B teacher distillation, SVD/ASVD compression & Top-K KL
uv run siri specialize dpo-train
uv run siri specialize mine-grpo
uv run siri specialize distill-teacher
uv run siri specialize compress-lora --adapter-dir artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora --target-rank 4
uv run siri specialize kl-distill

# Cross-suite evaluation, cross-model summary & bit-for-bit replay package export
uv run siri eval cross-suite --backend mlx --adapter-path artifacts/adapters/siri-qwen25-15b-rlvr-dpo-lora
uv run siri eval cross-model-summary
uv run siri eval export-replay-package --backend mlx --model-ref mlx-community/Qwen2.5-1.5B-Instruct-4bit --adapter-path artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora
```

### 5. Live Cross-Device LLM Workers, WAN Pilot, P2P Reproduction & Physical Bench Trials

Use the [field qualification guide](docs/guides/FIELD_QUALIFICATION.md) for the signed v2 stages, measured network trials, calibrated pump evidence, observation-only sensor ledger, chronological evaluation and matched-budget search. Local drills leave the three external milestones open.

```bash
# Single-machine rehearsal with real MLX workers
uv run python scripts/rehearse_local_wan.py --claims 6 --adapter artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora

# Local verification and historical replay
uv run siri observe temporal-verify
uv run siri observe outcome-audit
uv run siri observe episode-replay train.csv test.csv --manifest channels.json --out /tmp/episode-replay
uv run siri observe hydraulic-replay hydraulic.zip --out /tmp/hydraulic-replay --shuffles 100
```

---

## Honest Epistemic Boundaries & Track 5 Field Milestones (Remaining 5% of Alpha 1)

Per [`docs/methodology.md`](docs/methodology.md), verified local hardware runs, drills, bit-for-bit replay audits, and the public GitHub Release `v0.1.0-alpha1-replay` (Tracks 1–4 at 100%, Track 5 at 75%) are strictly distinguished from external physical field execution:
1. **Independent 2nd-owner P2P reproduction → Cycle 2:** Have a separate owner reproduce the independently evaluated v2 bundle. Check the signed decision, baseline change, rollback and use in Cycle 2.
2. **Live physically separate multi-machine WAN/LAN LLM + wall watt-meter run:** Execute `siri pool wan-pilot` across physically separate machines running real open-weight LLM inference with a hardware watt-meter attached.
3. **Physical irrigation-pump bench readings:** Record real physical pump measurements through the two-step `commit-pump-prediction` / `reveal-pump-outcome` workflow.
