"""Read-only placement of a known model on the owner's enrolled equipment.

This checks declared resources. It never creates a job, supplies input, downloads
a pack or confers permission to process private observations.
"""

import json

from sqlalchemy import select
from sqlalchemy.orm import Session

from siri.identity.records import Data, fields, require, sha
from siri.identity.service import Principal
from siri.live import WEB
from siri.pool.capability_router import TrainingJobCapabilitySpec, estimate_device_efficiency
from siri.pool.state_machine import PoolScheduler
from siri.storage.models import PoolDeviceRecord


def pack(task: str) -> tuple[str, int]:
    manifest = json.loads((WEB / "assets.json").read_text(encoding="utf-8"))
    entries = {name: spec for name, spec in manifest.items() if spec["group"] in {task, "runtime"}}
    require(
        {entry["group"] for entry in entries.values()} == {"runtime", task} and task != "runtime",
        "Unknown capability",
    )
    digest = sha({k: v["sha256"] for k, v in entries.items()})
    return "siri-pack:" + digest, sum(v["size"] for v in entries.values())


def plan(db: Session, p: Principal, args: Data) -> Data:
    p.scope("resources.offer")
    fields(args, "task", "site")
    task, site = args["task"], args["site"]
    require(isinstance(task, str), "Select a capability")
    require(
        isinstance(site, str) and 0 < len(site.strip()) <= 128 and site != "default-site",
        "Select an explicit site",
    )
    reference, size = pack(task)
    workload = "siri.live." + task
    # A model's byte count is a lower bound, never proof it runs in this much RAM.
    spec = TrainingJobCapabilitySpec(
        data_class="site_private",
        required_site_id=site,
        base_model_ref=reference,
        base_model_size_mb=size / 1e6,
        required_memory_gb=size / 1e9,
        require_cached_model=True,
        required_accelerators=[],
        is_training_unit=False,
    )
    candidates = []
    for device in db.scalars(
        select(PoolDeviceRecord)
        .where(PoolDeviceRecord.owner_id == p.owner)
        .order_by(PoolDeviceRecord.device_id)
    ):
        view = PoolScheduler._device_to_view(device)
        policy = view.policy
        if (
            view.max_concurrent_units < 1
            or not policy.require_verified_evidence
            or workload not in policy.allowed_workload_classes
            or (policy.disk_quota_gb is not None and policy.disk_quota_gb < size / 1e9)
        ):
            continue
        if estimate_device_efficiency(view, spec).eligible:
            candidates.append({"device": view.device_id, "updated": view.updated_at})
    return {"workload": workload, "ref": reference, "bytes": size, "candidates": candidates}
