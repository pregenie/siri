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
MODEL_ROOT = "onnx/models/main/validated/vision/classification/"
OBJECTS = CACHE / "mobilenetv2-7.onnx"
LABELS = CACHE / "synset.txt"
VISION_FILES = (
    (
        OBJECTS,
        "https://media.githubusercontent.com/media/"
        + MODEL_ROOT
        + "mobilenet/model/mobilenetv2-7.onnx",
        "c1c513582d56afceff8516c73804e484c81c6a830712ab6d682253f4a3cd042f",
        14246826,
    ),
    (
        LABELS,
        "https://raw.githubusercontent.com/" + MODEL_ROOT + "synset.txt",
        "acf75ef0abe89694b19056e0796401068b459c457baa30335f240c7692857355",
        31675,
    ),
)


def vision_path() -> Path:
    return CACHE / ("vision-" + sha256_file(VISION_SOURCE)[:16])


def vision_backend() -> str | None:
    if (
        all(path.is_file() for path, *_ in VISION_FILES)
        and find_spec("onnxruntime")
        and shutil.which("tesseract")
    ):
        return "tesseract-mobilenet"
    if sys.platform == "darwin" and os.access(vision_path(), os.X_OK):
        return "apple-vision"
    return None


def capabilities() -> dict[str, bool]:
    return {
        "speech": SPEECH.is_file() and find_spec("pywhispercpp") is not None,
        "vision": bool(vision_backend()),
    }


def main() -> None:
    from siri.node.network import service_access

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--speech", action="store_true", help="Download English Whisper Tiny (78 MB)"
    )
    group.add_argument("--weights", type=Path, help="Install an existing ggml-tiny.en.bin")
    parser.add_argument(
        "--vision", action="store_true", help="Set up automatic image and text recognition"
    )
    parser.add_argument("--portable", action="store_true", help="Use Tesseract and CPU ONNX")
    args = parser.parse_args()
    if not (args.speech or args.weights or args.vision or args.portable):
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
                    service_access(WHISPER_URL)
                    with httpx.stream(
                        "GET", WHISPER_URL, trust_env=False, follow_redirects=False, timeout=90
                    ) as r:
                        r.raise_for_status()
                        with temp.open("xb") as fp:
                            for part in r.iter_bytes():
                                if fp.tell() + len(part) > 77704715:
                                    parser.error("Unexpected weight size.")
                                fp.write(part)
                if sha256_file(temp) != WHISPER_SHA256:
                    parser.error("Whisper checksum failed.")
                temp.replace(SPEECH)
        if args.portable or (
            args.vision and (sys.platform != "darwin" or not shutil.which("swiftc"))
        ):
            if find_spec("onnxruntime") is None or not shutil.which("tesseract"):
                parser.error("Install the live-vision extra and Tesseract with English on PATH.")
            languages = subprocess.check_output(["tesseract", "--list-langs"], timeout=10)
            if b"eng" not in languages.splitlines():
                parser.error("Install English (eng) data for Tesseract.")
            for target, url, digest, size in VISION_FILES:
                if target.is_file() and sha256_file(target) == digest:
                    continue
                stage = Path(tmp) / target.name
                service_access(url)
                with httpx.stream(
                    "GET", url, trust_env=False, follow_redirects=False, timeout=120
                ) as r:
                    r.raise_for_status()
                    with stage.open("xb") as fp:
                        for part in r.iter_bytes():
                            if fp.tell() + len(part) > size:
                                parser.error("Unexpected vision file size.")
                            fp.write(part)
                if sha256_file(stage) != digest:
                    parser.error("Vision checksum failed.")
                stage.replace(target)
        elif args.vision:
            helper = Path(tmp) / "vision"
            subprocess.run(["swiftc", str(VISION_SOURCE), "-o", str(helper)], check=True)
            helper.replace(vision_path())
    print(capabilities())


if __name__ == "__main__":
    main()
