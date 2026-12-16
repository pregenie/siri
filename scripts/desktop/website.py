"""Stage the public site without any private state, drafts or test installers."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
from pathlib import Path

from prepare import prepare, root


def build(target: Path, service: str, cache: Path, fetch: bool, installers: Path | None) -> None:
    if service and not re.fullmatch(r"https://[a-z0-9][a-z0-9.-]*[a-z0-9](:[0-9]{1,5})?", service):
        raise ValueError("Specify the qualified HTTPS origin without a path")
    docs = root / "docs"
    target.mkdir(parents=True, exist_ok=False)
    for name in ("live", "site"):
        shutil.copytree(docs / name, target / name, ignore=shutil.ignore_patterns(".DS_Store"))
    for name in (
        "app.html",
        "classic.html",
        "index.html",
        "public.html",
        "favicon.png",
        "sw.js",
        "logo.jpeg",
        "manifest.json",
    ):
        shutil.copy2(docs / name, target / name)
    (target / ".nojekyll").touch()
    downloads = target / "downloads"
    prepare(downloads, cache, fetch)
    packages = []
    if installers:
        index = json.loads((installers / "catalog.json").read_bytes())
        for item in index["packages"]:
            name = item["file"]
            if item["channel"] != "release" or not re.fullmatch(
                r"SIRI-[a-zA-Z0-9-]+\.(exe|deb|dmg)", name
            ):
                raise ValueError("Use qualified release builds only")
            src = installers / name
            with src.open("rb") as stream:
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
            if sha != item["sha256"] or src.stat().st_size != item["size"] or src.is_symlink():
                raise ValueError("Installer changed")
            shutil.copyfile(src, downloads / name)
            packages.append(item)
    (downloads / "catalog.json").write_text(json.dumps({"packages": packages}))
    local = target / "app.html"
    local.write_text(
        local.read_text(encoding="utf8").replace("<body>", '<body data-starter="1">'),
        encoding="utf8",
    )
    home = target / "index.html"
    page = home.read_text(encoding="utf8").replace(
        '<body id="overview">', '<body id="overview" data-starter="1" data-downloads>'
    )
    if service:
        page = page.replace("data-downloads>", 'data-downloads data-service="public">')
        page = page.replace('href="./public.html', 'href="' + service + "/public.html")
        access = target / "public.html"
        access.write_text(
            '<!doctype html><html lang="en"><meta charset="utf-8">'
            + '<meta name="referrer" content="no-referrer"><title>Sifris Public · AI We Own</title>'
            + '<meta http-equiv="refresh" content="0;url='
            + service
            + '/public.html">'
            + '<a href="'
            + service
            + '/public.html">Open Sifris Public</a></html>'
        )
    home.write_text(page, encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("target", type=Path)
    parser.add_argument("--service", default="")
    parser.add_argument("--cache", type=Path, default=root / "artifacts/download-cache")
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--installers", type=Path)
    args = parser.parse_args()
    build(args.target, args.service, args.cache, args.fetch, args.installers)
