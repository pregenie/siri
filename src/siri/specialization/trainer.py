"""LoRA / QLoRA specialization runners (Apple Silicon MLX and PyTorch PEFT)."""

from __future__ import annotations

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from siri.feasibility import Study, assess, require_pilot
from siri.provenance import (
    collect_hardware_profile,
    get_git_provenance,
    sha256_bytes,
    sha256_file,
    utc_now,
)
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.leakage import (
    check_dataset_leakage,
    load_prompts_from_jsonl,
    normalize_for_leakage,
)


class TrainingConfig(BaseModel):
    """Declarative LoRA/QLoRA specialization specification."""

    name: str
    trainer: Literal["mlx_lora", "peft_qlora"]
    base_model_id: str
    target_model_id: str
    base_model_ref: str
    ollama_base_model: str | None = None
    attribute: str = "truth"
    specialization_mode: str = "independent"
    dataset_dir: Path
    output_dir: Path
    hyperparameters: dict[str, Any] = Field(default_factory=dict)
    held_out_guard: list[Path] = Field(default_factory=list)
    feasibility_study: Path | None = None


class TrainingExecutionResult(BaseModel):
    """Outcome of a training dry-run or execution."""

    status: Literal["planned", "completed"]
    trainer: str
    command: list[str]
    output_dir: str
    adapter_manifest_path: str
    ollama_modelfile_path: str | None = None
    missing_dependencies: list[str] = Field(default_factory=list)
    recipe_sha256: str


def recipe_digest(config: TrainingConfig) -> str:
    """Bind the development decision to this recipe, model reference and actual input files."""
    recipe = config.model_dump(mode="json", exclude={"output_dir", "feasibility_study"})
    inputs = [config.dataset_dir / name for name in ("train.jsonl", "valid.jsonl")]
    inputs.extend(config.held_out_guard)
    base = Path(config.base_model_ref)
    if base.is_dir():
        inputs.extend(sorted(base.glob("*.safetensors")))
        inputs.append(base / "config.json")
    if resume := config.hyperparameters.get("resume_adapter_file"):
        inputs.append(Path(str(resume)))
    recipe["files"] = {str(f): sha256_file(f) if f.is_file() else None for f in inputs}
    return sha256_bytes(json.dumps(recipe, sort_keys=True, allow_nan=False).encode())


def load_training_config(path: Path) -> TrainingConfig:
    """Parse a YAML LoRA training specification."""
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"Training config {path} must be a YAML mapping.")
    return TrainingConfig.model_validate(data)


def _missing_modules(modules: list[str]) -> list[str]:
    return [mod for mod in modules if importlib.util.find_spec(mod) is None]


def resolve_offline_model_ref(
    model_ref: str,
    *,
    local_mirror_dirs: list[Path] | None = None,
) -> str:
    """Resolve `siri-sha256://<tree_sha256>` against local verified mirrors with zero DNS."""
    prefix = "siri-sha256://"
    if not model_ref.startswith(prefix):
        return model_ref
    target_sha = model_ref[len(prefix) :].strip()
    search_roots = local_mirror_dirs or [Path("artifacts/mirrors"), Path("artifacts/adapters")]
    from siri.release.bundle import compute_artifact_tree_sha256

    for root in search_roots:
        if not root.exists():
            continue
        direct = root / target_sha
        candidates = [direct] if direct.exists() else [p for p in root.iterdir() if p.is_dir()]
        for cand in candidates:
            try:
                if compute_artifact_tree_sha256(cand).tree_sha256 == target_sha:
                    return str(cand.resolve())
            except Exception:
                continue
    raise FileNotFoundError(
        f"Offline content-addressed model '{model_ref}' not found in local mirrors "
        f"{[str(r) for r in search_roots]}; pull from a surviving P2P peer first."
    )


