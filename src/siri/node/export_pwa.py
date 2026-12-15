"""Static GitHub Pages PWA exporter ($0 hosting, zero server lock-in)."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

from pydantic import BaseModel

from siri.live import WEB

_ASSETS_DIR = Path(__file__).resolve().parent / "assets"


class PwaExportResult(BaseModel):
    """Summary of exported static GitHub Pages PWA bundle."""

    out_dir: str
    files_written: list[str]


def export_github_pages_pwa(out_dir: Path) -> PwaExportResult:
    """Export standalone SIRI Phone PWA (index.html, manifest, sw.js, logo, favicon) to out_dir."""
    from siri.node.server import get_classic_html, get_pwa_html

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    # Rewrite absolute root asset paths to relative './' so GitHub Pages subpath (/siri/) works!
    html = (
        get_classic_html()
        .replace(
            '<div class="tabs">',
            '<div class="tabs">\n    <a href="./live/" class="tab-btn" '
            'style="background:#064e3b;color:#a7f3d0;font-weight:600;text-decoration:none">'
            'Live observations</a>',
            1,
        )
        .replace('href="/favicon.ico"', 'href="./favicon.png"')
        .replace('href="/logo.jpeg"', 'href="./logo.jpeg"')
        .replace('src="/logo.jpeg"', 'src="./logo.jpeg"')
        .replace('href="/manifest.json"', 'href="./manifest.json"')
        .replace("register('/sw.js')", "register('./sw.js')")
    )
    (out_dir / "classic.html").write_text(html, encoding="utf-8")
    written.append("classic.html")
    (out_dir / "index.html").write_text(get_pwa_html(), encoding="utf-8")
    written.append("index.html")

    manifest = {
        "name": "SIRI Sovereign Node",
        "short_name": "SIRI",
        "start_url": "./",
        "display": "standalone",
        "background_color": "#18191c",
        "theme_color": "#18191c",
        "icons": [
            {"src": "./favicon.png", "sizes": "64x64", "type": "image/png"},
            {"src": "./logo.jpeg", "sizes": "512x512", "type": "image/jpeg"},
        ],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    written.append("manifest.json")

    (out_dir / "live").mkdir(exist_ok=True)
    for asset in [WEB.parent / "sw.js", *sorted(WEB.iterdir())]:
        if not asset.is_file() or asset.suffix not in {".css", ".js", ".json", ".html", ".wasm"}:
            continue
        name = asset.name if asset.parent != WEB else "live/" + asset.name
        target = out_dir / name
        if asset.resolve() != target.resolve():
            shutil.copy2(asset, target)
        written.append(name)

    shutil.copy2(_ASSETS_DIR / "favicon.png", out_dir / "favicon.png")
    written.append("favicon.png")
    shutil.copy2(_ASSETS_DIR / "siri-logo.jpeg", out_dir / "logo.jpeg")
    written.append("logo.jpeg")

    # Prevent GitHub Pages Jekyll from ignoring files/folders
    (out_dir / ".nojekyll").write_text("", encoding="utf-8")
    written.append(".nojekyll")

    return PwaExportResult(out_dir=str(out_dir), files_written=written)
