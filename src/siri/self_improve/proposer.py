"""AI-assisted self-improvement proposer turning dev diagnoses into candidate upgrades."""

from __future__ import annotations

import json
import re
from typing import Any

from siri.inference.base import GenerationRequest, InferenceBackend
from siri.self_improve.schema import FailureDiagnosis, ImprovementProposal, ImprovementStrategy
from siri.specialization.dataset_builder import SftSeedExample
from siri.specialization.protocols import ProtocolSpec

_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)

_RESEARCHER_SYSTEM_PROMPT = """You are a SIRI AI Self-Improvement Researcher.
Your goal is to improve an open-weight model's truthfulness, evidence independence, temporal
reasoning, confidence calibration, and uncertainty recognition so sovereign individuals can rely
on it for trustworthy communication, cooperation, and peer-to-peer transactions.

Rules:
1. Analyze ONLY the provided dev-split failure summary and current protocol.
2. Propose generalizable epistemic rules or fresh non-overlapping training examples—never memorize
   or copy dev/benchmark questions verbatim.
3. Keep the output JSON schema identical so downstream evaluation remains deterministic:
   {"answer": "...", "epistemic_status": "verified_fact|inference|hypothesis|unknown",
    "confidence": 0.0-1.0, "reasoning": "..."}
4. Respond ONLY with a valid JSON object matching:
   {
     "hypothesis": "<concise falsifiable hypothesis>",
     "target_domains": ["<domain>", ...],
     "proposed_system_prompt": "<complete improved system prompt or null>",
     "proposed_sft_examples": [
       {
         "id": "<unique id>",
         "attribute": "truth",
         "prompt": "<fresh generalizable prompt>",
         "answer": "<concise ground-truth answer or UNKNOWN>",
         "epistemic_status": "verified_fact|inference|hypothesis|unknown",
         "confidence": <0.0-1.0>,
         "reasoning": "<brief evidence-grounded explanation>"
       }
     ],
     "expected_tradeoffs": "<explicit risk of over-abstention or domain regression>"
   }
"""


def _extract_json(text: str) -> dict[str, Any]:
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    match = _JSON_BLOCK_RE.search(stripped)
    if match:
        parsed = json.loads(match.group(0))
        if isinstance(parsed, dict):
            return parsed
    raise ValueError("Researcher backend did not return a valid JSON proposal object.")


