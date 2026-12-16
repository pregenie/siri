"""Tests for live Ask Sifris enriched API, Security & Research UI panel, and GitHub Pages export."""

from __future__ import annotations

from pathlib import Path

from siri.node.export_pwa import export_github_pages_pwa
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app


def test_ask_siri_rich_endpoint_and_security_research_ui(tmp_path: Path) -> None:
    def _rich_fn(question: str) -> dict[str, object]:
        return {
            "answer": "supported",
            "epistemic_status": "verified_fact",
            "confidence": 0.92,
            "cited_records": ["R1", "R2"],
            "reasoning": f"Verified independently for: {question[:30]}",
        }

    node_app = create_node_app(
        database_url=f"sqlite:///{tmp_path / 'ui_ask.db'}",
        host_node_id="ask-node",
        live_answer_rich_fn=_rich_fn,
        active_model_label="Qwen2.5-1.5B + siri-qwen25-15b-multi-suite-mlx-lora (MLX)",
    )
    with paired_client(node_app) as client:
        st = client.get("/api/ask/status").json()
        assert st["live_model_wired"] is True
        assert "siri-qwen25-15b-multi-suite-mlx-lora" in st["active_model_label"]

        ans = client.post(
            "/api/p2p/ask",
            json={"question": "Claim: Pump 2 ran cleanly. Records: [R1] ok [R2] ok"},
        ).json()
        assert ans["answer"] == "supported"
        assert (
            ans["epistemic_status"] == "unknown"
        )  # model labels and citations alone are insufficient
        assert ans["confidence"] == 0.92
        assert ans["cited_records"] == ["R1", "R2"]
        assert "siri-qwen25-15b-multi-suite-mlx-lora" in ans["active_model_label"]
        assert ans["latency_ms"] >= 0.0

        html = client.get("/classic.html").text
        assert "Ask Sifris" in html
        assert "Security &amp; Research" in html
        assert "51.3% → 76.3%" in html
        assert "99.99% shed" in html
        assert "refreshSecurityPanel()" in html


def test_exported_github_pages_pwa_contains_verified_alpha1_milestones(tmp_path: Path) -> None:
    out_dir = tmp_path / "docs_export"
    export_github_pages_pwa(out_dir)
    html = (out_dir / "classic.html").read_text(encoding="utf-8")
    assert "Qwen2.5-1.5B (4 suites, n=156)" in html
    assert "Google Gemma-3-1B (n=156)" in html
    assert "rel-siri-qwen25-15b-multi-suite-v1" in html
    assert "Ask Sifris — Sovereign Local AI" in html
