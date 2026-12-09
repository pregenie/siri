# How SIRI Works in Everyday Life — Equitable Town Economy Field Guide

**Guide 01 · Five neighbors, zero banks, zero blockchain, zero usury**

This guide shows how ordinary people earn and save **SIRI Credits** automatically from idle computers and storage, trade real goods and equipment at 0% interest, settle shortfalls without courts, and benefit from proof-gated self-evolving open AI.

## The Five Neighbors

- **ASSET-LIGHT EARNER · Devon** — Owns only a retired laptop with spare CPU and 40 GB of free storage. Opts in once (only when idle, plugged in, and on Wi-Fi) to earn **SIRI Credits** automatically from verified **Work Units**.
- **GROWER · Elena** — Holds `500 kg` of Grade-A wheat (`grain-lot-1`), owns a pledged grain sorter (`200 kg/hr` normal; `160 kg/hr` conservative rate), and needs tractor repair and a harvest dryer attachment.
- **MACHINIST · Marcus** — Runs a local machine shop, owns a portable grain-dryer attachment, and needs workshop electricity and local AI design evaluations.
- **ENERGY & MILL · Priya** — Operates a community solar array and local mill facility authorized to run pledged sorting equipment.
- **INDEPENDENT VERIFIERS · Sam & Rosa** — Two independently controlled neighbors who inspect high-exposure physical assets, work acceptance tests, and disputes when required (never forced as middlemen on small routine trades).

---

## Act 1 · Earning & Saving SIRI Credits Automatically From Your Computer

Devon has no farmland, no machine shop, and no cash to spare — only an old laptop.

1. **Zero-setup opt-in:** Devon opens SIRI, sets a hard cap (`4 GB RAM`, `10 GB storage`, only when plugged in & idle), passes conclusive local verification, and pairs a phone via QR code.
2. **Pre-funded cooperative work (zero inflation):** Marcus locks `100` units of real shop capacity (`Production Credits`) into `100 SIRI Credits` and places `40 SIRI Credits` into a cooperative evaluation & storage escrow (`escrow:job-dryer-opt`).
3. **Automatic savings from verified Work Units:** Overnight, Devon’s laptop completes independently verified CPU evaluation units and verified local storage hosting (`12 CPU Work Units` + `6 Storage Work Units`). The state machine confirms independent verification (`verifier != worker`) and automatically moves **`18 SIRI Credits`** from job escrow into Devon’s non-custodial **Savings Account** (`0%` interest, `0` holding fees, `100%` conserved).
4. **Spend savings for real-world needs:** Two weeks later, Devon spends `15 SIRI Credits` directly from savings to pay Marcus for welding a broken bicycle frame — keeping `3 SIRI Credits` saved for next time.

---

## Act 2 · Direct Signed Commitments & 3-Way Multilateral Offsets (Tiers 1–2)

- **Tier 1 (Small local neighbor trade):** Elena commits `200 kg` of Grade-A wheat (`grain-lot-1`, locked 1:1) to Marcus for tractor repair. Both sign the `DirectCommitment` with Ed25519 keys — works offline with zero middlemen.
- **Tier 2 (Multilateral offset):** After Elena delivers `100 kg` (`DeliveryReceipt`), Marcus redirects the remaining `100 kg` to Priya in exchange for workshop solar electricity (`MultilateralOffset`), gated by calibrated Truth + Trust (crediting honest disclosures and past remediations rather than demanding perfection).
- **Billions-scale throughput:** Frequent micro-usage (daily kWh or per-call inference) runs inside a 100%-backed **`BilateralClearingChannel`** collapsing hundreds of mutually signed updates into one net receipt, while cross-region settlements verify via ~1 KB **$O(\log N)$ SHA-256 Merkle proofs**.

---

## Act 3 · High-Exposure Equipment Advance, 3 Accounts & Exact Shapley (Tier 3)

For a large harvest advance of Marcus’s dryer attachment (Tier 3: **milestone-tranched**, **100% conservative fallback lock**, and independently verified by Sam & Rosa), SIRI tracks three separate accounts in exact `fractions.Fraction` arithmetic:

1. **Return of principal:** Return the attachment in verified condition (`0%` interest; time adds `0`).
2. **One-time verified contribution:** Marcus earns one pre-agreed shop maintenance visit for commissioning the dryer (fixed advance markups without verified work are mechanically blocked).
3. **Conditional production benefit (Shapley value):** On comparable trial lots (`40 kg` attachment alone, `20 kg` sorting process alone, `100 kg` combined), exact Shapley awards **`60 kg` to Marcus and `40 kg` to Elena**. If weather ruins the harvest (`0` surplus), output share is `0` — never borrower debt.

---

## Act 4 · Honest Shortfall, Exact Fallback & Zero Seizure

Elena owes `800 kg` of cleaned grain and pre-authorized **only** her grain sorter (`5` hours locked up front at `160 kg/hr`). After delivering `500 kg` (releasing `25/8` surplus hours back to Elena), she falls ill and discloses early:

- Silence alone (`unanswered_message`) never triggers fallback.
- For the remaining `300 kg`, SIRI books **`90` minutes** at `200 kg/hr` plus a **`22½`-minute (`45/2`) buffer** at `160 kg/hr`. Priya’s run clears `240 kg`, and the final `60 kg` clears from the buffer.
- At balance `0`, operator access is **automatically revoked**. If the sorter itself breaks, the balance stays frozen in `AwaitingReplacementCapacity` — SIRI never scans or seizes unpledged assets or invokes courts.

---

## Act 5 · Zero Institutional Exemptions & Proof-Gated AI Self-Evolution

- **Proven Exclusion Registry (`ProvenExclusionRegistry`):** Any actor — individual, corporation, bank, or government — independently proven (`>= 2` non-AI corroborating origins) to engage in fractional unbacked issuance, usury, coercion, or fabricated evidence is barred across all tiers (0–3).
- **Autonomous proof-gated self-evolution:** Once evolved open models, clearing rules, or Truth/Trust defense policies pass bounded formal checks, sealed hostile-AI + honest-human benchmarks, and exact independent double-check reproduction, SIRI self-evolves automatically under members’ standing policies with instant local rollback.