def build_training_command(
    config: TrainingConfig,
    *,
    local_mirror_dirs: list[Path] | None = None,
) -> list[str]:
    """Construct the reproducible CLI command for the chosen LoRA trainer."""
    hp = config.hyperparameters
    resolved_model = resolve_offline_model_ref(
        config.base_model_ref,
        local_mirror_dirs=local_mirror_dirs,
    )
    if config.trainer == "mlx_lora":
        cmd = [
            sys.executable,
            "-m",
            "mlx_lm.lora",
            "--model",
            resolved_model,
            "--train",
            "--data",
            str(config.dataset_dir),
            "--adapter-path",
            str(config.output_dir),
            "--iters",
            str(hp.get("iters", 400)),
            "--batch-size",
            str(hp.get("batch_size", 2)),
            "--learning-rate",
            str(hp.get("learning_rate", 1e-5)),
            "--num-layers",
            str(hp.get("num_layers", 16)),
            "--max-seq-length",
            str(hp.get("max_seq_length", 1024)),
            "--seed",
            str(hp.get("seed", 42)),
        ]
        if config.attribute == "platform":
            cmd.extend(["--val-batches", "4", "--steps-per-eval", "80"])
        if hp.get("grad_checkpoint", False):
            cmd.append("--grad-checkpoint")
        if hp.get("mask_prompt", False):
            cmd.append("--mask-prompt")
        resume_file = hp.get("resume_adapter_file")
        if resume_file:
            cmd.extend(["--resume-adapter-file", str(resume_file)])
        return cmd

    # PyTorch / PEFT QLoRA runner script invocation
    return [
        sys.executable,
        "-m",
        "siri.specialization.peft_runner",
        "--model",
        resolved_model,
        "--dataset-dir",
        str(config.dataset_dir),
        "--output-dir",
        str(config.output_dir),
        "--epochs",
        str(hp.get("epochs", 3)),
        "--batch-size",
        str(hp.get("batch_size", 2)),
        "--learning-rate",
        str(hp.get("learning_rate", 2e-4)),
        "--lora-rank",
        str(hp.get("lora_rank", 16)),
        "--lora-alpha",
        str(hp.get("lora_alpha", 32)),
        "--seed",
        str(hp.get("seed", 42)),
    ]


def write_ollama_modelfile(config: TrainingConfig) -> Path | None:
    """Emit an Ollama Modelfile template referencing the base model and LoRA adapter."""
    if not config.ollama_base_model:
        return None
    modelfile_path = config.output_dir / "Modelfile"
    lines = [
        f"# Generated by SIRI specialization pipeline for {config.target_model_id}",
        "# Note: Convert adapter to GGUF LoRA if required by your Ollama version.",
        f"FROM {config.ollama_base_model}",
        f"ADAPTER {config.output_dir.resolve()}",
        "PARAMETER temperature 0.0",
    ]
    modelfile_path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")
    return modelfile_path


