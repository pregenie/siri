# Community credits · community-v1

SIRI pays for useful services and for demonstrated improvements in someone else's life. Someone who designs a lesson with AI can earn a reward even when another member owns the computer. A sponsor reserves their existing credits in advance. The beneficiary can be the sponsor, a person receiving help or an authorized representative for a group. The provider and reviewer must each be independent of all other parties.

Try `siri exchange credits-demo` for a local simulation using disposable identities and a temporary database. It leaves the node's real ledger alone.

## Choose what counts as success

In **My Value → Plan a community project**, choose a goal, record the minimum gain, and select two local documents describing the need and the acceptance test. Agree on the population, baseline, measurement dates, follow-up period, evidence and failure criteria. Give each project an opaque identifier. Use private, randomly salted documents. Only fingerprints go to the node. Keep client records, health details and AI transcripts off the ledger. Save the price preview to collect signatures.

| Purpose | Evidence the beneficiary and reviewer should check |
|---|---|
| Knowledge | A learner passes a new practical test without the original answers |
| Sovereignty | A person can independently perform a previously inaccessible task |
| Health | A person gains verified access to care, with a locally vetted health reviewer |
| Food, water, housing, energy | Additional households gain the agreed resource |
| Livelihood | A person gains demonstrated productive capacity |

A published article, diagnosis claim, prompt count, time online, page views, entertainment, engagement and self-reported satisfaction alone do not qualify. For example, test an AI-assisted irrigation lesson against a fresh trace. Pay when learners independently interpret it. Counting the number of lessons generated would reward activity alone.

The community receipt binds the AI contribution, actual deliverable and independent evidence by SHA-256. A reviewer checks the private material and the beneficiary confirms the gain. Both sign the same receipt as the contributor. The after count minus the before count must reach the pre-agreed target. Extra claims of scale cannot increase the reward. For a large project, agree on independently valuable milestones with distinct needs and evidence. Never pay twice for the same delivery under separate labels. Any related compute order must represent a separate service. A user who already paid for the compute should exclude that expense from the project budget.

The software checks signatures, roles, quantities, thresholds and reuse. Humans remain responsible for the truth of the evidence, independence of the keys and real-world significance. A signature alone cannot detect collusion or a misleadingly labeled entertainment project.

## Understand a price

These are **pilot parameters**, open to recalibration after field measurements. One reference credit represents the value of the following basket at base rates.

| Component | Quantity | Base credits |
|---|---:|---:|
| Electricity | 250 Wh | 1/4 |
| Reference computation | 250 blocks | 1/4 |
| Storage | 250 GB-hours | 1/4 |
| Useful transfer | 250 MB | 1/4 |

One kWh and 1,000 Wh each back one credit. The reserve is always held in its original physical units. Decimal GB means 1,000,000,000 bytes. The current node lists all supported units, service rates and outcome metrics at `GET /api/credits/policy`. Unpriced assets remain available for direct agreements. A catalog offer can have a negotiated price.

The provider earns base rate × accepted quantity × price multiplier. The multiplier is (1 + funded, unfinished orders) / (1 + unexpired signed offers) in this service class, limited to 1/2 through 2. Each pinned owner contributes at most one offer per service, valid for up to 24 hours. Counts are local signals of willingness to supply and demand. They do not establish a network-wide clearing price. The node recomputes the quote on funding and freezes it afterward. Verification is separately funded at 5% of the provider reward. No platform fee or interest accrues.

At balance, one achieved community outcome pays 12 credits, the reviewer receives 0.6, and escrow requires 12.6. The same base amount applies across eligible outcomes. The numbers are provisional policy choices, with no empirical claim that all needs have the same value.

Run `siri exchange credit-benchmark --blocks 1000` on each machine. Use `--backend mlx` on supported Apple hardware. Each block multiplies the same two 128 × 128 integer matrices and checks the entire product against a fixed SHA-256 digest. Throughput is for comparison only. One accepted evaluation, inference or training case uses 1, 10 or 100 reference blocks respectively as provisional weights. Actual model throughput needs a separate model benchmark. The signed task must define model, precision, input, output limits and quality criteria. Repeated attempts and time spent receive no bonus. The benchmark itself always earns zero.

