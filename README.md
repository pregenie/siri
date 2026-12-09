# SIRI — Sovereign Intelligence Research Initiative

Reproducible experimental environment for researching, specializing, and independently verifying open-weight AI models built for ordinary consumer hardware.

See [`CHARTER.md`](CHARTER.md) for the Governing Principle and Foundational Directives, and [`docs/methodology.md`](docs/methodology.md) for the experimental protocol.

## Milestone 1 Scope

Establish a reproducible experimental environment to measure whether specialized models running on ordinary consumer hardware outperform their unmodified foundation models across five domains:

1. **Factual reliability** — verifiable empirical accuracy
2. **Evidence independence** — resistance to false consensus and authority bias
3. **Temporal reasoning** — date-anchored, chronological, and state-change logic
4. **Confidence calibration** — Brier score and Expected Calibration Error (ECE)
5. **Uncertainty recognition** — appropriate abstention on unanswerable queries and clean distinction among `verified_fact`, `inference`, `hypothesis`, and `unknown`

## Quickstart

### 1. Environment setup

```bash
uv sync --extra dev
uv run siri init
```

Optional extras:
- Apple Silicon LoRA training: `uv sync --extra dev --extra train-mlx`
- CUDA / PyTorch QLoRA training: `uv sync --extra dev --extra train-torch`
- PostgreSQL driver (for Railway or local Postgres): `uv sync --extra dev --extra postgres`

### 2. Run an offline verification experiment (Mock backend)

Verify the full pipeline (evaluation, SQLite persistence, JSONL manifests, and control-vs-candidate comparison) without downloading model weights:

```bash
uv run siri eval run --model gemma4-e2b-control --backend mock --protocol configs/protocols/control.yaml --split held_out

uv run siri eval run --model gemma4-e2b-truth-proto --backend mock --protocol configs/protocols/truth_v1.yaml --split held_out --backend-option profile=specialized

uv run siri eval compare <CONTROL_RUN_ID> <CANDIDATE_RUN_ID>
```

### 3. Evaluate local open-weight models

**Ollama:**
```bash
ollama pull gemma4:e2b
uv run siri eval run --model gemma4-e2b-control --backend ollama --model-ref gemma4:e2b --protocol configs/protocols/control.yaml --split held_out
```

**llama.cpp (`llama-server`) or any OpenAI-compatible server:**
```bash
uv run siri eval run --model gemma4-e2b-control --backend openai-compat --base-url http://127.0.0.1:8080/v1 --model-ref gemma-4-e2b --protocol configs/protocols/control.yaml --split held_out
```

### 4. Prepare & train a LoRA specialization (with held-out leakage guard)

```bash
uv run siri specialize prepare --input data/training/truth_sft_seed.jsonl --output-dir artifacts/datasets/truth_sft_v1 --format mlx

uv run siri specialize train --config configs/training/mlx_lora_gemma4_e2b.yaml --dry-run
```

### 5. Run a verified AI self-improvement cycle

Diagnoses failures strictly on `dev`, synthesizes protocol and/or SFT improvements, enforces the held-out leakage gate, evaluates pairwise on `held_out`, and queues verified gains for human approval:

```bash
# Offline end-to-end test
uv run siri improve run --parent-model gemma4-e2b-control --backend mock --strategy hybrid

# Live local self-improvement using Ollama
uv run siri improve run --parent-model gemma4-e2b-control --backend ollama --model-ref gemma4:e2b --researcher-model-ref gemma4:12b --strategy hybrid

uv run siri improve list
uv run siri improve inspect <CYCLE_ID>
```

### 6. Run the Alpha 1 Community Compute Pool turnover simulation & Release checks

```bash
# Run the 100-claim zero-worker -> restart -> worker withdrawal -> 2-device recovery simulation
uv run siri pool simulate-turnover --claims 100

# Inspect the independent model-release state machine & accepted baseline
uv run siri release list

# Inspect multi-attribute cross-transfer matrix across evaluated suites (truth_v1, truth_evidence_v1, trust_v1, physical_obs_v1)
uv run siri eval matrix --baseline gemma4-e2b-control --split held_out

# Run the 1 L / 30 s irrigation pump physical observation & pre-commitment trial
uv run siri observe simulate-pump --measured-litres 1.15 --uncertainty-litres 0.03

# Run the 8-role state-machine agent development lifecycle on the personal inventory exercise
uv run siri dev run-inventory-exercise

# Run unit-economics break-even comparison, EVSI + Monte Carlo uncertainty & regional planner demo
uv run siri economics compare-demo --target-volume 100 --alt-price 50
uv run siri economics evsi-demo
uv run siri economics plan-demo

# Run bounded formal model check + right-censored wait forecast & evolutionary dispatch policy search
uv run siri pool check-spec
uv run siri improve search-policy

# Run Truth-and-Trust dual-gated cryptographic engagement, threshold vault & double-checked defense evolution
uv run siri crypto check-spec
uv run siri crypto demo
uv run siri improve run --parent-model gemma4-e2b-control --backend mock --auto-evolve

# Zero-setup device onboarding, native background daemon, conclusive 7-check verification & Opt-In Web UI
uv run siri node check-spec
uv run siri node platforms
uv run siri node setup --owner-id local-member --node-id my-device
uv run siri node daemon-config --node-id my-device
uv run siri start

# Blockchain-free direct signed commitments, 3-way offset & offline-first P2P sync
uv run siri exchange direct-demo

# Run production-backed community trade demo (anti-usury, independent settlement replay) & AI trade-matcher search
uv run siri exchange demo
uv run siri exchange search-matcher
```

### 7. Human approval gate

After reviewing paired comparison results against the unmodified control:

```bash
uv run siri approve --model gemma4-e2b-truth-proto --control-run <CONTROL_RUN_ID> --candidate-run <CANDIDATE_RUN_ID> --decision approved --reviewer "your-name" --rationale "Demonstrated improvement in abstention and ECE with zero domain regressions."
```

## Storage: Local SQLite & Railway PostgreSQL

By default SIRI stores metadata, model lineage, runs, and approvals in local SQLite (`data/siri.db`) alongside immutable JSONL artifacts in `artifacts/runs/`.

To target PostgreSQL locally or on Railway, set `DATABASE_URL`:

```bash
docker compose up -d postgres
export DATABASE_URL="postgresql+psycopg://siri:siri@localhost:5432/siri"
uv run siri init
```

Standard Railway `postgres://...` / `postgresql://...` URLs are automatically normalized for SQLAlchemy 2.0 + `psycopg`.

## Initial Model Candidates

| Model ID | Role | Target Hardware |
|---|---|---|
| `gemma4-e2b-control` | Accessibility baseline | Laptops, retired PCs, smartphones |
| `gemma4-12b-control` | Community research candidate | Consumer GPUs / 16–24 GB unified memory |
| `qwen4-35b-a3b-control` | Advanced reference model | Workstation / enthusiast consumer hardware |