def run_training(
    config: TrainingConfig,
    *,
    execute: bool = False,
    study: Study | None = None,
) -> TrainingExecutionResult:
    """Validate dataset leakage, emit reproducible adapter manifest, and optionally execute."""
    train_file = config.dataset_dir / "train.jsonl"
    valid_file = config.dataset_dir / "valid.jsonl"
    if train_file.exists() and valid_file.exists():
        train_keys = {normalize_for_leakage(t) for _, t in load_prompts_from_jsonl(train_file)}
        if any(
            normalize_for_leakage(t) in train_keys for _, t in load_prompts_from_jsonl(valid_file)
        ):
            raise RuntimeError("Training and validation overlap. Rebuild disjoint splits first.")
    if (config.output_dir / "adapters.safetensors").exists() or any(
        config.output_dir.glob("*_adapters.safetensors")
    ):
        if execute:
            raise RuntimeError("Keep the trained adapter. Use a new output directory.")
        # A plan must never replace a trained model's manifest or Modelfile.
        import tempfile

        preview = tempfile.mkdtemp(prefix="training-plan-", dir=config.dataset_dir)
        config = config.model_copy(update={"output_dir": Path(preview)})
    if config.attribute == "platform":
        from siri.specialization.platform import BENCH, GUIDE

        meta = json.loads((config.dataset_dir / "dataset.json").read_text(encoding="utf-8"))
        if any(
            meta[k] != sha256_file(p)
            for k, p in (
                ("train_sha256", train_file),
                ("valid_sha256", valid_file),
                ("guide", GUIDE),
                ("bench", BENCH),
            )
        ):
            raise RuntimeError("Platform inputs changed. Rebuild the platform dataset.")
        if execute:
            from siri.node.engines import capacity, compatible_adapter, mlx_inventory

            hw = capacity()
            if config.trainer != "mlx_lora" or not any(
                e.ref == config.base_model_ref and not e.reason(hw) for e in mlx_inventory(hw)
            ):
                raise RuntimeError(
                    "A compatible local MLX model and available memory are required."
                )
            parent = config.hyperparameters.get("resume_adapter_file")
            if parent:
                path = Path(str(parent))
                if path.name != "adapters.safetensors" or not compatible_adapter(
                    config.base_model_ref, path.parent
                ):
                    raise RuntimeError("Incompatible resume adapter")

    if train_file.exists() and config.held_out_guard:
        train_prompts = load_prompts_from_jsonl(train_file)
        report = check_dataset_leakage(train_prompts, config.held_out_guard)
        if not report.passed:
            raise LeakageError(report)

    config.output_dir.mkdir(parents=True, exist_ok=True)
    command = build_training_command(config)

    required_modules = (
        ["mlx_lm"] if config.trainer == "mlx_lora" else ["torch", "transformers", "peft"]
    )
    missing = _missing_modules(required_modules)
    digest = recipe_digest(config)
    if config.feasibility_study:
        if study is not None:
            raise ValueError("Supply a single development study")
        study = Study.model_validate_json(config.feasibility_study.read_bytes())
    review = assess(study) if study else None

    if execute:
        if not train_file.exists():
            raise FileNotFoundError(
                f"Prepared dataset missing at {train_file}. Run `siri specialize prepare` first."
            )
        review = require_pilot(study, config.name, config.base_model_ref, digest, config.output_dir)
        if missing:
            extra_hint = "train-mlx" if config.trainer == "mlx_lora" else "train-torch"
            raise RuntimeError(
                f"Missing training dependencies: {', '.join(missing)}. "
                f"Install with `uv sync --extra {extra_hint}`."
            )
        if config.attribute == "platform":
            env = {**os.environ, "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1"}
            subprocess.run(command, check=True, env=env)
        else:
            subprocess.run(command, check=True)

    modelfile_path = write_ollama_modelfile(config)
    manifest_path = config.output_dir / "adapter_manifest.json"
    manifest_payload: dict[str, Any] = {
        "created_at": utc_now().isoformat(),
        "status": "completed" if execute else "planned",
        "name": config.name,
        "trainer": config.trainer,
        "base_model_id": config.base_model_id,
        "target_model_id": config.target_model_id,
        "base_model_ref": config.base_model_ref,
        "attribute": config.attribute,
        "specialization_mode": config.specialization_mode,
        "dataset_dir": str(config.dataset_dir),
        "train_jsonl_sha256": sha256_file(train_file) if train_file.exists() else None,
        "hyperparameters": config.hyperparameters,
        "command": command,
        "recipe_sha256": digest,
        "feasibility": review.model_dump(mode="json") if review else None,
        "git": get_git_provenance(),
        "hardware": collect_hardware_profile(),
    }
    if config.attribute == "platform":
        manifest_payload["platform"] = meta
        resume = config.hyperparameters.get("resume_adapter_file")
        if resume:
            manifest_payload["parent_sha256"] = sha256_file(Path(str(resume)))
    manifest_path.write_text(json.dumps(manifest_payload, indent=2) + chr(10), encoding="utf-8")

    return TrainingExecutionResult(
        status="completed" if execute else "planned",
        trainer=config.trainer,
        command=command,
        output_dir=str(config.output_dir),
        adapter_manifest_path=str(manifest_path),
        ollama_modelfile_path=str(modelfile_path) if modelfile_path else None,
        missing_dependencies=missing,
        recipe_sha256=digest,
    )