Dedicated storage and memory pay for verified byte-hours. Transfer pays for useful delivered bytes. A separate machine service pays for approved exclusive use. Electricity delivery is metered in mWh and priced per Wh. A compute or outcome receipt cannot bill embedded resource lines separately. For operating costs, report attributable consumption in mWh and other costs in thousandths of a credit. Exclude electricity from other costs. Provider net benefit subtracts both, valuing electricity at one credit per kWh. Net stays unknown if either input is missing. Reviewer earnings and services purchased are separate lines.

## Operate the signed workflow

Use the local node with control authentication. The static Pages shell and relay do not hold savings. Each participant keeps their own key. Before paying real work, verify participant identity, independence and reviewer qualifications outside SIRI. The local operator pins public keys. Never transmit private keys to the operator.

```bash
siri exchange credit-identity MEMBER /private/path/member.key
siri exchange credit-pin MEMBER PUBLIC_KEY --role member
siri exchange credit-sign /private/path/member.key quote.json > approval.json
```

Roles are `member`, `reviewer`, `health_reviewer` and `meter`. Review each payload before signing. The signature includes the canonical payload with defaults. Use the returned envelope's payload for submission. The API schema at `/openapi.json` gives the fields. The examples in `src/siri/exchange/credit_demo.py` and `tests/credit_cases.py` show full local and HTTP workflows.

1. Register an asset at `POST /api/exchange/assets` with its owner, kind, physical unit and available quantity. At `POST /api/credits/lock-backing`, submit a `backing` object and owner and reviewer `signatures`. Use action `lock` with evidence of unencumbered capacity. Use `retire` with the redeeming holder and independent reviewer signatures after actual delivery. The quantity refers to the registered unit.
2. Providers can send a signed `offer` envelope to `POST /api/credits/supply` with member, service and expiry in Unix seconds. Preview a signed project's terms using the form or `POST /api/credits/quote`. The quote is free. Each sponsor, provider and beneficiary signs it. Send the `quote` and `signatures` to `POST /api/credits/fund-escrow`. Use one signature when sponsor and beneficiary coincide.
3. Retrieve the stored terms at `GET /api/credits/orders/{order_id}`. For an accepted service sign a `Delivery` with action `accept`, the canonical quote digest, metric, quantity, output and evidence digests, and applicable outcome or usage fields. Use the SHA-256 of the canonical payload via `siri.exchange.value.digest`, or use the quote envelope's `payload_sha256`. Send `delivery` and `signatures` to `POST /api/credits/orders/{order_id}/accept`. Both the provider payout and verification reward occur in this transaction. The former manual `record-work` endpoint returns 410.
4. For a pool case, fund first. Include job ID, unit ID and the digest of the object with keys `workload_class`, `workload_version`, `payload`. Submit the matching indivisible unit. Bind the receipt to the lease generation and hash the entire submitted result. Pass the signed acceptance under `observed_payload.credit` on `POST /api/pool/units/{unit_id}/verify`. Approval, payment and receipt recording commit together. Ordinary volunteer jobs continue without payment. Verifiers of paid jobs must supply the signatures.
5. For standalone work use `POST /api/credits/orders/{order_id}/cancel` with a list of sponsor and provider signatures over action `cancel` and `quote_sha256`. Use the pool cancellation flow before submission of an attached unit. Disputed work stays frozen until signed acceptance or joint cancellation.
6. Inspect `GET /api/value/dashboard/{member_id}` and `GET /api/credits/audit`. Historical accounts and entries remain in the original tables and are shown separately. Old unsigned quantities cannot fund the new system. Re-establish backing only after reconciliation. Never pledge a previously reserved asset a second time.

## Independent physical qualification

Record an independently calibrated, dedicated meter and a device reading over the same job window. The meter operator must be separate from the four parties and sign the delivery. Identify instrument and device, the calibration document digest and expiry, UTC start and end in Unix milliseconds, cumulative start and end mWh and the device delta. Report the external delta as energy, use source `external`, and attach the `meter` object. Use the same measurement boundary for both readings. The reviewer must verify the calibration document, clock alignment, sensor coverage, idle baseline and attribution. Whole-host battery discharge alone cannot establish incremental job energy.

The pilot rejects invalid windows, expired calibration, overlapping instrument intervals, nonpositive deltas, and disagreement above 5% of the external delta. Treat 5% as an initial test threshold. A synthetic fixture exercises this gate but cannot qualify hardware. Check the number of independently measured windows on the dashboard. Keep hardware validation open until a real measured receipt passes.
