"""Loopback-only file import. Decode untrusted bytes outside the web process."""

from __future__ import annotations

import asyncio
import json
import sys

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

from siri.live.api import local_only

PATH = "/api/workspace/extract"
LIMIT = 2 * 1024 * 1024


def extract(data: bytes, ext: str) -> dict[str, str]:
    from siri.workspace.documents import DOCUMENTS, MAX_TEXT, document
    from siri.workspace.media import CONTAINERS, IMAGES, media

    if not data or len(data) > LIMIT:
        raise ValueError("Empty or too large.")
    if ext in DOCUMENTS:
        text = document(data, ext)
        status = "Extracted document · check source locations and any OCR"
    elif ext in IMAGES or ext in CONTAINERS:
        text = media(data, ext)
        status = "Sampled observations · recognition is tentative"
    else:
        raise ValueError("Unsupported format.")
    text = text.replace("\x00", "").strip()
    if not text or len(text) > MAX_TEXT:
        raise ValueError("Empty or too much extracted text.")
    return {"text": text, "status": status}


def routes(app: FastAPI) -> None:
    lock = asyncio.Lock()

    @app.post(PATH)
    async def import_source(request: Request) -> Response:
        h = request.headers
        if not local_only(request) or h.get("x-siri-workspace") != "1":
            return JSONResponse({"detail": "Import on this computer only."}, 403)
        return await decode_request(request, lock)


async def decode_request(request: Request, lock: asyncio.Lock) -> Response:
    """Shared decoder. Each transport performs its own admission checks first."""
    h = request.headers
    if h.get("content-type") != "application/octet-stream":
        return JSONResponse({"detail": "Expected a file."}, 415)
    size = h.get("content-length", "")
    if (
        len(size) > 8
        or not size.isdigit()
        or not 0 < int(size) <= LIMIT
        or "transfer-encoding" in h
    ):
        return JSONResponse({"detail": "Choose a nonempty file up to 2 MiB."}, 413)
    ext = request.query_params.get("format", "").lower()
    if not ext.isascii() or not ext.isalnum() or len(ext) > 8:
        return JSONResponse({"detail": "Missing file type."}, 400)
    async with lock:
        data = await request.body()
        if len(data) != int(size):
            return JSONResponse({"detail": "Incomplete upload."}, 400)
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "siri.workspace.imports",
            ext,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            raw, _ = await asyncio.wait_for(proc.communicate(data), timeout=120)
            if not proc.returncode:
                return JSONResponse(json.loads(raw), headers={"Cache-Control": "no-store"})
        except (ValueError, TimeoutError, BrokenPipeError):
            pass
        finally:
            if proc.returncode is None:
                proc.kill()
                await proc.wait()
    return JSONResponse(
        {"detail": "Cannot read this file. Check its format, protection, size or duration."},
        422,
    )


if __name__ == "__main__":
    if sys.platform != "win32":
        import resource

        resource.setrlimit(resource.RLIMIT_CPU, (100, 110))
        if sys.platform == "linux":
            resource.setrlimit(resource.RLIMIT_AS, (4 * 1024**3, 4 * 1024**3))
    print(json.dumps(extract(sys.stdin.buffer.read(LIMIT + 1), sys.argv[1])))
