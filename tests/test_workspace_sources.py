"""Local decoder and signed single-query evidence controls, with no external network."""

from __future__ import annotations

import json
import math
import struct
import wave
from io import BytesIO
from pathlib import Path
from typing import Any
from zipfile import ZipFile

import av
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from PIL import Image
from pillow_heif import register_heif_opener

from siri.identity import vault
from siri.identity.records import READ, Denied
from siri.identity.service import Commands, signed_request
from siri.node import network
from siri.workspace import imports, research

HEADERS = {"X-SIRI-Workspace": "1", "Content-Type": "application/octet-stream"}


def test_loopback_only() -> None:
    app = FastAPI()
    imports.routes(app)
    path = imports.PATH + "?format=html"
    data = b"<p>Reference 18</p><script>doNothing()</script>"
    with TestClient(app) as client:
        assert client.post(path, content=data).status_code == 403
        for key, value in [("Origin", "https://example.org"), ("X-Forwarded-For", "192.0.2.3")]:
            assert (
                client.post(path, content=data, headers={**HEADERS, key: value}).status_code == 403
            )
        assert client.post(path, content=data, headers=HEADERS).json()["text"] == "Reference 18"
        assert (
            client.post(path, content=b"A" * (imports.LIMIT + 1), headers=HEADERS).status_code
            == 413
        )
        assert (
            client.post(imports.PATH + "?format=pdf", content=b"no", headers=HEADERS).status_code
            == 422
        )


def test_documents() -> None:
    for ext, path in [("docx", "word/document.xml"), ("pptx", "ppt/slides/slide1.xml")]:
        buf = BytesIO()
        with ZipFile(buf, "w") as z:
            z.writestr(path, "<root><p><r><t>Test</t></r><r><t> 451</t></r></p></root>")
        assert "Test 451" in imports.extract(buf.getvalue(), ext)["text"]
    assert "hidden" not in imports.extract(b"<style>hidden</style><h1>Visible</h1>", "html")["text"]


@pytest.mark.parametrize("ext", ["jpg", "jpeg", "png", "gif", "tiff", "tif", "webp", "heic"])
def test_image(ext: str) -> None:
    register_heif_opener()
    buf = BytesIO()
    im = Image.new("RGB", (128, 96), "white")
    im.save(buf, format={"jpg": "JPEG", "tif": "TIFF", "heic": "HEIF"}.get(ext, ext.upper()))
    result = imports.extract(buf.getvalue(), ext)
    assert "128 × 96" in result["text"] and "Brightness" in result["text"]


@pytest.mark.parametrize("ext", ["mp4", "mov", "avi", "webm"])
def test_video(ext: str) -> None:
    buf = BytesIO()
    with av.open(buf, "w", format=ext) as out:
        stream = out.add_stream("libvpx-vp9" if ext == "webm" else "mpeg4", rate=2)
        stream.codec_context.width = 128
        stream.codec_context.height = 96
        for color in ["black", "white", "black"]:
            for packet in stream.encode(
                av.VideoFrame.from_image(Image.new("RGB", (128, 96), color))
            ):
                out.mux(packet)
        for packet in stream.encode():
            out.mux(packet)
    text = imports.extract(buf.getvalue(), ext)["text"]
    assert "Video 0.00" in text and "Mean visual change" in text


def test_audio() -> None:
    buf = BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", "NONE"))
        wav.writeframes(
            b"".join(
                struct.pack("<h", int(15000 * math.sin(math.tau * i * 440 / 16000)))
                for i in range(4000)
            )
        )
    assert "440.0 Hz" in imports.extract(buf.getvalue(), "wav")["text"]


def test_research_access(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import secrets
    import socket
    import time

    import httpx
    from network_fixtures import verify_fixture

    from siri.crypto_gate.rehearsal import Simulation

    url = f"sqlite:///{tmp_path}/plan.db"
    sim = Simulation()
    c = Commands(url)
    a = vault.create("Owner", c.ledger)
    key = vault.key(a["device"]).public_key_hex
    sid = c.execute(signed_request(a, c.ledger, "unlock", {}))["session"]
    args = {"kind": "web", "query": "walks"}

    def request() -> dict[str, Any]:
        return signed_request(a, c.ledger, "investigate", args, sid=sid)

    with pytest.raises(Denied):
        c.execute(request())
    verify_fixture(url, "workspace", c.ledger, key, sim)
    with pytest.raises(Denied):
        c.execute(request())
    a = vault.advance(
        a, {key: vault.grant("Owner", READ + ["inputs.send", "research.read"], c.ledger)}
    )
    sid = c.execute(signed_request(a, c.ledger, "unlock", {}))["session"]
    monkeypatch.delenv("SIRI_NETWORK_SESSIONS", raising=False)
    with pytest.raises(Denied, match="approved service"):
        c.execute(request())
    origin = "https://html.duckduckgo.com"
    path = tmp_path / "operator.json"
    token = secrets.token_hex(32)
    path.write_text(json.dumps({origin: {"service": token, "expires": int(time.time()) + 120}}))
    path.chmod(0o600)
    monkeypatch.setenv("SIRI_NETWORK_TRUST_DB", url)
    monkeypatch.setenv("SIRI_NETWORK_SESSIONS", str(path))
    with pytest.raises(Denied, match="approved service"):
        c.execute(request())
    verify_fixture(url, "service", origin, network.fingerprint(token), sim)
    calls = []

    def fixture(req: httpx.Request) -> httpx.Response:
        assert req.url.host == "93.184.216.34"
        assert req.headers["host"] == "html.duckduckgo.com"
        assert req.extensions["sni_hostname"] == req.headers["host"]
        assert token not in str(req.headers)
        calls.append(req.url.raw_path)
        raw = (
            b'<div class="result"><a class="result__a" href="https://example.org/item">'
            b'Trail</a><p class="result__snippet">Walking paths</p></div>'
        )
        return httpx.Response(
            200, headers={"content-type": "text/html"}, stream=httpx.ByteStream(raw)
        )

    client = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(fixture), **kwargs)
    )
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *args, **kwargs: [(None, None, None, None, ("93.184.216.34", 443))],
    )
    signed = request()
    row = c.execute(signed)["results"][0]
    assert row["title"] == "Trail" and row["published"] == ""
    with pytest.raises(Denied):
        c.execute(signed)
    path.write_text("{}")
    with pytest.raises(Denied, match="approved service"):
        c.execute(request())
    assert calls == [b"/html/?q=walks"]


