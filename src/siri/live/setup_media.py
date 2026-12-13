"""Provision local inference offline from supplied weights, or explicitly download Whisper."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from siri.provenance import sha256_file

CACHE = Path.home() / ".cache" / "siri" / "live"
SPEECH = CACHE / "ggml-tiny.en.bin"
WHISPER_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/ggml-tiny.en.bin"
WHISPER_SHA256 = "921e4cf8686fdd993dcd081a5da5b6c365bfde1162e72b08d75ac75289920b1f"
VISION_SOURCE = Path(__file__).with_name("vision.swift")


def vision_path() -> Path:
    return CACHE / ("vision-" + sha256_file(VISION_SOURCE)[:16])


def capabilities() -> dict[str, bool]:
    return {
        "speech": SPEECH.is_file() and find_spec("pywhispercpp") is not None,
        "vision": sys.platform == "darwin" and os.access(vision_path(), os.X_OK),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--speech", action="store_true", help="Download English Whisper Tiny (78 MB)"
    )
    group.add_argument("--weights", type=Path, help="Install an existing ggml-tiny.en.bin")
    parser.add_argument(
        "--vision", action="store_true", help="Build the native macOS Vision helper"
    )
    args = parser.parse_args()
    if not (args.speech or args.weights or args.vision):
        print(capabilities())
        return
    CACHE.mkdir(parents=True, exist_ok=True, mode=0o700)
    with TemporaryDirectory(dir=CACHE) as tmp:
        if args.speech or args.weights:
            if find_spec("pywhispercpp") is None:
                parser.error("Install the live-audio extra first.")
            if not SPEECH.is_file() or sha256_file(SPEECH) != WHISPER_SHA256:
                temp = Path(tmp) / SPEECH.name
                if args.weights:
                    shutil.copyfile(args.weights, temp)
                else:
                    with httpx.stream("GET", WHISPER_URL, follow_redirects=True, timeout=90) as r:
                        r.raise_for_status()
                        with temp.open("xb") as fp:
                            for part in r.iter_bytes():
                                if fp.tell() + len(part) > 77704715:
                                    parser.error("Unexpected weight size.")
                                fp.write(part)
                if sha256_file(temp) != WHISPER_SHA256:
                    parser.error("Whisper checksum failed.")
                temp.replace(SPEECH)
        if args.vision:
            if sys.platform != "darwin" or not shutil.which("swiftc"):
                parser.error("Vision requires macOS with the Swift compiler.")
            helper = Path(tmp) / "vision"
            subprocess.run(["swiftc", str(VISION_SOURCE), "-o", str(helper)], check=True)
            helper.replace(vision_path())
    print(capabilities())


if __name__ == "__main__":
    main()
