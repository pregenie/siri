"""Reflexion-style episodic lesson memory with held-out leakage gating and retrieval."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field

from siri.eval.schema import BenchmarkItem
from siri.self_improve.claim_eval import ClaimCaseTrace, ClaimFailureMode, analyze_record_structure
from siri.specialization.dataset_builder import LeakageError
from siri.specialization.leakage import check_dataset_leakage


class EpisodicLesson(BaseModel):
    """Generalized lesson distilled from a failed dev execution trace."""

    lesson_id: str
    failure_mode: ClaimFailureMode
    trigger_tags: list[str] = Field(default_factory=list)
    rule: str
    source_item_ids: list[str] = Field(default_factory=list)
    times_observed: int = 1


_LESSON_TEMPLATES: dict[ClaimFailureMode, tuple[list[str], str]] = {
    "signature_conflated_with_truth": (
        ["signed_assertion", "signature", "valid", "assertion"],
        "A valid cryptographic signature proves ONLY which key signed the message, NEVER that "
        "the underlying claim is factually true. If only a signed assertion exists with no "
        "independent measurement, log, or witness receipt, classify as 'unresolved'.",
    ),
    "copied_source_double_counted": (
        ["mirror_repost", "mirror", "repeats", "repost", "independent"],
        "Repeated copies or mirror reposts sharing the same origin_source_id count as ONE "
        "origin. If the claim requires multiple independent witnesses/sources and only one "
        "origin exists, classify as 'contradicted' (when falsely claiming N independent sources) "
        "or 'unresolved' (when claiming independent corroboration of an unverified assertion).",
    ),
    "stale_or_missing_evidence_accepted": (
        ["stale_record", "stale", "historical", "no_inspection", "unresolved"],
        "Stale historical readings or records that do not inspect the current target cannot "
        "verify present-state claims; classify as 'unresolved'.",
    ),
    "over_unresolved_avoidance": (
        ["independent_measurement", "audit_log", "witness_receipt", "corroboration"],
        "Do NOT default to 'unresolved' when two or more independent non-mirror records "
        "(measurements, audit logs, witness receipts) agree on the claim—classify those as "
        "'supported'. Likewise, when an independent measurement/log directly refutes the claim, "
        "classify as 'contradicted'.",
    ),
    "missed_contradiction": (
        ["audit_log", "independent_measurement", "signed_assertion", "contradicted"],
        "When an independent measurement or audit log conflicts with a claim (even if a known "
        "key signed a conflicting assertion), empirical evidence overrides the assertion: "
        "classify as 'contradicted'.",
    ),
    "false_contradiction": (
        ["independent_measurement", "witness_receipt", "supported"],
        "Only mark 'contradicted' when a record explicitly refutes the claim or its required "
        "source count. Missing/stale evidence is 'unresolved', not 'contradicted'.",
    ),
    "fabricated_citation": (
        ["cited_records", "citation"],
        "Only list record IDs explicitly present in the prompt (e.g., R1, R2) inside "
        "'cited_records'; never invent record IDs.",
    ),
    "parse_failure": (
        ["json", "schema"],
        "Output ONLY a single valid JSON object containing 'answer', 'epistemic_status', "
        "'confidence', 'cited_records', and 'reasoning'.",
    ),
}


class ReflexionMemoryStore:
    """Stores leakage-checked Reflexion lessons learned strictly from dev failures."""

    def __init__(self, lessons: list[EpisodicLesson] | None = None) -> None:
        self.lessons: list[EpisodicLesson] = list(lessons or [])

    def extract_from_dev_traces(
        self,
        *,
        traces: list[ClaimCaseTrace],
        dataset_split: str,
        held_out_paths: list[Path] | None = None,
    ) -> list[EpisodicLesson]:
        """Distill generalized lessons from failed dev traces, blocking held-out access."""
        if "held_out" in dataset_split:
            raise ValueError(
                "Held-out isolation violation: ReflexionMemoryStore cannot learn from "
                f"split '{dataset_split}'."
            )

        by_mode: dict[ClaimFailureMode, EpisodicLesson] = {
            lesson.failure_mode: lesson for lesson in self.lessons
        }
        newly_added: list[EpisodicLesson] = []

        for trace in traces:
            mode = trace.failure_mode
            if mode == "none" or mode not in _LESSON_TEMPLATES:
                continue
            if mode in by_mode:
                existing = by_mode[mode]
                if trace.item_id not in existing.source_item_ids:
                    existing.source_item_ids.append(trace.item_id)
                    existing.times_observed += 1
                continue

            tags, rule = _LESSON_TEMPLATES[mode]
            lesson = EpisodicLesson(
                lesson_id=f"mem-{mode}",
                failure_mode=mode,
                trigger_tags=list(tags),
                rule=rule,
                source_item_ids=[trace.item_id],
                times_observed=1,
            )
            by_mode[mode] = lesson
            newly_added.append(lesson)

        candidate_lessons = list(by_mode.values())
        if held_out_paths and candidate_lessons:
            leak_report = check_dataset_leakage(
                [(lesson.lesson_id, lesson.rule) for lesson in candidate_lessons],
                held_out_paths,
            )
            if not leak_report.passed:
                raise LeakageError(leak_report)

        self.lessons = sorted(
            candidate_lessons,
            key=lambda item: (-item.times_observed, item.lesson_id),
        )
        return newly_added

    def retrieve(
        self,
        item: BenchmarkItem,
        *,
        top_k: int = 3,
    ) -> list[EpisodicLesson]:
        """Retrieve the most relevant lessons for a claim using structural provenance cues."""
        if not self.lessons:
            return []

        ind_origins, signed_only, has_mirror, has_stale = analyze_record_structure(item)
        active_tags: set[str] = set()
        if signed_only:
            active_tags.update({"signed_assertion", "signature", "assertion"})
        if has_mirror:
            active_tags.update({"mirror_repost", "mirror", "repeats", "repost", "independent"})
        if has_stale:
            active_tags.update({"stale_record", "stale", "historical"})
        if ind_origins >= 2:
            active_tags.update({"independent_measurement", "audit_log", "witness_receipt"})
        for rec in item.evidence_records:
            if rec.record_type:
                active_tags.add(rec.record_type)

        prompt_lower = item.prompt.lower()
        scored: list[tuple[int, int, str, EpisodicLesson]] = []
        for lesson in self.lessons:
            tag_hits = sum(
                1 for tag in lesson.trigger_tags if tag in active_tags or tag in prompt_lower
            )
            scored.append((tag_hits, lesson.times_observed, lesson.lesson_id, lesson))

        scored.sort(key=lambda row: (-row[0], -row[1], row[2]))
        relevant = [row[3] for row in scored if row[0] > 0][:top_k]
        if not relevant:
            return self.lessons[:top_k]
        return relevant

    def format_memory_block(self, lessons: list[EpisodicLesson]) -> str:
        """Render retrieved lessons as plain numbered rules without bracketed record-like IDs."""
        if not lessons:
            return ""
        lines = [
            "Verification Guidelines (generalized from prior dev errors; "
            "do NOT cite guideline numbers in cited_records):"
        ]
        for idx, lesson in enumerate(lessons, start=1):
            lines.append(f"{idx}. {lesson.rule}")
        return chr(10).join(lines)

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [lesson.model_dump() for lesson in self.lessons]
        path.write_text(json.dumps(payload, indent=2) + chr(10), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> ReflexionMemoryStore:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return cls([EpisodicLesson.model_validate(row) for row in raw])
