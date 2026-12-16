"""Public artifacts use the existing SIRI reproduction and promotion authority."""

from __future__ import annotations

import shutil
import tempfile
import zipfile
from pathlib import Path

from pydantic import Field

from siri.config import get_settings
from siri.crypto_gate.primitives import SignedEnvelope, verify_signed_envelope
from siri.node.efficiency import Task
from siri.node.engines import compatible_adapter
from siri.node.network import secure_origin
from siri.release.bundle import (
    SignedReleaseBundle,
    import_verified_bundle_into_controller,
    load_release_bundle,
    verify_signed_release_bundle,
)
from siri.release.schema import FrozenCandidate, ReleaseVerificationReport
from siri.release.state_machine import ReleaseController

from .store import Data, Store, Strict, check, now


class Lesson(Strict):
    match: str = Field(min_length=4, max_length=180)
    finding: str = Field(min_length=3, max_length=700)
    source: str = Field(min_length=3, max_length=300)
    refuted: bool = False


class Publication(Strict):
    track: str = Field(pattern=r"^[a-z0-9-]{1,64}$")
    version: str = Field(min_length=1, max_length=128)
    license: str = Field(min_length=1)
    redistributable: bool
    base: str = ""
    deployment: str = ""
    scores: dict[Task, int] = Field(default_factory=dict)
    lessons: list[Lesson] = Field(default_factory=list, max_length=256)
    proposal_origin: str = ""
    proposals: list[str] = Field(default_factory=list, max_length=256)


def controller(track: str) -> ReleaseController:
    return ReleaseController(get_settings().resolved_database_url(), track)


def verify(store: Store, bundle: SignedReleaseBundle, folder: Path) -> Publication:
    return verify_manifest(store, bundle, folder, full=True)


def verify_manifest(
    store: Store, bundle: SignedReleaseBundle, folder: Path, *, full: bool = False
) -> Publication:
    report = verify_signed_release_bundle(
        bundle, expected_keys=store.cfg.reviewers, artifact_dir=folder if full else None
    )
    signatures = [
        bundle.proposal_envelope,
        bundle.test_contract_envelope,
        bundle.candidate_envelope,
        bundle.evaluation_envelope,
        bundle.reproduction_envelope,
    ]
    check(
        report.valid
        and report.stage_reached == "Reproduced"
        and bundle.artifact_manifest
        and all(s and store.cfg.reviewers.get(s.signer_id) == s.public_key_hex for s in signatures)
        and len(set(report.verified_signers.values())) == 5,
        "Five distinct pinned release roles and independent reproduction required",
        403,
    )
    assert bundle.candidate_envelope
    candidate = FrozenCandidate.model_validate(bundle.candidate_envelope.payload["candidate"])
    for env in (bundle.evaluation_envelope, bundle.reproduction_envelope):
        assert env
        r = ReleaseVerificationReport.model_validate(env.payload["report"])
        check(
            r.passed_all_criteria
            and r.accuracy_delta > 0
            and r.brier_delta <= 0
            and r.max_observed_domain_regression <= 0
            and r.fabrication_count == 0
            and not r.failed_mandatory_tests,
            "Gain without protected regressions required",
        )
    from .store import canonical, digest

    assert bundle.artifact_manifest
    rows = [
        {
            "relative_path": entry.relative_path,
            "size_bytes": entry.size_bytes,
            "sha256": entry.sha256,
        }
        for entry in bundle.artifact_manifest.files
    ]
    manifest = (folder / "release.json").read_bytes()
    check(
        digest(canonical({"files": rows})) == candidate.artifact_sha256
        and any(
            entry["relative_path"] == "release.json" and entry["sha256"] == digest(manifest)
            for entry in rows
        ),
        "Release manifest mismatch",
        503,
    )
    release = Publication.model_validate_json(manifest)
    check(
        release.redistributable
        and candidate.candidate_version == release.version
        and all(0 <= n <= 100 for n in release.scores.values()),
        "Release version, rights or score mismatch",
    )
    check(not release.deployment or release.base, "Missing compatible base")
    check(
        not release.proposals
        or (
            secure_origin(release.proposal_origin)
            and not release.proposal_origin.endswith("/")
            and len(set(release.proposals)) == len(release.proposals)
        ),
        "Identify the original contribution service and unique proposal IDs",
    )
    return release


