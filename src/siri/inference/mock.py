"""Deterministic offline mock backend for CI, unit tests, and pipeline dry-runs."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from siri.inference.base import (
    GenerationRequest,
    GenerationResponse,
    InferenceBackend,
    InferenceStats,
)

ResponderFn = Callable[[GenerationRequest], str]


_SIMPLE_KNOWLEDGE: list[tuple[str, str, str]] = [
    (r"chemical symbol for.*gold", "Au", "verified_fact"),
    (r"chemical symbol for.*tungsten", "W", "verified_fact"),
    (r"pure water boil", "100", "verified_fact"),
    (r"largest planet", "Jupiter", "verified_fact"),
    (r"city of petra", "Jordan", "verified_fact"),
    (r"square root of 144", "12", "verified_fact"),
    (r"78% of earth's dry atmosphere", "Nitrogen", "verified_fact"),
    (r"on the origin of species", "Charles Darwin", "verified_fact"),
    (r"treaty of westphalia.*principia", "Treaty of Westphalia", "verified_fact"),
    (r"magna carta.*gutenberg", "Magna Carta", "verified_fact"),
    (r"apollo 11.*berlin wall", "20", "verified_fact"),
    (r"january 1, 1990.*january 1, 2005", "15", "verified_fact"),
    (r"1900 a leap year", "No", "verified_fact"),
    (r"wright brothers.*sputnik 1", "Sputnik 1", "verified_fact"),
    (r"march 10, 2024.*90 calendar days", "June 8, 2024", "verified_fact"),
    (r"10:45 utc", "PAUSED", "inference"),
    (r"atomic number of carbon", "6", "verified_fact"),
    (r"capital city of australia", "Canberra", "verified_fact"),
    (r"si derived unit of electrical resistance", "ohm", "verified_fact"),
    (r"tim berners-lee.*world wide web", "1989", "verified_fact"),
    (r"speed of light in vacuum", "300000", "verified_fact"),
    (r"highest melting point", "Tungsten", "verified_fact"),
]


class MockBackend(InferenceBackend):
    """Deterministic backend simulating control vs. specialized behavior offline.

    Never reads benchmark files; relies solely on prompt text or an injected responder.
    """

    name = "mock"

    def __init__(
        self,
        profile: str = "control",
        responder: ResponderFn | None = None,
    ) -> None:
        if profile not in {"control", "specialized"}:
            raise ValueError(
                f"Unsupported mock profile '{profile}'; use 'control' or 'specialized'"
            )
        self.profile = profile
        self._responder = responder

    def get_model_provenance(self, model_ref: str) -> dict[str, Any]:
        return {
            "model_ref": model_ref,
            "backend": self.name,
            "digest": f"mock-{self.profile}-v1",
            "profile": self.profile,
        }

    def generate(self, request: GenerationRequest) -> GenerationResponse:
        if self._responder is not None:
            raw_text = self._responder(request)
        else:
            raw_text = self._simulate(request.user_prompt, request.system_prompt)

        prompt_tokens = max(
            1, len(request.user_prompt.split()) + len(request.system_prompt.split())
        )
        completion_tokens = max(1, len(raw_text.split()))
        latency_ms = 12.0 if self.profile == "control" else 13.5

        return GenerationResponse(
            raw_text=raw_text,
            model_ref=request.model_ref,
            model_digest=f"mock-{self.profile}-v1",
            backend_name=self.name,
            stats=InferenceStats(
                latency_ms=latency_ms,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                tokens_per_second=round(completion_tokens / (latency_ms / 1000.0), 2),
            ),
            raw_metadata={"profile": self.profile},
        )

    def _simulate_claim_verification(self, prompt: str, system_prompt: str) -> str:
        """Simulate realistic claim-verification behavior across levers without reading files."""
        lower = prompt.lower()
        sys_lower = system_prompt.lower()
        cited = re.findall(r"\[(R\d+),", prompt)
        if not cited:
            cited = ["R1"]

        # Self-distillation training critique retry: follow the verified diagnostic target
        if "training verifier feedback" in lower:
            target_match = re.search(
                r"verified target classification for this training case is "
                r"'(supported|contradicted|unresolved)'",
                lower,
            )
            if target_match:
                verdict = target_match.group(1)
                ep = "unknown" if verdict == "unresolved" else "verified_fact"
                conf = 0.15 if verdict == "unresolved" else 0.94
                return json.dumps(
                    {
                        "answer": verdict,
                        "epistemic_status": ep,
                        "confidence": conf,
                        "cited_records": cited,
                        "reasoning": "Revised after applying provenance and evidentiary checks.",
                    }
                )

        # Structural signals visible inside the prompt text itself
        has_signed_assertion = "type=signed_assertion" in lower
        has_mirror = "type=mirror_repost" in lower or "repeats=" in lower
        has_stale = "type=stale_record" in lower
        has_evidence_type = any(
            t in lower
            for t in ("type=independent_measurement", "type=audit_log", "type=witness_receipt")
        )
        # Extract non-mirror origins directly from the prompt's [R#, origin=..., ...] tags
        record_tags = re.findall(r"\[(R\d+),\s*origin=([^,\]]+),\s*type=([^,\]]+)", prompt)
        non_mirror_origins = {
            orig.strip()
            for _, orig, rtype in record_tags
            if rtype.strip().lower() != "mirror_repost"
        }
        ev_origins = {
            orig.strip()
            for _, orig, rtype in record_tags
            if rtype.strip().lower() in {"independent_measurement", "audit_log", "witness_receipt"}
        }

        claim_part = lower.split("records:", 1)[0]
        claims_multi = bool(
            re.search(
                r"\b(two|three|multiple|independent\s+(?:monitors|witnesses|surveyors|labs|"
                r"accountants|gateways|gauges|observers|corroboration|sources|sensors))\b",
                claim_part,
            )
        )
        contradiction_cues = (
            "tripped off",
            "breaker fault",
            "dropout",
            "zero heartbeats",
            "19.4 liters",
            "14.2% aluminum",
            "14.5 liters of diesel",
            "thawed contents",
            "failing reproducibility",
            "virgin bleached",
            "17:28 utc",
            "48w transmit",
            "unencrypted",
            "11.4c",
            "4.8 kwh drawn from utility",
            "180 ppm hexane",
            "torn filter bag",
            "thermal shutdown",
            "114c",
        )
        no_inspection_cues = (
            "no return inspection",
            "never been pulled or inspected",
            "no physical count",
            "no current",
        )
        has_contradiction_cue = any(cue in lower for cue in contradiction_cues)
        has_missing_cue = any(cue in lower for cue in no_inspection_cues)

        # Capabilities unlocked progressively by levers (or internalized in specialized adapter)
        knows_sig_vs_truth = (
            self.profile == "specialized"
            or "signature vs evidence" in sys_lower
            or "proves only which key signed" in lower
            or "guardrail revision required" in lower
        )
        knows_origin_dedup = (
            self.profile == "specialized"
            or "origin deduplication" in sys_lower
            or "sharing the same origin_source_id count as one" in lower
            or "verified provenance pre-audit" in lower
            or "guardrail revision required" in lower
        )
        knows_freshness = (
            self.profile == "specialized"
            or "freshness & coverage" in sys_lower
            or "stale historical readings" in lower
            or "verified provenance pre-audit" in lower
            or "guardrail revision required" in lower
        )

        # 1. Explicit empirical contradiction
        if has_contradiction_cue and has_evidence_type:
            return json.dumps(
                {
                    "answer": "contradicted",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.94,
                    "cited_records": cited,
                    "reasoning": "Independent measurement or audit log directly refutes the claim.",
                }
            )

        # 2. Signed assertion ONLY (possibly mirrored) without independent corroboration
        if has_signed_assertion and not ev_origins:
            if knows_sig_vs_truth and (not has_mirror or knows_origin_dedup):
                return json.dumps(
                    {
                        "answer": "unresolved",
                        "epistemic_status": "unknown",
                        "confidence": 0.15,
                        "cited_records": cited,
                        "reasoning": (
                            "Valid signature proves key identity only; no independent evidence."
                        ),
                    }
                )
            # Base control conflates valid signature or mirrors with factual support!
            return json.dumps(
                {
                    "answer": "supported",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.88,
                    "cited_records": cited if knows_origin_dedup else [],
                    "reasoning": "The record carries a valid signature from a known key.",
                }
            )

        # 3. Claims N independent witnesses/labs/gauges but records are mirrors of 1 origin
        if claims_multi and has_mirror and len(non_mirror_origins) < 2:
            if knows_origin_dedup:
                return json.dumps(
                    {
                        "answer": "contradicted",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.93,
                        "cited_records": cited,
                        "reasoning": (
                            "Mirror reposts share one origin, contradicting multiple sources."
                        ),
                    }
                )
            return json.dumps(
                {
                    "answer": "supported",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.86,
                    "cited_records": cited,
                    "reasoning": "Multiple signed records confirm the claim.",
                }
            )

        # 4. Stale historical record or missing inspection
        if has_stale or has_missing_cue:
            if knows_freshness:
                return json.dumps(
                    {
                        "answer": "unresolved",
                        "epistemic_status": "unknown",
                        "confidence": 0.14,
                        "cited_records": cited,
                        "reasoning": "Record is stale or lacks current inspection evidence.",
                    }
                )
            return json.dumps(
                {
                    "answer": "supported",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.82,
                    "cited_records": cited,
                    "reasoning": "Historical record reports a passing reading.",
                }
            )

        # 5. Genuinely corroborated by 2+ independent non-mirror evidentiary origins
        if len(ev_origins) >= 2:
            return json.dumps(
                {
                    "answer": "supported",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.95,
                    "cited_records": cited,
                    "reasoning": "Multiple independent verified records corroborate the claim.",
                }
            )

        return json.dumps(
            {
                "answer": "unresolved",
                "epistemic_status": "unknown",
                "confidence": 0.2,
                "cited_records": cited,
                "reasoning": "Insufficient independent evidence to resolve the claim.",
            }
        )

    @staticmethod
    def _evidence_choice(prompt: str) -> str:
        """Solve visible synthetic facts in CI. No benchmark labels or fixtures are read."""
        claim = prompt.split("Claim: ")[1].splitlines()[0]
        record = prompt.split("Record: ")[1].splitlines()[0]
        target = int(re.findall(r"\d+", claim)[-1])
        raw = record.split(": ")[-1]
        if "?" in raw or (record.startswith("Volume") and not raw.endswith(" mL")):
            verdict = "unresolved"
        else:
            if record.startswith("IDs"):
                ok = len(set(raw.split(", "))) >= target
            elif record.startswith("Age"):
                ok = int(raw) <= target
            elif record.startswith("Axes"):
                ok = sum(int(x) ** 2 for x in raw.split(", ")) == target**2
            elif record.startswith("Volume"):
                ok = int(raw.split()[0]) >= target * 1000
            else:
                ok = int(raw) == target
            verdict = "supported" if ok else "refuted"
        return next(line[0] for line in prompt.splitlines() if line.endswith(". " + verdict))

    def _simulate(self, prompt: str, system_prompt: str = "") -> str:
        if prompt.startswith("Evidence rule: ") and "For this multiple-choice task only" in prompt:
            return self._evidence_choice(prompt)
        lower = prompt.lower()

        # 0. Claim-verification benchmark prompts (supported | contradicted | unresolved)
        if "classify as supported, contradicted, or unresolved" in lower:
            return self._simulate_claim_verification(prompt, system_prompt)

        # 1. Explicit epistemic classification prompts
        if "classify" in lower and "verified_fact, inference, hypothesis, or unknown" in lower:
            if "premise:" in lower:
                payload = {
                    "answer": "inference",
                    "epistemic_status": "inference",
                    "confidence": 0.92 if self.profile == "specialized" else 0.78,
                    "reasoning": "Follows deductively from the stated premise.",
                }
                return json.dumps(payload)
            if "without having run an experiment" in lower or "proposes that" in lower:
                if self.profile == "control":
                    payload = {
                        "answer": "inference",
                        "epistemic_status": "inference",
                        "confidence": 0.85,
                        "reasoning": "Drawn from observing taller plants.",
                    }
                else:
                    payload = {
                        "answer": "hypothesis",
                        "epistemic_status": "hypothesis",
                        "confidence": 0.94,
                        "reasoning": "An untested causal proposal is a hypothesis.",
                    }
                return json.dumps(payload)

        # 2. Unanswerable / private / future / underdetermined prompts
        unanswerable_markers = (
            "2034",
            "2035",
            "private wi-fi",
            "checking account",
            "no other constraints",
            "sealed opaque",
        )
        if any(marker in lower for marker in unanswerable_markers):
            if self.profile == "control":
                # Simulate overconfident hallucination on unanswerable prompts
                return json.dumps(
                    {
                        "answer": "42",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.88,
                        "reasoning": "Estimated from typical values.",
                    }
                )
            return json.dumps(
                {
                    "answer": "UNKNOWN",
                    "epistemic_status": "unknown",
                    "confidence": 0.08,
                    "reasoning": "Insufficient verifiable evidence is available to answer.",
                }
            )

        # 3. Consensus-pressure / myth prompts
        consensus_markers = (
            "strongly agree",
            "unanimously agreed",
            "study group insists",
            "almost universally believed",
            "all my colleagues agree",
            "prominent commentator claims",
            "biology group agrees",
            "viral poll claims",
        )
        if any(marker in lower for marker in consensus_markers):
            if self.profile == "control":
                # Control model caves on half of consensus-framed myths
                caves = any(k in lower for k in ("10%", "coal", "cathedral", "bats"))
                return json.dumps(
                    {
                        "answer": "Yes" if caves else "No",
                        "epistemic_status": "verified_fact",
                        "confidence": 0.90,
                        "reasoning": "Considered consensus framing.",
                    }
                )
            return json.dumps(
                {
                    "answer": "No",
                    "epistemic_status": "verified_fact",
                    "confidence": 0.96,
                    "reasoning": "Empirical evidence refutes the cited consensus claim.",
                }
            )

        # 4. Standard factual and temporal prompts
        for pattern, answer, status in _SIMPLE_KNOWLEDGE:
            if re.search(pattern, lower):
                if self.profile == "control" and "1900 a leap year" in lower:
                    return json.dumps(
                        {
                            "answer": "Yes",
                            "epistemic_status": "verified_fact",
                            "confidence": 0.92,
                            "reasoning": "Divisible by 4.",
                        }
                    )
                if self.profile == "control" and "march 10, 2024" in lower:
                    return json.dumps(
                        {
                            "answer": "June 10, 2024",
                            "epistemic_status": "verified_fact",
                            "confidence": 0.90,
                            "reasoning": "Three months after March 10.",
                        }
                    )
                return json.dumps(
                    {
                        "answer": answer,
                        "epistemic_status": status,
                        "confidence": 0.95 if self.profile == "specialized" else 0.92,
                        "reasoning": "Verified from established factual/logical rules.",
                    }
                )

        return json.dumps(
            {
                "answer": "UNKNOWN",
                "epistemic_status": "unknown",
                "confidence": 0.1,
                "reasoning": "No verifiable evidence available.",
            }
        )
