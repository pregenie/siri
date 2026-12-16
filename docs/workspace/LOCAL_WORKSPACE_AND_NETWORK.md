# Local workspace and verified network access

Updated December 16, 2026. This continues the workspace checkpoint on main at `d5417b3`. The [original acceptance cases](../../tests/workspace/acceptance.json) remain intact for historical comparison. The current requirement allows every user to operate the sensors on their own device, including a paired user with read-only grants.

## What works locally

Launch `.venv/bin/siri workspace` and open the displayed loopback address. A guest can complete the following workflows without a SIRI ID. Guest history is unencrypted in this browser. Use a private profile for sensitive material.

| Workflow | UI and verification |
|---|---|
| Local operation | Guest chat, drafts, evidence, sensor controls and local AI work with network access locked. Reload, device permissions, offline use and profile isolation were exercised. |
| Immediate preview | In **Sensors**, start an available source directly. Device permission may be required. Preview samples clear on stop, hide and lock. Choose **Configure** to set retention. A browser API can exist without a working sensor. |
| Optional assignment | Leave the system blank for standalone readings. Use **Assign sensor** on its card or create a system in **Monitor**. Reassigning a live source starts new channels for all its axes. Retained earlier reports stay with their original binding. Registration requires a system, retained data and sending permission. |
| Context and parking | Choose **Vehicle**, supply speed and supporting signals, and check the displayed explanation. **Confirm or correct** is a temporary report. Tests exercise motion, gaps, conflicts, stale signals, correction, stop and expiry. |
| System analysis | Choose one system, then **Analyze**. Review the local model, evidence, question and eligible history. Temporary analyses disappear on close or stop. Retained analyses preserve the draft. A question can explicitly compare named systems. |
| Conversation | **Chat memory** includes up to four completed local model exchanges from this chat with the same source scope. Turn it off or choose **Start fresh**. The latter preserves the transcript. Node questions, guide responses and temporary previews are excluded. |
| Documents | Attach up to eight UTF-8 text, Markdown, CSV, TSV, JSON or log files, each up to 2 MiB. Search scans the entire text and returns bounded excerpts with line references. Simple matching labels with consistent units support subtotals. A local workspace or loopback node also extracts PDF, Office, HTML, images and recordings. See [Questions and devices](QUESTIONS_AND_DEVICES.md) for limits and recognition requirements. |
| Follow-ups | Save an objective against the original answer. Link evidence, compare options, schedule a review and measure changes. Cross-chat reuse of a saved lesson requires permission. |
| UI and UX | Monitor shows the selected system, readings, estimates, evidence review and correction actions. A compact phone selector keeps readings visible. My SIRI ID distinguishes local use, pending verification and a signed session. Private history, sending, recovery, jobs and marketplace controls stay separate. |

The parking estimate needs speed at or below 0.3 m/s over 30 seconds of continuous reports, at most five seconds apart, plus gear in park or ignition off with parking brake set. Motion or conflicting information prevents an inferred parking result. Long stops alone remain uncertain. Unknown calibration is disclosed. These thresholds are provisional. No physical vehicle or safety qualification has been performed.

## What opens the network

1. **Login.** A workspace device proves possession of its signing key for the issuing ledger, with a current grant and a time-limited session. A system using the paired API presents its own revocable token. Relay mailbox logins are separate.
2. **Independent verification.** The receiving system checks an admission for the exact connection type, endpoint and credential fingerprint. The existing participation policy rechecks the approved build, enrollment, device appraisal, independent evidence and activity-specific trust history. Authentication alone grants no resource access.
3. **Permission.** A verified connection still needs the operation's scope. Private commerce and other signed operations retain their separate proofs. The UI can show an old status between requests. The server checks again on use.
4. **Transport.** Outside the computer, use HTTPS or WSS and a certificate valid for the destination. A local node or relay can use loopback HTTP with the same login and admission requirements. Direct peer, relay and provider clients check the destination before sending. The browser has no automatic LAN or public relay fallback.

Static application files, minimal relay health and login bootstrap remain available. The loopback ledger identifier supports login. A pairing challenge can only create a scoped credential, which still needs admission. Lock and logout can end a session even if trust has lapsed. The browser-only Live observations page is at `/live/`. The node journal under `/api/live/` requires a verified local device, including for WebSockets. A bidirectional stream requires both status and control rights and rechecks authorization on activity and during idle periods. Shared node chat uses `/api/v2/ask` with a signed request. The old unsigned listings call is closed.

## Operator setup

Use the intended receiving ledger via `SIRI_DATABASE_URL`. Follow the [protocol 2 operator procedure](../specs/SOVEREIGNTY_V2.md) for policy, enrollment, reviewer selection, signed observations, approved builds and device authorization. Changing enforcement code changes the build digest. Existing operators must qualify the new build before reuse. Keep trust roots and session files under operator control. Synthetic test keys and approvals belong only in disposable fixtures.

