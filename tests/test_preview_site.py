"""The public link must only open an operator-selected, ready preview."""

from __future__ import annotations

import importlib
import io
from pathlib import Path
from unittest.mock import Mock

import pytest


def test_preview_gate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "scripts/desktop"))
    website = importlib.import_module("website")
    origin = "https://sifris.example"
    target = tmp_path / "published"
    client = Mock()
    monkeypatch.setattr(website, "urlopen", client)
    monkeypatch.setattr(website, "prepare", lambda output, *_: output.mkdir())
    for bad in ("", "http://sifris.example", origin + "/path", origin + "?host=another"):
        with pytest.raises(ValueError):
            website.build(target, bad, tmp_path, False, None, preview=True)
    client.assert_not_called()

    class Reply(io.BytesIO):
        status = 200
        url = origin + "/health"

    good = b'{"service":"sifris-public","ready":true,"mode":"preview"}'
    redirected = Reply(good)
    redirected.url = "https://other.example/health"
    for bad_reply in (Reply(b'{"ready":false}'), redirected):
        client.side_effect = [bad_reply]
        with pytest.raises(ValueError):
            website.build(target, origin, tmp_path, False, None, preview=True)
        assert not target.exists()
    login = Reply(b'<body data-hosted="1" data-preview="1"><script src="./site/public.js">')
    login.url = origin + "/public.html"
    client.side_effect = [Reply(good), login]
    website.build(target, origin, tmp_path, False, None, preview=True)
    page = (target / "index.html").read_text(encoding="utf8")
    assert 'data-service="preview"' in page and 'href="./app.html"' in page
    assert 'href="./public.html' not in page and 'href="#community"' in page
    assert origin + "/public.html" in page
    assert origin + "/public.html" in (target / "public.html").read_text(encoding="utf8")
    assert "https://crossformdev.com/about.html#philip-regenie" in page
    assert "Sifris was created by" in page
    sitemap = (target / "sitemap.xml").read_text()
    assert "<loc>https://pregenie.github.io/siri/</loc>" in sitemap
    assert sitemap.count("<loc>") == 3
    assert (target / "site" / "guide.css").is_file()
    for name in ("install.html", "local-ai.html"):
        url = f"https://pregenie.github.io/siri/{name}"
        assert f'href="./{name}"' in page and f"<loc>{url}</loc>" in sitemap
        guide = (target / name).read_text(encoding="utf8")
        assert f'<link rel="canonical" href="{url}">' in guide
        assert guide.count("<h1>") == 1 and 'href="./app.html' in guide
    verification = target / 'google29d0e65aef341acd.html'
    assert verification.read_text().strip() == 'google-site-verification: ' + verification.name
    key, = target.glob("?" * 32 + ".txt")
    assert key.read_text().strip() == key.stem
