"""Optional PyTorch + PEFT LoRA/QLoRA training entrypoint (requires [train-torch] extra)."""

from __future__ import annotations

import argparse
import importlib
import json
from pathlib import Path
from typing import Any


def main() -> None:
    parser = argparse.ArgumentParser(description="SIRI PyTorch/PEFT LoRA runner")
    parser.add_argument("--model", required=True)
    parser.add_argument("--dataset-dir", required=True)
    parser.add_argument("--output-dir", required=True)
    parser.add_argument("--epochs", type=int, default=3)
    parser.add_argument("--batch-size", type=int, default=2)
    parser.add_argument("--learning-rate", type=float, default=2e-4)
    parser.add_argument("--lora-rank", type=int, default=16)
    parser.add_argument("--lora-alpha", type=int, default=32)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    try:
        torch = importlib.import_module("torch")
        datasets_mod = importlib.import_module("datasets")
        peft_mod = importlib.import_module("peft")
        transformers_mod = importlib.import_module("transformers")
        Dataset = datasets_mod.Dataset
        LoraConfig = peft_mod.LoraConfig
        get_peft_model = peft_mod.get_peft_model
        AutoModelForCausalLM = transformers_mod.AutoModelForCausalLM
        AutoTokenizer = transformers_mod.AutoTokenizer
        DataCollatorForLanguageModeling = transformers_mod.DataCollatorForLanguageModeling
        Trainer = transformers_mod.Trainer
        TrainingArguments = transformers_mod.TrainingArguments
    except ImportError as exc:
        raise SystemExit(
            "PyTorch/PEFT extras are not installed. Run `uv sync --extra train-torch`."
        ) from exc

    torch.manual_seed(args.seed)
    tokenizer = AutoTokenizer.from_pretrained(args.model, local_files_only=True)
    if tokenizer.pad_token is None:
        tokenizer.pad_token = tokenizer.eos_token

    train_path = Path(args.dataset_dir) / "train.jsonl"
    rows: list[dict[str, Any]] = []
    with train_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                text = tokenizer.apply_chat_template(
                    record["messages"], tokenize=False, add_generation_prompt=False
                )
                rows.append({"text": text})

    dataset = Dataset.from_list(rows)

    def _tokenize(batch: dict[str, list[str]]) -> Any:
        return tokenizer(batch["text"], truncation=True, max_length=1024)

    tokenized = dataset.map(_tokenize, batched=True, remove_columns=["text"])

    model = AutoModelForCausalLM.from_pretrained(
        args.model, local_files_only=True, device_map="auto"
    )
    lora_cfg = LoraConfig(
        r=args.lora_rank,
        lora_alpha=args.lora_alpha,
        lora_dropout=0.05,
        bias="none",
        task_type="CAUSAL_LM",
    )
    peft_model = get_peft_model(model, lora_cfg)

    training_args = TrainingArguments(
        output_dir=args.output_dir,
        num_train_epochs=args.epochs,
        per_device_train_batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        seed=args.seed,
        logging_steps=10,
        save_strategy="epoch",
        report_to=[],
    )
    trainer = Trainer(
        model=peft_model,
        args=training_args,
        train_dataset=tokenized,
        data_collator=DataCollatorForLanguageModeling(tokenizer=tokenizer, mlm=False),
    )
    trainer.train()
    peft_model.save_pretrained(args.output_dir)
    tokenizer.save_pretrained(args.output_dir)


if __name__ == "__main__":
    main()
