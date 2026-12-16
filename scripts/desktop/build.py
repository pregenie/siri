"""Build from an installed wheel in a dedicated packaging environment."""

from __future__ import annotations

import platform
import shutil
import subprocess
import sys
from importlib.metadata import distributions
from pathlib import Path

from PyInstaller.__main__ import run

root = Path(__file__).resolve().parents[2]
kit = root / "artifacts" / "desktop"
dist = kit / "output"
core = root / "artifacts/distribution/core"


def command(*args: str | Path) -> None:
    subprocess.run(args, check=True)


def build() -> None:
    if not (core / "ready.json").is_file():
        raise ValueError("Prepare the starter model first")
    kit.mkdir(parents=True, exist_ok=True)
    notices = kit / "notices"
    notices.mkdir(exist_ok=True)
    for package in distributions():
        for name in package.files or []:
            if ".dist-info" in str(name) and name.name.lower().startswith(
                ("notice", "license", "copying")
            ):
                shutil.copy2(package.locate_file(name), notices / (package.name + "-" + name.name))
    run(
        [
            "--name",
            "SIRI",
            "--onedir",
            "--windowed",
            "--noconfirm",
            "--noupx",
            "--distpath",
            str(dist),
            "--specpath",
            str(kit),
            "--workpath",
            str(kit / "work"),
            "--icon",
            str(root / "docs/site/siri-512.png"),
            "--collect-data",
            "siri",
            "--collect-all",
            "av",
            "--collect-all",
            "pypdfium2_raw",
            "--hidden-import",
            "siri.workspace.imports",
            "--hidden-import",
            "uvicorn.logging",
            "--hidden-import",
            "uvicorn.loops.asyncio",
            "--hidden-import",
            "uvicorn.protocols.http.h11_impl",
            "--hidden-import",
            "uvicorn.lifespan.on",
            "--exclude-module",
            "tkinter",
            "--add-data",
            str(core) + ":starter",
            "--add-data",
            str(notices) + ":notices",
            *(
                ["--osx-bundle-identifier", "org.sovereignforlife.siri.local"]
                if sys.platform == "darwin"
                else []
            ),
            str(root / "scripts/desktop/launch.py"),
        ]
    )
    if sys.platform == "darwin":
        import tempfile

        with tempfile.TemporaryDirectory(dir=kit) as folder:
            stage = Path(folder)
            command("ditto", dist / "SIRI.app", stage / "SIRI.app")
            (stage / "Applications").symlink_to("/Applications")
            command(
                "hdiutil",
                "create",
                "-ov",
                "-volname",
                "SIRI Local",
                "-srcfolder",
                stage,
                "-format",
                "UDZO",
                kit / f"SIRI-Mac-{platform.machine()}.dmg",
            )
    elif sys.platform == "win32":
        command("iscc", root / "scripts/desktop/windows.iss")
    elif sys.platform == "linux":
        import tempfile

        with tempfile.TemporaryDirectory(dir=kit) as folder:
            stage = Path(folder)
            arch = subprocess.check_output(["dpkg", "--print-architecture"], text=True).strip()
            shutil.copytree(dist / "SIRI", stage / "opt/siri", symlinks=True)
            (stage / "DEBIAN").mkdir()
            (stage / "DEBIAN/control").write_text(
                "Package: siri-local\nVersion: 0.1.0\nArchitecture: "
                + arch
                + "\nMaintainer: SIRI <noreply@github.com>\nDescription: SIRI Local workspace\n"
            )
            (stage / "usr/share/applications").mkdir(parents=True)
            shutil.copy2(root / "docs/site/siri-512.png", stage / "opt/siri/icon.png")
            (stage / "usr/share/applications/siri.desktop").write_text(
                "[Desktop Entry]\nName=SIRI\nType=Application\nExec=/opt/siri/SIRI\n"
                "Icon=/opt/siri/icon.png\nTerminal=false\nCategories=Utility;\n"
            )
            command(
                "dpkg-deb", "--build", "--root-owner-group", stage, kit / f"SIRI-Linux-{arch}.deb"
            )


if __name__ == "__main__":
    build()