def test_origins_and_dates(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research, "service_access", lambda origin: None)
    for url in [
        "http://example.org",
        "https://127.0.0.1/",
        "https://abc@example.org/",
        "https://example.org:8443",
    ]:
        with pytest.raises(Denied):
            research.investigate("url", url)
    url = "https://example.org"
    entry = research.parse(
        "url",
        url,
        b'<meta name="citation_publication_date" content="2022-02-03">'
        b'<link rel="canonical" href="/report"><p>Test</p>',
    )[0]
    assert entry["original"] == url + "/report" and entry["published"] == "2022-02-03"
    article = {
        "title": "Study",
        "source": "MED",
        "id": "123",
        "doi": "10.1000/abc",
        "firstPublicationDate": "2022-01-01",
        "abstractText": "Report",
    }
    row = research.parse("papers", url, json.dumps({"resultList": {"result": [article]}}).encode())[
        0
    ]
    assert row["original"].endswith("10.1000/abc") and row["text"] == "Report"
    food = {
        "fdcId": 123,
        "description": "Example",
        "foodNutrients": [{"nutrientName": "Protein", "value": 6, "unitName": "g"}],
    }
    row = research.parse("food", url, json.dumps({"foods": [food]}).encode())[0]
    assert "Protein 6 g" in row["text"] and row["published"] == ""


def test_local_node_keeps_files_local(tmp_path: Path) -> None:
    from siri.node.server import create_node_app

    with TestClient(create_node_app(database_url=f"sqlite:///{tmp_path}/node.db")) as node:
        path = imports.PATH + "?format=html"
        assert (
            node.post(path, content=b"<p>Local only</p>", headers=HEADERS).json()["text"]
            == "Local only"
        )
        assert (
            node.post(
                path, content=b"test", headers={**HEADERS, "Forwarded": "for=outside"}
            ).status_code
            == 403
        )
        for script in ["reasoning", "attachments", "followup"]:
            assert node.get(f"/live/{script}.js").status_code == 200


def test_public_provider_metadata(monkeypatch: pytest.MonkeyPatch) -> None:
    import httpx

    url = "https://example.org/proof"
    data = b'<script type="application/ld+json">{"@graph":[{"datePublished":"2024-01"}]}</script>'
    assert research.parse("url", url, data)[0]["published"] == "2024-01"
    article = {
        "DOI": "10.0001/example",
        "title": ["A test"],
        "published": {"date-parts": [[2023, 1, 9]]},
    }
    row = research.parse("crossref", url, json.dumps({"message": {"items": [article]}}).encode())[0]
    assert row["published"] == "2023-01-09"
    assert row["url"] == row["original"] == "https://doi.org/10.0001/example"
    assert "Metadata only" in row["text"]
    records = [
        ("wiby", [{"URL": url, "Title": "Web", "Snippet": "<b>Report</b>"}]),
        ("wiki", {"query": {"search": [{"pageid": 123, "title": "Page", "snippet": "Report"}]}}),
        ("brave", {"web": {"results": [{"url": url, "title": "Result", "description": "Report"}]}}),
    ]
    for name, record in records:
        row = research.parse(name, url, json.dumps(record).encode())[0]
        assert row["text"] == "Report" and not row["published"]
    food = {
        "description": "OATS",
        "fdcId": 101,
        "brandName": "Sample",
        "servingSize": 40,
        "servingSizeUnit": "g",
    }
    row = research.parse("food", url, json.dumps({"foods": [food]}).encode())[0]
    assert "Sample" in row["title"] and "Label portion 40 g" in row["text"]
    calls = []

    def unavailable(target: str, kind: str) -> bytes:
        calls.append(kind)
        r = httpx.Request("GET", target)
        httpx.Response(503, request=r).raise_for_status()
        raise AssertionError

    monkeypatch.setattr(research, "_fetch", unavailable)
    with pytest.raises(Denied, match="503"):
        research.investigate("papers", "scheduling")
    assert calls == ["papers"]