def decision(
    store: Store, path: Path, action: str, item: Publication, bundle: SignedReleaseBundle
) -> SignedEnvelope:
    vote = SignedEnvelope.model_validate_json(path.read_bytes())
    payload = vote.payload
    expires = payload.get("expires")
    reason = payload.get("reason")
    keys = {
        env.public_key_hex
        for env in (
            bundle.proposal_envelope,
            bundle.test_contract_envelope,
            bundle.candidate_envelope,
            bundle.evaluation_envelope,
            bundle.reproduction_envelope,
        )
        if env
    }
    check(
        not store.cfg.trial
        and vote.signer_id in store.cfg.reviewers
        and vote.public_key_hex not in keys
        and verify_signed_envelope(
            vote, store.cfg.reviewers[vote.signer_id], require_multihash=True
        )
        and type(expires) is int
        and now() < expires <= now() + 86400
        and isinstance(reason, str)
        and reason.strip()
        and payload
        == {
            "purpose": "siri.public.decision.v1",
            "action": action,
            "origin": store.cfg.origin,
            "track": item.track,
            "bundle": bundle.bundle_sha256,
            "reason": reason,
            "expires": expires,
        },
        "A fresh signed decision from an independent local reviewer is required",
        403,
    )
    return vote


def rollback(store: Store, track: str, path: Path) -> str:
    selection = active(store).get(track)
    check(selection, "No active release for this track")
    assert selection
    item, h = selection
    root = store.cfg.root / "releases" / h
    bundle = load_release_bundle(root / "bundle.json")
    vote = decision(store, path, "rollback", item, bundle)
    ctl = controller(track)
    baseline = ctl.get_accepted_baseline()
    check(
        baseline
        and baseline.current_version == item.version
        and baseline.last_release_id == bundle.release_id,
        "Release changed",
    )
    restored = ctl.rollback(reviewer_id=vote.signer_id, rationale=vote.payload["reason"])
    (root / "rollback.json").write_text(vote.model_dump_json())
    return restored.current_version


def publish(
    store: Store, path: Path, source: Path, *, received: bool = False, approval: Path | None = None
) -> Publication:
    check(not store.cfg.trial, "Trial accounts cannot publish releases")
    check(
        source.is_dir()
        and not source.is_symlink()
        and all(
            not f.is_symlink()
            and (f.is_dir() or f.suffix in {".json", ".jsonl", ".md", ".txt", ".safetensors"})
            for f in source.rglob("*")
        ),
        "Only data and model weights are distributed",
    )
    bundle = load_release_bundle(path)
    root = store.cfg.root / "releases"
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        staging = Path(tmp)
        shutil.copytree(source, staging / "artifact")
        item = verify(store, bundle, staging / "artifact")
        original = item.proposal_origin == store.cfg.origin
        check(
            not item.proposals or original or received,
            "Publish proposed findings at their original contribution service",
        )
        ctl = controller(item.track)
        imported = import_verified_bundle_into_controller(
            ctl, bundle, expected_keys=store.cfg.reviewers, artifact_dir=staging / "artifact"
        )
        check(
            imported.final_state == "Promoted"
            or (imported.final_state == "Reproduced" and approval is not None),
            "Review and approve the reproduced candidate before publishing",
            409,
        )
        (staging / "bundle.json").write_text(bundle.model_dump_json())
        final = root / bundle.bundle_sha256
        if not final.exists():
            with zipfile.ZipFile(staging / "download.zip", "w") as z:
                z.write(staging / "bundle.json", "bundle.json")
                for f in (staging / "artifact").rglob("*"):
                    if f.is_file():
                        z.write(f, f.relative_to(staging))
            # Expose the archive only once the contributor check commits below.
            staging.rename(final)
        else:
            verify(store, bundle, final / "artifact")
    with store.db() as db:
        match = db.execute(
            "SELECT bundle FROM publications WHERE track=? AND version=?",
            (item.track, item.version),
        ).fetchone()
        check(not match or match[0] == bundle.bundle_sha256, "Immutable version conflict", 409)
        db.execute(
            "INSERT OR IGNORE INTO publications VALUES(?,?,?,?,?)",
            (item.track, item.version, bundle.bundle_sha256, item.model_dump_json(), now()),
        )
        for proposal in item.proposals if original else []:
            # Withdrawals and expiry share this transaction lock. A proposal removed
            # after signing must stop publication, not merely lose its reward.
            consent = db.execute(
                """SELECT 1 FROM proposals WHERE id=? AND
                ((state='review' AND created>=?) OR (state='released' AND release=?))""",
                (proposal, now() - store.cfg.feedback_days * 86400, bundle.bundle_sha256),
            ).fetchone()
            check(consent, "Contribution unavailable. Review and sign a new candidate.", 409)
            db.execute(
                """UPDATE proposals SET state='released',reviewed=?,release=?
                WHERE id=? AND state='review'""",
                (now(), bundle.bundle_sha256, proposal),
            )
            db.execute(
                """INSERT OR IGNORE INTO work
                SELECT id,owner,release,'knowledge',NULL,NULL FROM proposals
                WHERE id=? AND state='released' AND release=?""",
                (proposal, bundle.bundle_sha256),
            )
        if imported.final_state == "Reproduced":
            assert approval
            vote = decision(store, approval, "promote", item, bundle)
            ctl.promote(
                release_id=bundle.release_id,
                reviewer_id=vote.signer_id,
                rationale=vote.payload["reason"],
            )
            (final / "approval.json").write_text(vote.model_dump_json())
        baseline = ctl.get_accepted_baseline()
        check(
            baseline
            and baseline.current_version == item.version
            and baseline.last_release_id == bundle.release_id,
            "Release does not match the accepted baseline",
            409,
        )
    return item


