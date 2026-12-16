"""Prepare a first-party, offline starter model. Never use an account or runtime state."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

root = Path(__file__).resolve().parents[2]
part_size = 8 * 1024 * 1024


def prepare(output: Path, cache: Path, fetch: bool) -> None:
    assets = json.loads((root / "docs/live/assets.json").read_bytes())
    core = output / "core"
    core.mkdir(parents=True, exist_ok=True)
    cache.mkdir(parents=True, exist_ok=True)
    total = 0
    notices = [
        "Sifris Local starter model. Unmodified distribution files.",
        "SmolLM2 135M Instruct by Hugging Face and ONNX Community. Apache-2.0.",
        "Transformers.js by Hugging Face. Apache-2.0. ONNX Runtime by Microsoft. MIT.",
    ]
    for entry in assets.values():
        if entry["group"] not in ("language", "runtime"):
            continue
        link, sha, size = entry["url"], entry["sha256"], entry["size"]
        if (
            urlsplit(link).scheme != "https"
            or urlsplit(link).hostname not in {"huggingface.co", "cdn.jsdelivr.net"}
            or len(bytes.fromhex(sha)) != 32
        ):
            raise ValueError("Invalid model source")
        f = cache / sha
        if fetch and not f.exists():
            with urlopen(link, timeout=150) as r:
                data = r.read(size + 1)
        else:
            data = f.read_bytes()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("Unexpected contents for " + link)
        if not f.exists():
            f.write_bytes(data)
        for i, start in enumerate(range(0, size, part_size)):
            (core / f"{sha}.{i}.bin").write_bytes(data[start : start + part_size])
        total += size
        notices.append(link + "  " + sha)
    notices.extend(
        [(root / "LICENSE").read_text(), (root / "scripts/desktop/ONNX-LICENSE.txt").read_text()]
    )
    (core / "NOTICES.txt").write_text("\n".join(notices), encoding="utf-8")
    (core / "ready.json").write_text(json.dumps({"bytes": total, "version": 1}))
    print(f"Prepared {total:,} bytes under {core}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("directory", type=Path)
    parser.add_argument("--cache", type=Path, default=root / "artifacts/download-cache")
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    prepare(args.directory, args.cache, args.fetch)
