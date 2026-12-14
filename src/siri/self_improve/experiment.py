"""Offline, bounded MLX training experiment. Never registers or promotes the adapter."""

from __future__ import annotations

import argparse
import json
import os
import secrets
from pathlib import Path

from siri.eval import challenges
from siri.eval.limits import panel_study
from siri.feasibility import assess
from siri.inference.mlx import MLXBackend
from siri.provenance import sha256_file
from siri.self_improve.lessons import lessons, write_regressions
from siri.specialization.dataset_builder import build_sft_dataset
from siri.specialization.protocols import load_protocol
from siri.specialization.trainer import TrainingConfig, recipe_digest, run_training


def experiment(
    base: Path, output: Path, steps: int, seed: int, benchmarks: Path, *, model_only: bool = False
) -> dict[str, object]:
    """Diagnose a local model, fit on constructed examples and compare actual checkpoint outputs."""
    if not 1 <= steps <= 1000 or not (base / "config.json").is_file():
        raise ValueError("Choose a local MLX snapshot and a budget of 1 to 1000 steps")
    paths = sorted(benchmarks.glob("*/*held_out.jsonl"))
    if not paths or not (benchmarks / "trust_v1/held_out.jsonl").is_file():
        raise ValueError("Expected SIRI benchmark guards")
    weights = sorted(base.glob("*.safetensors"))
    if not weights:
        raise ValueError("Local base weights are missing")
    output.mkdir(parents=True, exist_ok=False)
    trial_seed = secrets.randbits(31)
    manifest = dict(
        base={p.name: sha256_file(p) for p in weights},
        dev_seed=seed,
        seed=trial_seed,
        steps=steps,
        panels={s: challenges.case_digest(s, trial_seed) for s in challenges.QUALIFICATION},
    )
    (output / "frozen.json").write_text(json.dumps(manifest, indent=2))
    ref = str(base.resolve())
    control = MLXBackend()
    try:
        dev = challenges.run_panel(control, ref, "dev", seed)
        (output / "dev.json").write_text(dev.model_dump_json(indent=2))
        gaps = write_regressions(output, dev)
        study = panel_study(dev, ref, model_only=control if model_only and gaps else None)
        review = assess(study)
        (output / "development_study.json").write_text(study.model_dump_json(indent=2))
        (output / "feasibility.json").write_text(review.model_dump_json(indent=2))
        if review.action != "pilot":
            return {
                "status": review.action if gaps else "no_development_failures",
                "feasibility": review.model_dump(mode="json"),
            }
        pool = output / "verified_examples.jsonl"
        with pool.open("x") as handle:
            for ex in lessons(set(gaps), seed):
                handle.write(ex.model_dump_json() + "\n")
        data = output / "data"
        dataset = build_sft_dataset(
            input_path=pool,
            output_dir=data,
            held_out_paths=paths,
            protocol=load_protocol(Path("configs/protocols/control.yaml")),
            seed=seed,
        )
        adapter = output / "candidate"
        recipe = TrainingConfig(
            name="evidence-contrast",
            trainer="mlx_lora",
            base_model_id=base.name,
            target_model_id="candidate",
            base_model_ref=ref,
            dataset_dir=data,
            output_dir=adapter,
            held_out_guard=paths,
            hyperparameters=dict(
                iters=steps,
                batch_size=1,
                num_layers=4,
                learning_rate=1e-5,
                mask_prompt=True,
                seed=seed,
                max_seq_length=512,
            ),
        )
        study = study.model_copy(update={"recipe_sha256": recipe_digest(recipe)})
        (output / "study.json").write_text(study.model_dump_json(indent=2))
        run_training(recipe, execute=True, study=study)
        weight_file = adapter / "adapters.safetensors"
        adapter_sha = sha256_file(weight_file)
        candidate = MLXBackend(adapter_path=str(adapter.resolve()))
        try:
            identity = candidate.get_model_provenance(ref)
            if (
                not identity.get("adapter_sha256")
                or identity["digest"] == control.get_model_provenance(ref)["digest"]
            ):
                raise ValueError("Adapter did not resolve independently")
            pairs = challenges.compare_panels(control, ref, candidate, ref, trial_seed)
            if (
                identity != candidate.get_model_provenance(ref)
                or adapter_sha != sha256_file(weight_file)
                or dataset.train_sha256 != sha256_file(data / "train.jsonl")
                or dataset.valid_sha256 != sha256_file(data / "valid.jsonl")
                or manifest["base"] != {p.name: sha256_file(p) for p in weights}
            ):
                raise ValueError("Model or training data changed during the experiment")
        finally:
            candidate.close()
        failures = challenges.failures(pairs, trial_seed)
        report = dict(
            status="retain_baseline" if failures else "requires_independent_evaluation",
            adapter_weights_sha256=adapter_sha,
            adapter_digest=identity["adapter_sha256"],
            train_count=dataset.train_count,
            valid_count=dataset.valid_count,
            development_failures=gaps,
            failed_checks=failures,
            trials=[pair.model_dump() for pair in pairs],
        )
        (output / "comparison.json").write_text(json.dumps(report, indent=2))
        return report
    finally:
        control.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument(
        "--model-only",
        action="store_true",
        help="For deployments without rule checks, test a JSON interface before any weight pilot.",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--benchmarks", type=Path, default=Path("benchmarks"))
    args = parser.parse_args()
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1")
    result = experiment(
        args.base, args.output, args.steps, args.seed, args.benchmarks, model_only=args.model_only
    )
    print(json.dumps({k: v for k, v in result.items() if k != "trials"}, indent=2))


if __name__ == "__main__":
    main()
