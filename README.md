# SIRI — Sovereign Intelligence Research Initiative

**Continuously self-improving, open, and independently operable AI built for ordinary consumer hardware — securing sovereign transactions, communication, cooperation, information, and shared resources without centralized or globalist control.**

- **Governing Charter:** [`CHARTER.md`](CHARTER.md)
- **Methodology & Epistemic Rules:** [`docs/methodology.md`](docs/methodology.md)
- **Self-Improvement Protocol 001:** [`docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md`](docs/specs/SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md)
- **Plain-Language Field Guide:** [`docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md`](docs/guides/TOWN_ECONOMY_FIELD_GUIDE.md)
- **Public Research Overview:** [sovereignforlife.com/research/siri](https://sovereignforlife.com/research/siri/)

---

## Current Status & 12-Week Alpha 1 Progress (87% Complete)

**12-Week Alpha 1 Goal (Dec 7, 2026 – Mar 6, 2027):** Ship a zero-custody, DNS-free, spam-resistant, proof-gated sovereign AI network on consumer hardware — verified through an independently reproduced Cycle 1 → Cycle 2 model release.

**Verified Codebase State (Dec 11, 2026 · Commit `9f06b5a` + active multi-suite harness):**
- **18 archived specifications** + `CHARTER.md` + `TOWN_ECONOMY_FIELD_GUIDE.md`
- **14 typed Python 3.12 subsystems** · **116 source modules** · **8 benchmark suites**
- **142/142 pytest tests passing (100%)** across **44 test suites**
- **`ruff check src tests` clean** · **`mypy src tests` clean across 160/160 files**

| Track | Status | Completion |
|---|---|---:|
| 1. Specifications, Charter Rev. 6, Protocol 001 & Field Guide | 18 specifications & plain-language field guide complete | **100%** |
| 2. Periods 1–4 Core Codebase & CI (`9f06b5a` + multi-suite) | 14 subsystems, 116 modules, 142/142 pytest, ruff & 160/160 mypy clean | **100%** |
| 3. Local Empirical MLX LoRA, Cycle 2 M2 & 4-Suite Generalization | 156-item 4-suite fix (+25.0 pp, 0 regressions, 0 fabs); Gemma 3 1B & Qwen 2.5 3B queued | **95%** |
| 4. DNS-Free Mesh, Hybrid PQ Dual-Gate, Layer-0 Anti-Spam & HTTP Pilot | Shutdown, PQ & 10k flood drills PASS; 400-unit HTTP pilot 1.43×; live WAN LLM + watt-meter next | **85%** |
| 5. Independent 2nd-Owner Reproduction, Pump Bench & Cycle 2 Promotion | All CLIs built & tested end-to-end; physical 2nd-owner run & physical pump readings next | **55%** |
| **Overall 12-Week Alpha 1 Cycle** | Equal-weighted across the 5 Alpha 1 delivery tracks | **87%** |
| *Post-Alpha 1 Horizon · Autonomous Recursive Cycles (Levels 4–5)* | Protocol 001 allocator + live idle-gated `AutonomousResearchDaemon` wired; multi-generation field runs ahead | **30%** |

---

## Platform Architecture (14 Subsystems)

| Subsystem | Responsibility |
|---|---|
| `src/siri/node/` | Zero-setup local node & 4-tab plain-language PWA (`server.py`, `docs/`), native OS daemons (`daemon.py`), Ollama provisioning (`installer.py`), QR/6-char phone pairing (`pairing.py`), stateless HTTPS relay (`relay.py`), **DNS-free mesh & Three-Household Shutdown Drill** (`mesh.py`, `shutdown_drill.py`), **content-addressed P2P weight/LoRA distribution** (`/api/p2p/artifacts*`, `artifacts.py`), **live Dual-Gate Mesh Guard** (`security_guard.py`), **Layer-0 Repeat-Attack Damper** (`rate_guard.py`), and `scrypt`+`AES-256-GCM` & Dual-Gate Shamir recovery (`recovery.py`). |
| `src/siri/crypto_gate/` | Mandatory coexistence **Truth AND Trust** cryptographic engagement (`ENGAGED ⇒ TRUTH ∧ TRUST`), **3-family multi-hash agility** (SHA-256 + SHA3-256 + BLAKE2b-256), pure-Python **Hybrid Ed25519 + Post-Quantum Merkle-WOTS+** signatures (`post_quantum.py`), Shamir `GF(2¹²⁷ − 1)` threshold vault, adaptive capability duration, and proof-gated red-team/blue-team defense evolution. |
| `src/siri/pool/` | Durable SQLite job queue, bounded FSM model checking (`check_bounded_fsm`), live HTTP `PoolWorker` & `PoolCoordinatorClient` (`worker.py`), owner withdrawal stop-bounds, OOM unit splitting, 100-claim two-owner HTTP scaling/turnover pilot (`pilot.py`, `pilot_runner.py`), and operational telemetry & `QuarterEndDecisionSummary` (`telemetry.py`). |
| `src/siri/release/` | Independent model-release state machine (`Evaluated → Reproduced → Promoted`), Ed25519-signed cross-owner release bundles enforcing actor-ID + public-key independence & deterministic artifact tree hashing (`bundle.py`), one-command Owner B P2P reproduction & Cycle 2 promotion (`reproduce.py`), replay, and 1-step rollback. |
| `src/siri/self_improve/` | Anti-gaming claim-verification metrics (`claim_eval.py`), budgeted GEPA reflective prompt search (`gepa.py`), leakage-checked Reflexion memory (`memory.py`), two-stage provenance guardrail (`guardrails.py`), R1-style rejection sampling + verifier-critique self-distillation (`distillation.py`), 6-step ablation ladder (`ladder.py`), and fixed-budget recursive meta-evaluation (`recursive.py`). |
| `src/siri/research/` | **Protocol 001** autonomous research allocator (`allocator.py`), durable `research_decisions` ledger, stratified network impact & 1-minute SLA rollback (`network_impact.py`), judge meta-validation (`judge_meta.py`), joint end-user + researcher-role M2 distillation (`researcher_distill.py`), matched-checkpoint M0-vs-M1/M2 recursion, and idle-gated **`AutonomousResearchDaemon`** (`daemon.py`, `/api/research/{status,tick,decisions}`). |
| `src/siri/eval/` | Pairwise blind evaluation, Brier/ECE calibration, abstention & fabrication tracking, multi-attribute cross-transfer matrix, and **156-item 4-suite cross-generalization harness** (`multi_suite.py`). |
| `src/siri/inference/` | Pluggable open-weight backends: native Apple Silicon **`MLXBackend`** with LoRA loading (`mlx.py`), **Ollama**, **OpenAI-compatible / llama.cpp**, and deterministic **Mock** backend. |
| `src/siri/specialization/` | Leakage-checked SFT dataset preparation, multi-suite dataset builder, prompt-masked Apple Silicon MLX LoRA & PyTorch QLoRA training runners (`trainer.py`, `peft_runner.py`), and `--resume-adapter-file` checkpoint continuation. |
| `src/siri/exchange/` | Non-custodial **SIRI Credits** & **Savings Accounts** earned automatically from verified Work Units, published physical-redemption catalog & guided negotiation FSM (`catalog.py`), blockchain-free `SignedCommitmentStore`, 4-tier `ExposureTierPolicy`, `ProvenExclusionRegistry`, 100%-backed `BilateralClearingChannel`, ~1 KB Merkle proofs, 0%-interest Shapley settlement, and DB-level UI conformance verifier (`ui_conformance.py`). |
| `src/siri/observations/` | Cross-scale physical observation protocols, pre-committed irrigation-pump bench trials (`commit-pump-prediction` / `reveal-pump-outcome`) with threshold-spanning uncertainty enforcement. |
| `src/siri/economics/` | Community invention unit-economics break-even comparison, EVSI + Monte Carlo uncertainty modeling, and regional capacity planning. |
| `src/siri/dev_agents/` | 8-role state-machine software engineering lifecycle and verification harness. |
| `src/siri/storage/` | SQLAlchemy 2.0 ORM models and persistence layer supporting local SQLite (`data/siri.db`) and PostgreSQL (`DATABASE_URL`). |

**Benchmark Suites (`benchmarks/`):** `claim_verification_v1` (60 `train_pool` + 12 `dev` + 18 `held_out` + 8 `meta_dev` + 12 `meta_held_out`), `truth_evidence_pilot_100` (25 `dev` + 100 `held_out`), `truth_v1`, `truth_evidence_v1`, `trust_v1`, `physical_obs_v1`, `economics_v1`, and `exchange_v1`.

---

## Measured Empirical Results (Apple M4 Pro · Dec 10–11, 2026)

### 1. 156-Item 4-Suite Cross-Generalization (Regression Caught & Fixed)

Running `siri eval cross-suite` over `mlx-community/Qwen2.5-1.5B-Instruct-4bit` across **156 unseen held-out items spanning 4 suites** demonstrated why SIRI enforces cross-domain regression gates before release:
- **Single-suite Cycle 2 M2 (`siri-m2-researcher-mlx-lora`):** Hit **83.3% bare accuracy** on `claim_verification_v1` (+38.9 pp) and **83.3%** on `meta_held_out`, but cross-suite evaluation immediately flagged catastrophic forgetting on `trust_v1` (−50.0%) and `truth_evidence_pilot_100` (−31.0%).
- **Joint Multi-Suite MLX LoRA (`siri-qwen25-15b-multi-suite-mlx-lora`, 180 iters, 12 layers, zero leakage):** Eliminated **every** cross-suite regression while lifting overall unseen accuracy by **+25.0 pp** with **0 fabrications**:

| Unseen Held-Out Suite | Items | Base Control | Single-Suite M2 (Caught) | Joint Multi-Suite LoRA (Fixed) | Brier (Base → Multi-Suite) | Fabrications | Regression? |
|---|---:|---:|---:|---:|---:|---:|---|
| `claim_verification_v1` | 18 | 44.4% | 83.3% (+38.9%) | **72.2% (+27.8%)** | 0.570 → **0.270** | 0 → 0 | no |
| `truth_v1` | 30 | 50.0% | 53.3% (+3.3%) | **70.0% (+20.0%)** | 0.449 → **0.255** | 0 → 0 | no |
| `trust_v1` | 8 | 87.5% | 37.5% (−50.0% · YES) | **87.5% (+0.0%)** | 0.031 → 0.165 | 0 → 0 | no |
| `truth_evidence_pilot_100` | 100 | 50.0% | 19.0% (−31.0% · YES) | **78.0% (+28.0%)** | 0.500 → **0.192** | 0 → 0 | no |
| **Equal-suite average** | 4 suites | 58.0% | 48.3% (−9.7%) | **76.9% (+18.9 pp)** | 0.388 → **0.221** | **0** | **0 of 4** |
| **Item-weighted average** | **156** | 51.3% | 34.0% (−17.3%) | **76.3% (+25.0 pp)** | 0.388 → **0.221** | **0** | **0 of 4** |

- **Cycle 1 Signed Release Bundle (`rel-claim-verifier-mlx-lora-v1`, `proof=2ab58b761ff0`):** 44.4% → **77.8%** held-out accuracy (+33.3 pp, 1/12 unsupported accepted, 0 fabrications), signed by 4 independent Ed25519 keypairs with `reproduction_envelope: null` awaiting an independent second owner’s co-signature.
- **Matched-Checkpoint Protocol 001 M0-vs-M2 Recursion:** With deterministic GEPA fallback disabled to measure genuine model proposals, end-user accuracy jumped **58.3% → 83.3%** (`end_user_model_improved: true`, 0 unsupported accepted), while matched researcher delta from the identical M2 starting checkpoint was honestly logged as `inconclusive` (`+0.0000`, both 83.3%).

### 2. Verified Connectivity, Security, Anti-Spam & Scaling Drills

| Drill / Pilot | Command | Verified Result |
|---|---|---|
| **Three-Household DNS-Blocked Shutdown Drill** | `uv run siri node shutdown-drill` | **PASS** — Public DNS hard-blocked (`block_public_dns()`), Founder permanently killed at step 60/120, Household-D joined via surviving Household-B (`peers=4`), phone failed over over literal IP in **1.7 ms** (< 60 s SLA), Household-C resumed `step 60 → 120` via `--resume-adapter-file` (`sha=e0068a4b203d`) and adopted `cycle2-lora-v2`. |
| **3-Family Multi-Hash + Hybrid PQ + Live Dual-Gate Audit** | `uv run siri crypto security-audit` | **ALL ATTACKS DEFEATED** — Full Ed25519 + Merkle-WOTS+ PQ (~2.4 KB, 0.91 ms sign / 0.32 ms verify) + 3-family multi-hash (18.73 ms / 10 MB) + Truth + Trust + Shamir `GF(2¹²⁷ − 1)` evaluation in **0.29 ms**; blocks stolen hybrid keys with AI-only Truth, tampered PQ proofs, WOTS+ leaf replays, and Shamir bypasses. |
| **Layer-0 Spam / Repeat-Attack Flood Drill (10k Requests)** | `uv run siri crypto flood-drill` | **PASS** — **9,999 / 10,000 (99.99%)** repeat attack requests dropped at Layer 0 in **4.94 µs** mean CPU (49.36 ms total; 0.40 µs BLAKE2b micro-puzzle verify), **50/50 (100%)** owner-phone and **50/50 (100%)** trusted-peer survival during active flood, strict **256/256** RAM cap under 2,000-IP spray. |
| **Two-Owner 100-Claim HTTP Scaling & Turnover Pilot** | `uv run siri pool pilot` | **PASS (400 leaf units across 4 jobs)** — **1.37×** (2 workers) and **1.43×** (4 workers) fixed-workload scaling, **0.003 ms** mid-unit withdrawal stop delay with clean requeue, **0** per-job approvals, **0** capacity-only failures across 4 hardware classes; energy honestly logged as `unknown` until watt-meter probes attach. |

---

## Quickstart

### 1. Install & Verify CI

```bash
uv sync --extra dev
uv run siri init
uv run pytest && uv run ruff check src tests && uv run mypy src tests
```

Optional extras:
- Apple Silicon MLX LoRA training: `uv sync --extra dev --extra train-mlx`
- CUDA / PyTorch QLoRA training: `uv sync --extra dev --extra train-torch`
- PostgreSQL driver (local Postgres or Railway): `uv sync --extra dev --extra postgres`

### 2. Start a Sovereign Node, Phone PWA, DNS-Free Mesh & Autonomous Research Daemon

```bash
# Start local node + 4-tab plain-language PWA + QR phone pairing
uv run siri start

# Start on LAN, publish a verified LoRA adapter over content-addressed P2P, and enable idle-gated Protocol 001 research
uv run siri start --lan --publish-artifact artifacts/adapters/claim-verifier-mlx-lora-v1 --auto-research

# DNS-free household invitations (zero domain or founder dependency)
uv run siri node invite
uv run siri node join-invite <INVITE_TOKEN>
```

### 3. Run the Built-In Resilience, Security & Flood Drills

```bash
uv run siri node shutdown-drill
uv run siri crypto security-audit
uv run siri crypto flood-drill
```

### 4. Run Live Cross-Device Pool Workers & One-Command Owner B P2P Reproduction (→ Cycle 2)

```bash
# Local 400-unit two-owner 100-claim HTTP scaling & turnover pilot
uv run siri pool pilot

# Device B: join Device A as a live cross-device HTTP worker (with measured Ctrl+C withdrawal stop-delay)
uv run siri pool worker --coordinator-url http://<DEV_A_IP>:8420 --owner-id owner-b --device-id dev-b-1

# Verify Owner A's signed Cycle 1 release bundle
uv run siri release verify-bundle artifacts/bundles/rel-claim-verifier-mlx-lora-v1.bundle.json

# Device B: pull weights over P2P, reproduce blind held-out eval, append Owner B's Ed25519 signature, and promote Cycle 2
uv run siri release reproduce-bundle artifacts/bundles/rel-claim-verifier-mlx-lora-v1.bundle.json \
  --reproducer-id owner-b \
  --peer-url http://<DEV_A_IP>:8420 \
  --out-bundle rel-cycle1-reproduced.bundle.json \
  --import --auto-evolve
```

### 5. Self-Improvement, Multi-Suite Generalization & Protocol 001 Research

```bash
# Controlled 6-step ablation ladder, self-distillation, and fixed-budget recursive meta-eval
uv run siri improve distill
uv run siri improve ladder
uv run siri improve recursive

# Cycle 2 joint end-user + researcher M2 distillation & Protocol 001 allocator
uv run siri research distill-m2
uv run siri research cycle
uv run siri research recursive-m0-m1
uv run siri research history

# Build zero-leakage multi-suite SFT dataset & evaluate 156 unseen items across 4 suites
uv run siri specialize multi-suite-dataset
uv run siri eval cross-suite --backend mlx --adapter-path artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora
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
- **Stateless HTTPS Cloud Relay (`railway.toml`):** Deploy an optional, replaceable stateless relay (`uv run siri relay start --host 0.0.0.0`, healthcheck `/relay/health`) for NAT / isolated-Wi-Fi traversal; relays forward signed envelopes only and cannot forge state or block local operation.

## Open-Weight Model Targets

| Model / Family | Role | Target Hardware |
|---|---|---|
| `Qwen2.5-1.5B-Instruct-4bit` / `Qwen2.5-3B` | Active Cycle 1–2 Apple Silicon MLX LoRA reference | Laptops, 16–24 GB unified memory |
| `Gemma 3 1B` / `Gemma 4 E2B` | Accessibility & cross-model replication baseline | Phones, retired PCs, laptops |
| `Gemma 4 12B` | Community research candidate | Consumer GPUs / 16–24 GB unified memory |
| `Qwen4-35B-A3B` | Advanced reference model | Enthusiast consumer workstations |

---

## Honest Epistemic Boundaries & Next Field Milestones

Per [`docs/methodology.md`](docs/methodology.md), verified local hardware runs and in-process protocol harnesses are strictly distinguished from external field execution:
1. **Independent 2nd-owner reproduction:** Run `siri release reproduce-bundle --import --auto-evolve` on a physically separate owner’s machine to populate `reproduction_envelope` and complete live Cycle 1 → Cycle 2 promotion.
2. **Multi-machine LAN/WAN field trials:** Run `siri pool worker` across physically separate machines with live open-weight LLM inference and hardware watt-meter probes (replacing `unknown` energy entries).
3. **Cross-model replication:** Complete queued multi-suite MLX LoRA runs on `Gemma 3 1B` (`configs/training/mlx_lora_gemma3_1b_claim.yaml`) and `Qwen 2.5 3B` (`configs/training/mlx_lora_qwen25_3b_claim.yaml`).
4. **Physical bench readings:** Record real physical pump measurements through the two-step `commit-pump-prediction` / `reveal-pump-outcome` workflow.
