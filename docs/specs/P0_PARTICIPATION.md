# P0 — Truth and trustworthiness before participation

This is the first priority in the [charter](../../CHARTER.md) and [90-day objectives](SIRI_90_DAY_VIABILITY_AND_OBJECTIVES.md). The receiving node must be able to answer three questions before relying on a claim, granting authority or moving value.

1. **Who is accountable?** Match each party to its locally enrolled key and controller. Reject revoked or excluded identities and changes to the enrolled key. Check the signatures required by the action. Two keys controlled by one operator cannot fill two independent roles.
2. **What supports this specific action?** At least two vetted witnesses selected by the receiver must corroborate the same action on this node, with distinct controllers, origins and source digests. Neither may share a controller or origin with a party. A current signed contradiction holds the action. Digital observations expire after five minutes and inspections after one day. Future timestamps fail. An AI opinion or a claimed reputation supplies no independent proof.
3. **What has each party demonstrated in this activity?** Rebuild the history from independently witnessed, reference-bound outcomes. A new participant starts with a ten-unit exposure limit and still needs proof. The current policy requires an established participant to meet the fulfillment threshold of 85 percent after the applicable remedy and dispute rules. A failure or dispute can be corrected with another signed event. Reusing a source under a new reference cannot multiply successes in the same activity.

The decision binds the local ledger identifier, policy version, action, context, enrolled keys, exact terms digest and exposure. Changes require a fresh decision. Successful economic decisions, their signed observation references and resulting ledger changes share a transaction. The original accounting record survives a later revocation. Current permissions and histories are rechecked against active identities.

## Where the checks run

| Path | Enforcement |
| --- | --- |
| Network answers | Missing and unsupported status remains unknown. A verified fact requires the specific question, answer, citations, model and adapter to be corroborated on the answering node. A receiving peer treats a remote verified label as unknown. |
| Engagement and mesh | A signed request binds the action and limit. Caller profiles and origin lists confer no authority. Evaluating a request issues no reusable admission. Capabilities, network peer records and remote experiment checkpoints are checked on use. Local self records identify this node. |
| Direct commitments and replica imports | The same persistence check covers creation, delivery and offset. Outstanding commitments accumulate by obligor and unit. Claimed prepayment cannot reduce exposure. Large commitments require a signed milestone plan, identified asset, fallback terms and two inspections. The node checks its own available capacity where it holds the lot. |
| Credits, trade and reciprocal settlement | Backing, supply, funding, paid job submission, verification, payment, refund and negotiated settlement require action evidence. A signed transfer is checked against the sender's pinned key. Funded escrow operations carry zero additional unsecured exposure. Savings debits count the amount. Market refunds restore previously posted value. |
| Operators, devices and releases | Remote pool enrollment and workload reports require the owner or reporter signature and corroboration. Exclusion requires independent signed evidence. Cross-owner release import checks the bundle, signers and existing frozen stages against the receiving node's journal. |

See [the decision code](../../src/siri/crypto_gate/participation.py), [the journal](../../src/siri/storage/participation.py) and [the independent tests](../../tests/test_participation.py). Journal tables are additive. Existing identities and transactions are never automatically promoted into verified history.

## Local operator procedure

[Follow the protocol 2 operator guide](SOVEREIGNTY_V2.md) for signed policy activation, enrollment, device appraisal, review and recovery. A local pin is a preliminary identity check. The node requires a current credential and a verified device before it can issue a challenge. Use the actual selected panel in the challenge. A reproduction audit requires three reviewers.

## Verification and remaining acceptance

Run `python -m pytest tests/test_participation.py tests/test_sovereignty.py`, the full pytest suite, `python -m ruff check src tests` and `python -m mypy src/siri`. The participation tests use direct signatures with no automatic approvals. Legacy simulations opt into generated test observations. The temporary workspace Market tests also use signed synthetic deposits and inspectors. In a combined checkout with the workspace browser dependencies, run `python tests/check_participation_market.py` to exercise the disposable checkout and lost-response recovery. The browser test enables checkout only in its own test service.

Network-wide enforcement remains a deployment and field acceptance requirement. The following limits matter.

- A signature establishes who made a statement. Human or instrument verification of the real event, the integrity of the enrolled operator and discovery of hidden common ownership remain external dependencies.
- Local volunteer scheduling and internal research simulations can still run without network credentials. Drafts, discovery listings and raw sensor data are unverified inputs. The independent journal governs the covered consequential operations. It does not certify every local input or every older node.
- The SQL journal, file-backed peer caches and multi-stage release controller have separate persistence boundaries. Check active admissions at use. Test interrupted imports and cross-owner recovery on deployed nodes before relying on those paths.
- Run a field exercise with independently controlled devices and evidence, including a disputed delivery, revocation, restart and correction. Verify PostgreSQL contention and existing ledger reconciliation before live use. Legacy savings entries without a signed participation decision may fail the stricter audit. Preserve them for review.
- The workspace owner boundary and checkout settings remain in force. A signed end-to-end fixture does not enable real payments or replace independent owner acceptance.