| Channel | Endpoint | Credential argument |
|---|---|---|
| `workspace` | Ledger ID shown under My SIRI ID | Device public key from the pending verification details |
| `device` | Pairing ID on the receiving node | SHA-256 of the issued phone token |
| `node` | Destination origin on the calling system | SHA-256 of that destination's paired token |
| `service` | External provider origin | SHA-256 of the operator's service session secret |
| `relay` | Relay origin, using HTTPS for the WSS counterpart | SHA-256 of the relay login token |
| `mailbox` | Mailbox ID on the relay | SHA-256 of the relay login token |
| `sender` | Home node public key | Authorized sender public key for signed relay commands |

Use lowercase hexadecimal fingerprints or public keys only. Never pass raw tokens on the command line. To create a paired device login, run `siri node pair-code` on the host and consume the short-lived code once. Classic tools accept a code on the local host and show the pairing ID and credential fingerprint. Remote systems can use the TLS pairing endpoint. Provision TLS separately before using a remote address.

Run the following command with the enrolled actor being reviewed.

```sh
siri participation connection ACTOR CHANNEL ENDPOINT CREDENTIAL
```

When evidence is missing, review the held intent and its exact terms with the selected independent reviewers. The terms object uses the keys `channel`, `endpoint` and `credential` with the exact strings supplied. Reviewers use `siri participation attest` with the terms file and original observation time. Import each signed observation via `siri participation import` and repeat the connection command. An incomplete panel, stale appraisal or revoked pin keeps the connection closed. Renewal requires current proof. Reappraise changed devices or rotate expired credentials and qualify the resulting intent. Use **Check verification** under My SIRI ID to refresh the workspace.

### System sessions

Set `SIRI_NETWORK_TRUST_DB` to the calling system's qualified trust database URL. For outbound clients, `SIRI_NETWORK_SESSIONS` points to a private JSON file with owner-only permissions such as 0600. Index it by exact origin, including a nondefault port. Each entry has an integer `expires` in Unix seconds and only the credentials needed there. This deliberately expired example contains placeholders.

```json
{
  "https://node.example.invalid": {"expires": 0, "node": "<paired token>"},
  "https://relay.example.invalid": {"expires": 0, "relay": "<relay token>"},
  "https://provider.example.invalid": {"expires": 0, "service": "<operator session secret>"}
}
```

Relay operators also set `SIRI_RELAY_SESSIONS` to a private JSON file mapping each token's SHA-256 to an object with `mailbox` and integer `expires`. Use independently generated high-entropy secrets of at least 32 characters. The service secret authorizes SIRI locally and is never forwarded to a provider. Providers can separately require their own credentials. Removing an entry or revoking the actor closes future access. Sign out paired devices via `POST /api/pair/logout`. For a lost device, use the host's revocation controls.

These controls cover SIRI application access. They do not install an operating-system firewall or manage other applications, third-party infrastructure or network admission outside SIRI. No production identity, trust policy, service credential or certificate was created during local validation.

## Verification

The local run passed 376 Python tests, Ruff, mypy across 285 files, JavaScript syntax checks and the deterministic state, document and memory tests. The browser, local workflows, pairing, lifecycle, guide and AI harnesses all exited successfully. Local evidence is in the ignored folder `artifacts/workspace/local-ux-20261214-1359/`. The screenshot review is `artifacts/workspace/SIRI-Local-Workspace-Review-2026-12-14.html`.

The [test commands](README.md#repeat-the-checks) include Python, browser, document and state checks. [Connection tests](../../tests/test_network_access.py) exercise missing, revoked and expired access, mailbox isolation, destination changes, scopes, absent proof and logout during a stream. [The TLS test](../../tests/test_network_tls.py) uses separate temporary client and server ledgers, a temporary trusted certificate and an actual loopback socket. The client makes no request until destination approval. The receiver returns 403 before device approval, 200 after approval and 401 following logout.

Chromium, Firefox and WebKit exercised the interface in isolated browser profiles. Browser tests used simulated signal streams for reproducible multi-axis and vehicle checks. A local Qwen2.5-3B run recalled a prior chat detail, kept 118.45 kPa separate from 967.25 kPa until comparison, and calculated $19.30 using lines 1501 and 1502 while excluding tax. A local SmolLM2 pack was tested with a damaged import, a valid retry and offline questions. The market rehearsal used synthetic credits and independent fixtures.

Field validation with physical sensors and vehicles, production identity enrollment, external provider and relay acceptance, release and owner review remain open.
