"""Independent history and limits for one party and one activity."""

from math import sqrt
from statistics import median

from sqlalchemy.orm import Session

from siri.crypto_gate import constitution as law
from siri.crypto_gate.schema import TrustProfile


def opening(db: Session, actor: str, context: str) -> list[law.Prior]:
    batch = law.head(db, "history", law.digest({"actor": actor, "context": context}))
    if not batch:
        return []
    record = law.History.model_validate(batch.body)
    if record.subject != law.enrolled(db, actor).subject:
        raise law.Held("History subject changed")
    return record.records


def metrics(profile: TrustProfile, samples: list[tuple[int, str, float]]) -> None:
    # At most one success per independently controlled counterparty per UTC day.
    # Unpriced history and receipts older than two years never raise spending limits.
    today = law.now() // law.DAY
    points: dict[tuple[int, str], float] = {}
    for at, other, amount in samples:
        day = at // law.DAY
        if other and amount > 0 and 0 <= today - day <= 730:
            points[day, other] = max(amount, points.get((day, other), 0))
    if points:
        days = [d for d, _ in points]
        profile.counted_successes = len(points)
        profile.history_days = max(days) - min(days)
        profile.active_days = len(set(days))
        profile.counterparties = len({c for _, c in points})
        recent = [v for (d, _), v in points.items() if today - d <= 90]
        if len(recent) >= 3:
            profile.demonstrated_units = float(median(recent))


def ceiling(profile: TrustProfile) -> tuple[str, float]:
    """Conservative, activity-specific limits. No unlimited tier."""
    n = profile.counted_successes
    size = profile.demonstrated_units
    if (
        profile.is_newcomer
        or n < 10
        or n > profile.fulfilled_commitments
        or profile.unresolved_disputes
        or len(set(profile.independent_witness_origins)) < 2
    ):
        return "new", 10.0
    trials = n + max(0, profile.total_commitments - profile.fulfilled_commitments)
    rate = n / trials
    # One-sided Wilson lower bound, z = 1.645. Remedies count toward reliability
    # but cannot establish a larger credit limit like first-time successes.
    z = 1.645
    lower = (
        rate + z * z / (2 * trials) - z * sqrt((rate * (1 - rate) + z * z / (4 * trials)) / trials)
    ) / (1 + z * z / trials)
    for label, count, span, distinct, days, bound, cap in (
        ("mature", 200, 365, 15, 100, 0.90, 1_000_000),
        ("established", 200, 180, 10, 60, 0.85, 250),
        ("developing", 50, 90, 5, 20, 0.80, 100),
        ("provisional", 10, 30, 3, 5, 0.75, 25),
    ):
        if (
            n >= count
            and profile.history_days >= span
            and profile.counterparties >= distinct
            and profile.active_days >= days
            and lower >= bound
            and size > 0
        ):
            return label, max(10.0, min(cap, 2 * size))
    return "new", 10.0
