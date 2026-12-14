"""Assemble or verify a local UI preview. Optionally include qualified guide adapters."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey

from siri.node.export_pwa import export_github_pages_pwa


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def verify(archive: Path, pin: str) -> None:
    """Only accept an explicit public key. No trust in a key from the archive itself."""
    signature = archive.with_suffix(".sig").read_bytes()
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(pin)).verify(signature, archive.read_bytes())
    with ZipFile(archive) as z:
        files = z.namelist()
        manifest = json.loads(z.read("manifest.json"))
        if len(files) != len(set(files)) or set(files) != set(manifest["files"]) | {
            "manifest.json"
        }:
            raise ValueError("Unexpected contents")
        for name, value in manifest["files"].items():
            if (
                name.startswith("/")
                or "\\" in name
                or ".." in Path(name).parts
                or value != digest(z.read(name))
            ):
                raise ValueError("Invalid file or digest")
    print("Verified exact archive and all file digests")


def export_guide_adapter(ref: str) -> dict[str, bytes]:
    """Export inference-only settings and aggregate qualification, excluding local records."""
    from siri.specialization import competency as gate

    folder = gate.installed(ref)
    if folder is None or not re.fullmatch(r"mlx-community/[\w.-]+", ref):
        raise ValueError("No matching qualified local guide adapter")
    report = json.loads((folder / "qualification.json").read_bytes())
    config = json.loads((folder / "adapter_config.json").read_bytes())
    if config["fine_tune_type"] != "lora" or report["scope"] != "local-guide-v1":
        raise ValueError("Unsupported adapter type")
    public = {
        "model": ref,
        "num_layers": int(config["num_layers"]),
        "fine_tune_type": "lora",
        "lora_parameters": {
            "rank": int(config["lora_parameters"]["rank"]),
            "dropout": float(config["lora_parameters"]["dropout"]),
            "scale": float(config["lora_parameters"]["scale"]),
        },
    }
    summary = {
        k: report[k]
        for k in ("scope", "model", "revision", "guide", "routing", "bench", "cases", "retrieved")
    }
    if "training_guide" in report:
        summary.update(
            training_guide=report["training_guide"],
            revised_topics=report["revised_topics"],
            revised_exact=report["revised_exact"],
        )
    for arm in ("baseline", "candidate"):
        summary[arm] = {
            k: report[arm][k] for k in ("recall", "grounded", "exact", "validation_loss")
        }

    def encode(value: object) -> bytes:
        return json.dumps(value, sort_keys=True, allow_nan=False).encode()

    weights = (folder / gate.WEIGHTS).read_bytes()
    if digest(weights) != report["files"][gate.WEIGHTS]:
        raise ValueError("Weights changed during export")
    files = {
        gate.WEIGHTS: weights,
        "adapter_config.json": encode(public),
        "adapter_manifest.json": encode(
            {"base_model_ref": ref, "status": "completed", "attribute": "platform"}
        ),
    }
    summary["files"] = {name: digest(data) for name, data in files.items()}
    files["qualification.json"] = encode(summary)
    pin = digest(files["qualification.json"])
    prefix = f"artifacts/platform/local/{gate.key(ref)}/"
    return {
        prefix + "active": pin.encode(),
        **{prefix + pin + "/" + name: data for name, data in files.items()},
    }


def build(
    archive: Path, deps: Path, signing_key: Path | None, guide_adapters: list[str] | None = None
) -> None:
    """Run under the freshly installed wheel, with the repository as the working directory."""
    from importlib.metadata import distribution

    dist = distribution("siri-research")
    if dist.read_text("direct_url.json") is None:
        raise ValueError("Install the local wheel by path into a fresh environment first")
    from urllib.parse import unquote, urlsplit

    provenance = json.loads(dist.read_text("direct_url.json") or "{}")
    origin = urlsplit(provenance["url"])
    wheel = Path(unquote(origin.path))
    if origin.scheme != "file" or wheel.suffix != ".whl" or not wheel.is_file():
        raise ValueError("Install the built wheel in an isolated environment first")
    expected = provenance["archive_info"].get("hashes", {}).get("sha256")
    if expected and digest(wheel.read_bytes()) != expected:
        raise ValueError("Wheel differs from the installed file")
    # Some installers omit the archive hash. Check installed payload bytes in either case.
    with ZipFile(wheel) as z:
        payloads = [
            name for name in z.namelist() if name.startswith("siri/") and not name.endswith("/")
        ]
        if not payloads or any(
            Path(str(dist.locate_file(name))).read_bytes() != z.read(name) for name in payloads
        ):
            raise ValueError("Installed package differs from the wheel")
    for target in (archive, archive.with_suffix(".sig"), archive.with_suffix(".pub")):
        if target.exists():
            raise FileExistsError(target)
    locked = subprocess.check_output(
        ["uv", "export", "--locked", "--offline", "--no-dev", "--no-emit-project", "--no-header"]
    )
    approved = set(re.findall(r"sha256:([0-9a-f]{64})", locked.decode()))
    files = {"requirements.txt": locked, "wheels/" + wheel.name: wheel.read_bytes()}
    with tempfile.TemporaryDirectory() as tmp:
        site = Path(tmp) / "site"
        for name in export_github_pages_pwa(site).files_written:
            files["site/" + name] = (site / name).read_bytes()
    for path in sorted(deps.glob("*.whl")):
        data = path.read_bytes()
        if digest(data) not in approved:
            raise ValueError("Unpinned dependency")
        files["wheels/" + path.name] = data
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["uv", "venv", "--offline", "--python", sys.executable, tmp], check=True)
        subprocess.run(
            [
                "uv",
                "pip",
                "install",
                "--offline",
                "--no-index",
                "--no-cache",
                "--find-links",
                str(deps),
                "--python",
                str(Path(tmp) / "bin/python"),
                str(wheel),
            ],
            check=True,
        )
    for ref in guide_adapters or []:
        files.update(export_guide_adapter(ref))
    files["README.txt"] = f"""SIRI personal workspace | Local preview
