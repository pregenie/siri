"""Specialization pipelines: epistemic protocols, leakage guards, dataset prep, and LoRA."""

from siri.specialization.dataset_builder import DatasetBuildResult, build_sft_dataset
from siri.specialization.leakage import LeakageMatch, LeakageReport, check_dataset_leakage
from siri.specialization.protocols import ProtocolSpec, load_protocol
from siri.specialization.trainer import (
    TrainingConfig,
    TrainingExecutionResult,
    load_training_config,
    run_training,
)

__all__ = [
    "DatasetBuildResult",
    "LeakageMatch",
    "LeakageReport",
    "ProtocolSpec",
    "TrainingConfig",
    "TrainingExecutionResult",
    "build_sft_dataset",
    "check_dataset_leakage",
    "load_protocol",
    "load_training_config",
    "run_training",
]