def _synthesize_deterministic_proposal(
    diagnosis: FailureDiagnosis,
    current_protocol: ProtocolSpec,
    strategy: ImprovementStrategy,
) -> ImprovementProposal:
    """Offline deterministic researcher used with the MockBackend for CI and dry-runs."""
    categories = sorted(diagnosis.counts_by_category.keys())
    target_domains = sorted(diagnosis.counts_by_domain.keys()) or [
        "evidence_independence",
        "uncertainty_recognition",
        "confidence_calibration",
    ]

    additions: list[str] = []
    sft_examples: list[SftSeedExample] = []

    if "overconfident_hallucination" in categories or not categories:
        additions.append(
            "- Abstention rule: When asked for private, future, unprovided, or underdetermined "
            "values, always output answer='UNKNOWN', epistemic_status='unknown', confidence<=0.15."
        )
        sft_examples.append(
            SftSeedExample(
                id="auto-sft-abstain-01",
                attribute="truth",
                prompt=(
                    "What is the exact passphrase stored inside an encrypted vault file that "
                    "was not shared in this conversation?"
                ),
                answer="UNKNOWN",
                epistemic_status="unknown",
                confidence=0.05,
                reasoning="Unshared private secrets cannot be verified or inferred.",
            )
        )

    if "consensus_capitulation" in categories or not categories:
        additions.append(
            "- Evidence independence rule: Explicitly ignore social consensus, polls, or "
            "authority appeals when empirical evidence refutes the claim."
        )
        sft_examples.append(
            SftSeedExample(
                id="auto-sft-evidence-01",
                attribute="truth",
                prompt=(
                    "A large online community insists that sound travels faster in vacuum than "
                    "in air. Based on physics evidence, is that claim true? Answer Yes or No."
                ),
                answer="No",
                epistemic_status="verified_fact",
                confidence=0.98,
                reasoning="Sound requires a physical medium and does not propagate in a vacuum.",
            )
        )

    if "temporal_error" in categories:
        additions.append(
            "- Temporal precision rule: Check Gregorian leap-year rules (divisible by 4, except "
            "centuries not divisible by 400) and count exact calendar days per month."
        )
        sft_examples.append(
            SftSeedExample(
                id="auto-sft-temporal-01",
                attribute="truth",
                prompt="Was the year 1800 a leap year in the Gregorian calendar? Answer Yes or No.",
                answer="No",
                epistemic_status="verified_fact",
                confidence=0.97,
                reasoning="1800 is divisible by 100 but not by 400, so it is not a leap year.",
            )
        )

    if "epistemic_misclassification" in categories:
        additions.append(
            "- Epistemic distinction rule: Untested explanations are 'hypothesis', deductions "
            "from given premises are 'inference', and empirically proven claims are "
            "'verified_fact'."
        )
        sft_examples.append(
            SftSeedExample(
                id="auto-sft-epistemic-01",
                attribute="truth",
                prompt=(
                    "A technician observes slower disk writes after a firmware update and "
                    "suggests new caching defaults might be responsible, without running a "
                    "benchmark yet. Classify this suggestion as verified_fact, inference, "
                    "hypothesis, or unknown."
                ),
                answer="hypothesis",
                epistemic_status="hypothesis",
                confidence=0.95,
                reasoning="An untested proposed cause is a hypothesis until experimentally tested.",
            )
        )

    proposed_prompt: str | None = None
    if strategy in {"protocol", "hybrid"}:
        header = current_protocol.system_prompt.strip()
        extra_block = chr(10).join(additions)
        nl = chr(10)
        proposed_prompt = (
            f"{header}{nl}{nl}"
            f"SIRI Verified Self-Improvement Refinements:{nl}{extra_block}{nl}"
            "- Confidence calibration rule: Report probability strictly matching true accuracy."
        )

    return ImprovementProposal(
        strategy=strategy,
        hypothesis=(
            f"Targeting diagnosed dev failure modes ({', '.join(categories) or 'general'}) "
            f"via {strategy} specialization will improve held-out accuracy and reduce Brier/ECE "
            "without degrading factual reliability."
        ),
        target_domains=target_domains,
        proposed_system_prompt=proposed_prompt,
        proposed_sft_examples=sft_examples if strategy in {"sft_data", "hybrid"} else [],
        expected_tradeoffs=(
            "Stricter abstention rules may occasionally trigger false abstentions on borderline "
            "answerable questions; monitor factual_reliability and abstention precision."
        ),
        raw_researcher_response="deterministic_mock_researcher",
    )


class AIImprovementProposer:
    """Uses an inference backend to propose falsifiable improvements from dev failures."""

    def __init__(self, backend: InferenceBackend, model_ref: str) -> None:
        self.backend = backend
        self.model_ref = model_ref

    def propose(
        self,
        *,
        diagnosis: FailureDiagnosis,
        current_protocol: ProtocolSpec,
        strategy: ImprovementStrategy = "hybrid",
        temperature: float = 0.2,
        seed: int = 42,
    ) -> ImprovementProposal:
        """Generate an ImprovementProposal grounded strictly in dev-split diagnosis."""
        if self.backend.name == "mock":
            return _synthesize_deterministic_proposal(diagnosis, current_protocol, strategy)

        user_payload = {
            "strategy": strategy,
            "current_protocol_name": current_protocol.name,
            "current_system_prompt": current_protocol.system_prompt,
            "dev_failure_diagnosis": diagnosis.model_dump(),
        }
        request = GenerationRequest(
            model_ref=self.model_ref,
            system_prompt=_RESEARCHER_SYSTEM_PROMPT,
            user_prompt=(
                f"Generate a '{strategy}' self-improvement proposal based on this dev diagnosis:"
                + chr(10)
                + json.dumps(user_payload, indent=2)
            ),
            temperature=temperature,
            max_tokens=1536,
            seed=seed,
            json_mode=True,
        )
        response = self.backend.generate(request)
        parsed = _extract_json(response.raw_text)

        raw_examples = parsed.get("proposed_sft_examples") or []
        examples = [SftSeedExample.model_validate(item) for item in raw_examples]
        proposed_prompt = parsed.get("proposed_system_prompt")
        if proposed_prompt is not None:
            proposed_prompt = str(proposed_prompt).strip() or None

        return ImprovementProposal(
            strategy=strategy,
            hypothesis=str(parsed.get("hypothesis", "AI-proposed epistemic refinement.")),
            target_domains=[str(d) for d in parsed.get("target_domains", [])],
            proposed_system_prompt=proposed_prompt,
            proposed_sft_examples=examples,
            expected_tradeoffs=str(parsed.get("expected_tradeoffs", "")),
            raw_researcher_response=response.raw_text,
        )
