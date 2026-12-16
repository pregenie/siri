"""Copy one explicitly selected installer and its exact digest to the website staging area."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path


def stage(directory: Path, source: Path, release: bool) -> None:
    valid = {
        "SIRI-Mac-arm64.dmg",
        "SIRI-Mac-x86_64.dmg",
        "SIRI-Linux-amd64.deb",
        "SIRI-Windows-x64.exe",
    }
    if source.name not in valid or source.is_symlink() or not source.is_file():
        raise ValueError("Select a known installer")
    directory.mkdir(exist_ok=True, parents=True)
    with source.open("rb") as f:
        sha = hashlib.file_digest(f, "sha256").hexdigest()
    name = source.name
    catalog = directory / "catalog.json"
    items = json.loads(catalog.read_bytes())["packages"] if catalog.is_file() else []
    keep = [p for p in items if p["file"] != name]
    channel = "release" if release else "test"
    if any(item["channel"] != channel for item in keep):
        raise ValueError("Keep release and test artifacts separate")
    package = {"file": name, "sha256": sha, "size": source.stat().st_size, "channel": channel}
    shutil.copy2(source, directory / name)
    (directory / (name + ".sha256")).write_text(f"{sha}  {name}\n")
    temporary = catalog.with_suffix(".tmp")
    temporary.write_text(json.dumps({"packages": [*keep, package]}, indent=2))
    temporary.replace(catalog)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("installer", type=Path)
    parser.add_argument("directory", type=Path)
    parser.add_argument(
        "--approved-release",
        action="store_true",
        help="Use only for signed, verified release artifacts",
    )
    args = parser.parse_args()
    stage(args.directory, args.installer, args.approved_release)