For a browser preview, run this from the extracted folder
    python3 -m http.server 8422 --bind 127.0.0.1 --directory site
Open http://127.0.0.1:8422/ and use a fresh browser profile. Stop with Control-C.
Guest history stays unencrypted on this browser. A SIRI ID opens a separate encrypted
workspace. Use only test information. This static copy has no connected ledger.
Do not share your passphrase, recovery kit or keys. Base model weights are separate.

For the node and CLI use Python 3.{sys.version_info.minor} on {platform.system()}
{platform.machine()}.
    python3.{sys.version_info.minor} -m venv .venv
    .venv/bin/python -m pip install --no-index --find-links wheels wheels/{wheel.name}
    .venv/bin/siri workspace --inspect
    .venv/bin/siri workspace
Open http://127.0.0.1:8421/ for personal chat. Start Ollama to reuse installed
local chat models. The core wheel set excludes the optional MLX runtime.
If you have a SIRI environment with mlx-lm already, use that environment instead.
Ask “What does SIRI stand for?” or open SIRI guide. The guide works without model weights.
Optional guide adapters in this preview: {", ".join(guide_adapters or []) or "none"}.
For automatic pairing, start the local workspace from this directory with a matching
installed MLX model and runtime. Run `siri knowledge status` to check pairing.
See docs/workspace in the source checkout for the isolated test harness.
This is a development build. It has no independent release approval or live payment access.
""".encode()
    manifest = {
        "kind": "siri.workspace.preview.v1",
        "python": platform.python_version(),
        "platform": platform.platform(),
        "files": {k: digest(v) for k, v in files.items()},
    }
    files["manifest.json"] = json.dumps(manifest, indent=2, sort_keys=True).encode()
    if signing_key:
        if not signing_key.is_file() or signing_key.stat().st_mode & 0o077:
            raise ValueError("Expected a private file with a 32-byte Ed25519 signing seed")
        key = Ed25519PrivateKey.from_private_bytes(signing_key.read_bytes())
    else:
        print("One-use preview signing key. No release authority.")
        key = Ed25519PrivateKey.generate()
    pin = key.public_key().public_bytes_raw().hex()
    with ZipFile(archive, "x", compression=ZIP_DEFLATED) as z:
        for name, payload in sorted(files.items()):
            z.writestr(name, payload)
    with archive.with_suffix(".sig").open("xb") as f:
        f.write(key.sign(archive.read_bytes()))
    with archive.with_suffix(".pub").open("x") as f:
        f.write(pin + "\n")
    verify(archive, pin)
    print("Public key", pin)
    print("SHA256", digest(archive.read_bytes()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--verify", metavar="TRUSTED_PUBLIC_KEY_HEX")
    group.add_argument("--build", type=Path, metavar="DEPENDENCY_DIRECTORY")
    parser.add_argument("--signing-key", type=Path)
    parser.add_argument(
        "--guide-adapter",
        action="append",
        metavar="EXACT_MLX_MODEL",
        help="Include a locally qualified platform adapter. Repeat per model.",
    )
    args = parser.parse_args()
    if args.verify:
        verify(args.archive, args.verify)
    else:
        build(args.archive, args.build, args.signing_key, args.guide_adapter)
