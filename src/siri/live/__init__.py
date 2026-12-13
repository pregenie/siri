"""Local, observation-only Real-Time Observation and Response Engine."""

from pathlib import Path

# The checkout and wheel share the exact browser code published on GitHub Pages.
WEB = Path(__file__).with_name("web")
if not WEB.is_dir():
    WEB = Path(__file__).resolve().parents[3] / "docs" / "live"
