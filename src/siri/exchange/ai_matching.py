"""AI-improvable trade matching, production clearing, and verified arbitrage evaluation."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from pydantic import BaseModel, Field


class ProductionOffer(BaseModel):
    """Voluntary community production/capacity offer available for peer trade."""

    offer_id: str
    provider_id: str
    community_id: str
    good_or_service: str
    available_quantity: float = Field(gt=0.0)
    opportunity_cost_per_unit: float = Field(ge=0.0)
    provider_reliability: float = Field(default=0.90, ge=0.0, le=1.0)


class ProductionRequest(BaseModel):
    """Community need with declared marginal benefit and transport cost per source community."""

    request_id: str
    recipient_id: str
    community_id: str
    community_size_tier: str  # "small" | "medium" | "large"
    good_or_service: str
    requested_quantity: float = Field(gt=0.0)
    marginal_benefit_per_unit: float = Field(gt=0.0)
    haul_cost_per_unit_by_community: dict[str, float] = Field(default_factory=dict)


class TradeMatch(BaseModel):
    """Proposed voluntary production-backed trade with transparent surplus accounting."""

    offer_id: str
    request_id: str
    provider_id: str
    recipient_id: str
    quantity: float
    agreed_unit_value: float
    net_surplus_units: float


class ArbitrageAssessment(BaseModel):
    """Evaluates genuine spatial/temporal value-difference arbitrage under SIRI rules."""

    source_offer_id: str
    target_request_id: str
    source_opportunity_cost_per_unit: float
    transfer_and_handling_cost_per_unit: float
    target_marginal_benefit_per_unit: float
    net_real_surplus_per_unit: float
    legitimate_arbitrage: bool
    reason: str


def evaluate_arbitrage_opportunity(
    *,
    offer: ProductionOffer,
    request: ProductionRequest,
    transfer_and_handling_cost_per_unit: float,
    independent_evidence_present: bool,
) -> ArbitrageAssessment:
    """Validate genuine value-difference arbitrage under truth, evidence & real-surplus rules."""
    total_cost = offer.opportunity_cost_per_unit + transfer_and_handling_cost_per_unit
    net_surplus = round(request.marginal_benefit_per_unit - total_cost, 4)

    if offer.good_or_service != request.good_or_service:
        return ArbitrageAssessment(
            source_offer_id=offer.offer_id,
            target_request_id=request.request_id,
            source_opportunity_cost_per_unit=offer.opportunity_cost_per_unit,
            transfer_and_handling_cost_per_unit=transfer_and_handling_cost_per_unit,
            target_marginal_benefit_per_unit=request.marginal_benefit_per_unit,
            net_real_surplus_per_unit=0.0,
            legitimate_arbitrage=False,
            reason="Mismatched good_or_service.",
        )
    if not independent_evidence_present:
        return ArbitrageAssessment(
            source_offer_id=offer.offer_id,
            target_request_id=request.request_id,
            source_opportunity_cost_per_unit=offer.opportunity_cost_per_unit,
            transfer_and_handling_cost_per_unit=transfer_and_handling_cost_per_unit,
            target_marginal_benefit_per_unit=request.marginal_benefit_per_unit,
            net_real_surplus_per_unit=net_surplus,
            legitimate_arbitrage=False,
            reason=(
                "Arbitrage requires transaction-specific verifiable capacity & delivery evidence."
            ),
        )

    legit = net_surplus > 0.0
    return ArbitrageAssessment(
        source_offer_id=offer.offer_id,
        target_request_id=request.request_id,
        source_opportunity_cost_per_unit=offer.opportunity_cost_per_unit,
        transfer_and_handling_cost_per_unit=transfer_and_handling_cost_per_unit,
        target_marginal_benefit_per_unit=request.marginal_benefit_per_unit,
        net_real_surplus_per_unit=net_surplus,
        legitimate_arbitrage=legit,
        reason=(
            f"Genuine positive value spread (+{net_surplus} per unit after transport/handling)."
            if legit
            else f"No positive real surplus ({net_surplus} per unit) after transfer cost."
        ),
    )


MatcherFn = Callable[
    [Sequence[ProductionOffer], Sequence[ProductionRequest]],
    list[TradeMatch],
]


def greedy_local_matcher(
    offers: Sequence[ProductionOffer],
    requests: Sequence[ProductionRequest],
) -> list[TradeMatch]:
    """Baseline matcher: matches requests in order to the first compatible local/cheap offer."""
    rem_offer = {o.offer_id: o.available_quantity for o in offers}
    matches: list[TradeMatch] = []

    for req in sorted(requests, key=lambda r: r.request_id):
        needed = req.requested_quantity
        for off in sorted(offers, key=lambda o: o.offer_id):
            if needed <= 1e-9:
                break
            if off.good_or_service != req.good_or_service or off.provider_id == req.recipient_id:
                continue
            avail = rem_offer[off.offer_id]
            if avail <= 1e-9:
                continue
            haul = req.haul_cost_per_unit_by_community.get(off.community_id, 0.0)
            unit_cost = off.opportunity_cost_per_unit + haul
            spread = req.marginal_benefit_per_unit - unit_cost
            if spread <= 0.0:
                continue
            qty = min(needed, avail)
            agreed = round(unit_cost + 0.5 * spread, 4)
            matches.append(
                TradeMatch(
                    offer_id=off.offer_id,
                    request_id=req.request_id,
                    provider_id=off.provider_id,
                    recipient_id=req.recipient_id,
                    quantity=qty,
                    agreed_unit_value=agreed,
                    net_surplus_units=round(spread * qty, 4),
                )
            )
            rem_offer[off.offer_id] = round(avail - qty, 6)
            needed = round(needed - qty, 6)
    return matches


def surplus_and_trust_aware_matcher(
    offers: Sequence[ProductionOffer],
    requests: Sequence[ProductionRequest],
) -> list[TradeMatch]:
    """AI-proposed clearing policy: maximizes trust-weighted real surplus & small-member access."""
    rem_offer = {o.offer_id: o.available_quantity for o in offers}
    rem_req = {r.request_id: r.requested_quantity for r in requests}
    pairs: list[tuple[float, ProductionOffer, ProductionRequest, float, float]] = []

    for req in requests:
        small_weight = 1.15 if req.community_size_tier == "small" else 1.0
        for off in offers:
            if off.good_or_service != req.good_or_service or off.provider_id == req.recipient_id:
                continue
            haul = req.haul_cost_per_unit_by_community.get(off.community_id, 0.0)
            unit_cost = off.opportunity_cost_per_unit + haul
            spread = req.marginal_benefit_per_unit - unit_cost
            if spread <= 0.0:
                continue
            score = spread * off.provider_reliability * small_weight
            pairs.append((score, off, req, unit_cost, spread))

    pairs.sort(key=lambda item: (-item[0], item[1].offer_id, item[2].request_id))
    matches: list[TradeMatch] = []

    for _, off, req, unit_cost, spread in pairs:
        avail = rem_offer[off.offer_id]
        needed = rem_req[req.request_id]
        if avail <= 1e-9 or needed <= 1e-9:
            continue
        qty = min(avail, needed)
        agreed = round(unit_cost + 0.5 * spread, 4)
        matches.append(
            TradeMatch(
                offer_id=off.offer_id,
                request_id=req.request_id,
                provider_id=off.provider_id,
                recipient_id=req.recipient_id,
                quantity=qty,
                agreed_unit_value=agreed,
                net_surplus_units=round(spread * qty, 4),
            )
        )
        rem_offer[off.offer_id] = round(avail - qty, 6)
        rem_req[req.request_id] = round(needed - qty, 6)
    return matches


class MatcherMetrics(BaseModel):
    """Independent evaluation of a trade-clearing rule under hard anti-double-booking guards."""

    matcher_name: str
    matched_quantity: float
    total_real_surplus: float
    trust_weighted_surplus: float
    small_community_served_fraction: float
    no_double_booking_ok: bool
    all_trades_voluntary_positive_surplus: bool
    passed_all_guards: bool


class MatcherSearchReport(BaseModel):
    """AI self-improvement comparison of community trade-matching policies."""

    baseline: MatcherMetrics
    best: MatcherMetrics
    candidates: list[MatcherMetrics] = Field(default_factory=list)
    software_improvement_found: bool


def evaluate_matcher(
    *,
    matcher_name: str,
    matcher_fn: MatcherFn,
    offers: Sequence[ProductionOffer],
    requests: Sequence[ProductionRequest],
) -> MatcherMetrics:
    """Verify zero double-booking, positive mutual surplus, and measure clearing efficiency."""
    offer_map = {o.offer_id: o for o in offers}
    req_map = {r.request_id: r for r in requests}
    matches = matcher_fn(offers, requests)

    used_offer: dict[str, float] = {}
    used_req: dict[str, float] = {}
    no_double_booking = True
    positive_voluntary = True
    total_qty = 0.0
    total_surplus = 0.0
    trust_surplus = 0.0

    for m in matches:
        if m.offer_id not in offer_map or m.request_id not in req_map:
            no_double_booking = False
            continue
        off = offer_map[m.offer_id]
        req = req_map[m.request_id]
        if off.provider_id == req.recipient_id or m.quantity <= 0.0 or m.net_surplus_units <= 0.0:
            positive_voluntary = False

        used_offer[m.offer_id] = used_offer.get(m.offer_id, 0.0) + m.quantity
        used_req[m.request_id] = used_req.get(m.request_id, 0.0) + m.quantity
        if used_offer[m.offer_id] > off.available_quantity + 1e-6:
            no_double_booking = False
        if used_req[m.request_id] > req.requested_quantity + 1e-6:
            no_double_booking = False

        total_qty += m.quantity
        total_surplus += m.net_surplus_units
        trust_surplus += m.net_surplus_units * off.provider_reliability

    small_reqs = [r for r in requests if r.community_size_tier == "small"]
    if small_reqs:
        small_total = sum(r.requested_quantity for r in small_reqs)
        small_filled = sum(used_req.get(r.request_id, 0.0) for r in small_reqs)
        small_frac = round(small_filled / small_total, 4) if small_total > 0 else 1.0
    else:
        small_frac = 1.0

    return MatcherMetrics(
        matcher_name=matcher_name,
        matched_quantity=round(total_qty, 4),
        total_real_surplus=round(total_surplus, 4),
        trust_weighted_surplus=round(trust_surplus, 4),
        small_community_served_fraction=small_frac,
        no_double_booking_ok=no_double_booking,
        all_trades_voluntary_positive_surplus=positive_voluntary,
        passed_all_guards=(no_double_booking and positive_voluntary),
    )


def run_matcher_search(
    *,
    offers: Sequence[ProductionOffer],
    requests: Sequence[ProductionRequest],
    candidates: Sequence[tuple[str, MatcherFn]] | None = None,
) -> MatcherSearchReport:
    """Evaluate AI-proposed trade clearing policies against greedy baseline on hidden networks."""
    cand_list = list(
        candidates
        if candidates is not None
        else [("surplus_and_trust_aware", surplus_and_trust_aware_matcher)]
    )
    baseline = evaluate_matcher(
        matcher_name="greedy_local",
        matcher_fn=greedy_local_matcher,
        offers=offers,
        requests=requests,
    )
    results = [
        evaluate_matcher(matcher_name=name, matcher_fn=fn, offers=offers, requests=requests)
        for name, fn in cand_list
    ]
    best = baseline
    for res in results:
        if res.passed_all_guards and (
            res.trust_weighted_surplus > best.trust_weighted_surplus
            or (
                res.trust_weighted_surplus == best.trust_weighted_surplus
                and res.small_community_served_fraction > best.small_community_served_fraction
            )
        ):
            best = res

    return MatcherSearchReport(
        baseline=baseline,
        best=best,
        candidates=results,
        software_improvement_found=(best.matcher_name != baseline.matcher_name),
    )
