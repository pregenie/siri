# P0 · Participation under the governing principle

Protocol 2 implements [the governing principle](../../CHARTER.md#revised-governing-principle) at the [protected decision points](P0_PARTICIPATION.md). A receiver holds a request if required proof is missing, stale, inconsistent or outside its scope. Ordinary local use, recovery materials and voluntary exit remain under the owner's control. A hold is a request for evidence. It does not establish wrongdoing.

## Decisions a receiving node makes

| Risk | What the receiver checks | What still depends on people and infrastructure |
| --- | --- | --- |
| Coordinated deception | The receiver chooses reviewers using a local secret, the parties, activity and UTC day. Changing a request ID cannot reroll the ranking. Reviewers must be independent of the parties and each other. Shared controllers, origins, reported affiliations, recent reciprocal endorsements and shared source ancestry disqualify corroboration. Fresh dissent follows the same facts through a device or panel change. | A registrar must uncover common ownership. An observer must report the original source and any upstream records honestly. |
| Re-entry | Independent registrars bind a stable network-specific pseudonymous subject to an actor, controller, operational key and separate recovery key. Local reservations survive rotation. Signed policy suspensions follow the subject to a fresh receiver. | Registrars must consistently recognize the same subject. Newly invented identifiers or undisclosed control can defeat linkage if the registrars are compromised. |
| Manufactured history | Activity-specific limits use actual delivery sizes, elapsed time, distinct days, diversity and failures. An attested opening history requires individual records, two registrars, evaluation and reproduction before local outcomes start. | Independent reviewers must examine the source receipts. No node can infer missing failures from a selective disclosure. |
| Compromised equipment | A signed device appraisal binds an enrollment, approved build, protocol, measurement, one-use challenge, permitted operations and expiry. Critical actions require hardware assurance, activity qualification and a separate short-lived owner signature. | The external attestor must validate the real hardware evidence, freshness and device binding. SIRI checks the signed verdict. No native TPM or Secure Enclave verifier is bundled. |
| Abuse of governance | Separated roles authorize releases, investigations, appeals, key changes and reinstatement. The protected text has a fixed digest. Prior decisions remain available. | Different keys alone cannot prove independence. The initial roster and later reviews require governance outside the software. |
| Incompatible nodes | Each receiver checks its own signed policy, protocol, installed Python sources and current credentials. Peer cards and checkpoints bind the protocol and build. Unsupported records remain unusable. | Node owners install software voluntarily. An isolated node can miss an update until its policy expires. Private forks can operate separately. |

These rules apply to people, automated agents, companies and public authorities on the same terms. Treat observed conduct and evidence as the basis for decisions. Neither identity nor affiliation alone proves deception.

## Limits on trust

The following numbers are initial policy choices. Review them against field data before expanding access. Each row requires **all** its conditions.

| Tier | Counted successes | Span in days | Active days | Counterparties | Minimum lower confidence bound | Maximum units |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| New | 0 | 0 | 0 | 0 | — | 10 |
| Provisional | 10 | 30 | 5 | 3 | 0.75 | 25 |
| Developing | 50 | 90 | 20 | 5 | 0.80 | 100 |
| Established | 200 | 180 | 60 | 10 | 0.85 | 250 |
| Mature | 200 | 365 | 100 | 15 | 0.90 | 1,000,000 |

The receiver counts at most one priced success per counterparty per UTC day during the last 730 days. It requires three priced observations in the last 90 days and caps any increase at twice their median. For example, a hundred one-unit deliveries still leave a participant at ten units. Corrections retain the earlier record. An unsupported standalone assertion cannot raise a limit. The one-sided Wilson bound uses z = 1.645 and includes unsuccessful commitments. It is a conservative scoring rule. Correlated observations prevent interpreting it as the probability a person is honest.

Open disputes prevent promotion. The separate fulfillment, exclusion, capacity, outstanding obligation, credit and consent checks still apply. Zero additional unsecured exposure on a prepaid transaction does not remove evidence requirements. A ceiling is a maximum for that activity, never a guarantee of admission or a network-wide aggregate balance.

## Activate a release

Use the receiving node's database. Back up the database, the node's keys and local caches first. Protect the database, monotonic policy history, selection seed and system clock. Never load demonstration keys or synthetic history into an operating network.

1. On the exact integrated release, run `siri participation policy-info` and `siri participation policy-info --schema`. Record the protocol, build and protected digest. The build covers installed Python files under the SIRI package with normalized line endings. Restart after code changes. Dependencies, hardware and a running process need their own integrity checks.
2. Independently nominate at least 15 officers. Require three release custodians, two registrars, two investigators, two appeal reviewers, one device attestor and one each for proposal, test contract, implementation, evaluation and reproduction. Use distinct public keys, controllers and origins. Use opaque identifiers and exclude these officers from transactional roles. Provide a JSON policy draft with `kind` set to `policy`, the `officers` map and three distinct SHA-256 references named `test_contract`, `evaluation` and `reproduction`. Each officer entry contains `role`, `public`, `controller` and `origin`.
3. Prepare the draft once. Distribute the exact completed JSON for independent review of the test contract, changes, results and reproduction. Each signer signs on their own equipment. Use an existing local key file for the CLI or supply a compatible externally signed envelope. Never send a signing key to the collecting operator.

```sh
siri participation prepare draft.json > policy.json
siri participation fingerprint policy.json
siri participation sign "$MY_KEY" policy.json > my-approval.json
```

4. Compare the **genesis** fingerprint through an independent channel. Bootstrap each receiver using that trusted digest. Require signatures from the five lifecycle roles and at least two release custodians. A later revision requires approval under both outgoing and incoming rosters and the exact preceding digest. Never replace a ledger to bypass this check.

```sh
siri participation apply-auth --anchor "$VERIFIED_GENESIS" approvals/*.json
siri participation policy-info
siri participation export-policy > signed-chain.json
```

5. Deliver the signed chain over an authenticated channel to authorized operators. It includes the roster. A new receiver runs `siri participation sync-policy --anchor "$VERIFIED_GENESIS" signed-chain.json`. An existing receiver supplies its last revision to the publisher. The publisher runs `siri participation export-policy --after 1` for a receiver at revision 1. That receiver runs `siri participation sync-policy updates.json` with the resulting file. A bad intermediate revision rolls back the whole import. Expired historical revisions may be checked as links. The tip must be current and match the installed code. A rollback of application code needs a newly approved forward revision.
6. Check `GET /api/p2p/policy` on every participating node for the approved digest, revision, build, protocol, expiry and readiness. This is a public status report. A receiver still requires independent device and action evidence. Renew before expiry, at most 30 days from issue, and requalify all active participants and witnesses after each change. Reissue old peer cards and checkpoint records before admitting them. Remove outdated nodes from protected routing until they qualify. There is no remote installer.

## Enroll and verify

For each document use the same sequence of `prepare`, independent `sign` and `apply-auth` with the exact approvals for that document. Only policy genesis uses an anchor. The receiving operator can inspect a digest with `siri participation review DIGEST`. Times are Unix seconds. The schema command lists every field. Keep original evidence with its authorized custodian. Sign its digest and keep personal documents off the ledger. Network pseudonyms remain linkable within that network.

| Document kind | Inputs and required authority |
| --- | --- |
| `enrollment` | Provide actor, opaque subject, public and recovery keys, controller, origin, scope, affiliation digests, qualification contexts and proof digest. The participant, independent recovery key and two registrars sign. Evaluation and reproduction also sign nonempty qualifications. Leave ordinary participant scope empty. Give witnesses only the scopes they need. Resolve pre-existing local pins and credit key conflicts before enrollment. |
| `device` | Specify actor, public key, measurement digest, assurance and operations. Preparation generates a challenge. Obtain a fresh appraisal tied to that challenge and the approved build before signing. A positive result needs the device and attestor signatures. An attestor alone can quarantine. Maximum lifetime is one hour. Use the narrowest operations possible. Wildcard scope grants all operations within the remaining checks. |
| `history` | An optional one-time opening portfolio carries the actor, subject, context and records. Each has a unique receipt digest, counterparty subject, timestamp, positive integer amount and outcome. Require the four independent approvals described above. Signed local deliveries then extend the record. |
| `confirm` | The separate recovery key signs actor, exact claim digest and current device directive digest. The device must permit confirmation. Maximum lifetime is 120 seconds. Verify the full terms on a separate trusted device before approving. |

Use a stable network-scoped credential issued from independent enrollment checks. Plain hashes of names or email addresses are guessable. The software does not create or operate an external uniqueness registry.

## Review an action

A held operation returns its local intent when sufficient credentials exist. Review the terms, manifest, exposure, selected reviewers and devices. The receiving node requires two positive reviewers. Critical actions, exclusions, repeated reliance on a reviewer and a secret sample of about one in ten party/activity days require three. An audit needs reproduction and another method. Maintain a sufficiently large independent reviewer pool. Each reviewer signs separately.

```sh
siri participation fingerprint intent.json
siri participation attest "$MY_KEY" intent.json "$SOURCE" receipt supports "$WHEN" \\
  --terms reviewed-terms.json --lineage "$UPSTREAM" > observation.json
siri participation import observation.json
```

Use each actual upstream digest with a separate `--lineage`. Use `contradicts` for dissent and `reproduction` for the reproduction method. A direct original source has no upstream document. Digital observations expire after five minutes and physical inspections after one day. An objection covers the same local facts through reviewer or device changes while fresh.

Exposure above ten units, release imports, release adoption and exposure increases require critical controls. Specified deliveries, settlements, backing and escrow actions also qualify above 100 units of underlying value. Critical payments and covered settlement actions wait at least 30 seconds after the last required observation reaches this node. Complete confirmations and retry the unchanged request. Do not change evidence dates to shorten the hold.

Use `siri participation receipt CLAIM` for a completed decision, `history ACTOR CONTEXT` for the current ceiling and `outcome ACTOR CONTEXT REFERENCE STATE` to submit a witnessed correction. A missing-proof outcome returns exit code 2. Existing v1 successes cannot grant new authority automatically. Preserve historical accounting and reconcile ambiguous legacy records separately.

## Respond to incidents

- **Device loss or anomaly.** A recovery-key-signed `recover` targets the device public key. A bad attestor result, high-risk session telemetry, conflicting signed operation identifiers or over 120 new authenticated workspace commands within a minute can also suspend a device. Locking and withdrawal remain available. Use a different trusted device for recovery. A `clear` requires a newer hardware appraisal, the recovery signature and two appeal reviewers. A new operational key requires the previous recovery authority, fresh enrollment and two appeal reviewers. Reconcile a credit identity before migrating its key.
- **Local exclusion.** Run `siri participation exclude ACTOR CASE_ID fabricated_or_sybil_evidence --notes "evidence reference"` for that violation. Obtain the three selected reviews and a signed `investigate` directive from two investigators. The target is the fingerprint of the held intent. Case directives include the actor, reason and evidence digest. Retry the unchanged operation. Record an `appeal` signed by the subject's recovery key. Two separate appeal reviewers sign `restore` or `uphold`. Restoration retains the history. Local emergency revocation via `revoke ACTOR` withdraws that pin and requires reviewed reactivation.
- **Network suspension.** After independently reviewing a case, include the subject-to-case-digest mapping in `suspensions` in the next policy. Both rosters require two investigators in addition to release approval. A separate signed appeal ruling supports a later revision removing the suspension. Put its digest in `reinstatements` for that subject. Both rosters require two appeal reviewers. A local ruling cannot silently replace the network decision. The permanent `revoked` list is for retired keys. Distribute the revision to every receiver and confirm its digest. Unsynchronized nodes may retain the previous decision until update or expiry.

## Acceptance boundary

Run `python -m pytest`, `python -m ruff check src tests` and `python -m mypy src tests`. The [security tests](../../tests/test_sovereignty.py) use temporary ledgers and synthetic independent keys. The [browser exercise](../../tests/check_participation_market.py) uses a disposable market with simulated evidence. Neither establishes field independence.

Before production, repeat enrollment, contested settlement, revocation, reinstatement, key rotation, offline catch-up and restart with real independent operators and devices. Verify PostgreSQL concurrency, source and backup integrity, and the exact approved release on every node. A party controlling the local host, clock and database can bypass local enforcement. Other receivers must still require their own evidence.

The design draws on the separation of appraisal and relying-party decisions in [RFC 9334](https://www.rfc-editor.org/rfc/rfc9334.html) and versioned, expiring trust metadata in [The Update Framework](https://theupdateframework.github.io/specification/latest/). This implementation uses SIRI's own signed document formats.