def active(store: Store) -> dict[str, tuple[Publication, str]]:
    with store.db() as db:
        rows = db.execute("SELECT * FROM publications ORDER BY created DESC").fetchall()
    out = {}
    for track in {r["track"] for r in rows}:
        current = controller(track).get_accepted_baseline()
        for row in rows:
            if row["track"] == track and current and current.current_version == row["version"]:
                folder = store.cfg.root / "releases" / row["bundle"]
                bundle = load_release_bundle(folder / "bundle.json")
                check(bundle.bundle_sha256 == row["bundle"], "Release mismatch", 503)
                # Model weights are hashed at handoff. Recheck signed metadata and
                # the live knowledge manifest on each use, including after rollback.
                item = verify_manifest(store, bundle, folder / "artifact")
                check(
                    item.track == track
                    and item.version == current.current_version
                    and item.model_dump_json() == row["artifact"],
                    "Withdrawal or integrity failure",
                    503,
                )
                out[track] = (item, row["bundle"])
                break
    return out


def retrieve(items: dict[str, tuple[Publication, str]], question: str) -> list[Data]:
    return [
        dict(lesson.model_dump(), release=h)
        for _, (item, h) in sorted(items.items())
        for lesson in item.lessons
        if lesson.match.casefold() in question.casefold()
    ][:4]


def receive(store: Store, package: Path, approval: Path | None = None) -> str:
    """Receive a portable bundle. Importing evidence does not confer deployment authority."""
    check(not store.cfg.trial, "Trial cannot approve releases")
    with tempfile.TemporaryDirectory(dir=store.cfg.root) as tmp:
        folder = Path(tmp)
        with zipfile.ZipFile(package) as z:
            members = z.infolist()
            check(
                len(members) <= 4096 and sum(f.file_size for f in members) <= 64 * 1024**3,
                "Release too large",
            )
            for info in members:
                parts = info.filename.split("/")
                check(
                    (info.filename == "bundle.json" or parts[0] == "artifact" and len(parts) > 1)
                    and not any(x in {"", ".", ".."} or ":" in x or "\\" in x for x in parts)
                    and info.compress_type == zipfile.ZIP_STORED,
                    "Invalid release path",
                )
                target = folder.joinpath(*parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with z.open(info) as src, target.open("xb") as dest:
                    shutil.copyfileobj(src, dest)
        bundle = load_release_bundle(folder / "bundle.json")
        item = verify(store, bundle, folder / "artifact")
        result = import_verified_bundle_into_controller(
            controller(item.track),
            bundle,
            expected_keys=store.cfg.reviewers,
            artifact_dir=folder / "artifact",
        )
        if result.final_state == "Promoted" or approval:
            publish(
                store, folder / "bundle.json", folder / "artifact", received=True, approval=approval
            )
            return "Promoted"
        return result.final_state


def signed_adapter(store: Store, track: str, model: str, snapshot: str, version: str = "") -> Path:
    """Bind live MLX inference to independently accepted weights and exact base."""
    selected = active(store).get(track)
    if selected is None:
        raise LookupError("No active adapter")
    item, h = selected
    if (model, snapshot) != (item.deployment, item.base) or (version and item.version != version):
        raise LookupError("The accepted adapter has a different base or revision")
    root = store.cfg.root / "releases" / h
    folder = root / "artifact"
    bundle = load_release_bundle(root / "bundle.json")
    if bundle.bundle_sha256 != h or verify(store, bundle, folder) != item:
        raise LookupError("Adapter release changed")
    adapter = compatible_adapter(model, folder / "adapter")
    if adapter is None:
        raise LookupError("Invalid adapter for this model")
    return adapter


def desktop_sources(question: str) -> list[Data]:
    import os

    from .store import Settings

    path = os.environ.get("SIRI_ACCEPTED_LIBRARY")
    if not path:
        return []
    cfg = Settings.model_validate_json(Path(path).read_bytes())
    return retrieve(active(Store(cfg)), question)
