"""Keep the supplied plan intact and check the preview verification boundary."""

import hashlib
import json
import re
from pathlib import Path
from zipfile import ZipFile

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.workspace_bundle import verify


def test_original_plan_has_one_report_per_case() -> None:
    root = Path(__file__).resolve().parents[1]
    raw = (root / "tests/workspace/acceptance.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == (
        "48b6b5074e14302934e8666d1c1fead69095c4aeb386a29cd33ee04b921a30f9"
    )
    plan = json.loads(raw)["cases"]
    assert len(plan) == len({item["id"] for item in plan}) == 32
    for milestone in range(6):
        report = (root / f"docs/workspace/M{milestone}.md").read_text()
        rows = re.findall(r"^\| ([A-Z]+-\d+) \| (Local|Partial|Field) \|", report, re.M)
        assert [case for case, _ in rows] == [
            item["id"] for item in plan if item["milestone"] == milestone
        ]


def test_preview_requires_exact_archive_and_trusted_key(tmp_path: Path) -> None:
    key = Ed25519PrivateKey.generate()
    pin = key.public_key().public_bytes_raw().hex()
    archive = tmp_path / "test.zip"
    with ZipFile(archive, "x") as bundle:
        bundle.writestr(
            "manifest.json",
            json.dumps({"files": {"site/index.html": hashlib.sha256(b"ok").hexdigest()}}),
        )
        bundle.writestr("site/index.html", b"ok")
    sig = archive.with_suffix(".sig")
    sig.write_bytes(key.sign(archive.read_bytes()))
    verify(archive, pin)
    with pytest.raises(InvalidSignature):
        verify(archive, Ed25519PrivateKey.generate().public_key().public_bytes_raw().hex())
    with ZipFile(archive, "a") as bundle:
        bundle.writestr("unexpected.js", b"unknown")
    with pytest.raises(InvalidSignature):
        verify(archive, pin)
    sig.write_bytes(key.sign(archive.read_bytes()))
    with pytest.raises(ValueError, match="Unexpected"):
        verify(archive, pin)
