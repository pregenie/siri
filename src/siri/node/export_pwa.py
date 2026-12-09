"""Static GitHub Pages PWA exporter ($0 hosting, zero server lock-in)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from pydantic import BaseModel

from siri.node.daemon import build_background_service_manifest
from siri.node.platforms import PlatformRegistry

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


class PwaExportResult(BaseModel):
    """Summary of exported static GitHub Pages PWA bundle."""

    out_dir: str
    files_written: list[str]


def export_github_pages_pwa(out_dir: Path) -> PwaExportResult:
    """Export standalone SIRI Phone PWA (index.html, manifest, sw.js, logo, favicon) to out_dir."""
    from siri.node.server import get_pwa_html

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    # Rewrite absolute root asset paths to relative './' so GitHub Pages subpath (/siri/) works!
    html = (
        get_pwa_html()
        .replace('href="/favicon.ico"', 'href="./favicon.png"')
        .replace('href="/logo.jpeg"', 'href="./logo.jpeg"')
        .replace('src="/logo.jpeg"', 'src="./logo.jpeg"')
        .replace('href="/manifest.json"', 'href="./manifest.json"')
        .replace("register('/sw.js')", "register('./sw.js')")
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    written.append("index.html")

    manifest = {
        "name": "SIRI Sovereign Node",
        "short_name": "SIRI",
        "start_url": "./",
        "display": "standalone",
        "background_color": "#0b1120",
        "theme_color": "#0f172a",
        "icons": [
            {"src": "./favicon.png", "sizes": "64x64", "type": "image/png"},
            {"src": "./logo.jpeg", "sizes": "512x512", "type": "image/jpeg"},
        ],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    written.append("manifest.json")

    reg = PlatformRegistry()
    mobile_spec = next(
        (s for s in reg.list_platforms() if s.platform_id == "mobile_pwa"),
        reg.list_platforms()[0],
    )
    sw_manifest = build_background_service_manifest(node_id="gh-pages", spec=mobile_spec)
    sw_js = (
        sw_manifest.content.replace("'/'", "'./'")
        .replace("'/manifest.json'", "'./manifest.json'")
        .replace("'/favicon.ico'", "'./favicon.png'")
        .replace("'/logo.jpeg'", "'./logo.jpeg'")
    )
    (out_dir / "sw.js").write_text(sw_js, encoding="utf-8")
    written.append("sw.js")

    shutil.copy2(_ASSETS_DIR / "favicon.png", out_dir / "favicon.png")
    written.append("favicon.png")
    shutil.copy2(_ASSETS_DIR / "siri-logo.jpeg", out_dir / "logo.jpeg")
    written.append("logo.jpeg")

    # Prevent GitHub Pages Jekyll from ignoring files/folders
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    written.append(".nojekyll")

    return PwaExportResult(out_dir=str(out_dir), files_written=written)
