# Sifris distributed work and community learning

**Proposed implementation contract v1 · 17 December 2026 · Baseline [f1bd632](https://github.com/pregenie/siri/commit/f1bd63201aeb67581604dd0126bd896ded40659e)**

[Investigations in Sifris](../workspace/INVESTIGATIONS.md) documents the implemented local research loop, scheduled evidence checks and file-based exchange of predictions. The wider network and community acceptance criteria below remain separate.

**Recommendation.** Adopt a common way to describe a job, its permissions, its costs and its verified result. Let each authorized site decide what it can run. Place the work close to the data, model or credential it needs. Distribute independent work widely. Keep the tightly coupled steps of a single answer together.

First, show that a phone user can get a correct, timely result that their own equipment could not deliver alone. Then show that a second person benefits from the verified improvement. Measure the network cost of both.

This is a design for review. No new permission, production feature or measured performance gain follows from this document. The [Charter](../../CHARTER.md), [sovereignty rules](SOVEREIGNTY_V2.md), [Protocol 001](SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md) and [evidence trials](SIRI_AUTOMATIC_EVIDENCE_TRIALS.md) govern. “Must” is a release requirement. Numeric pilot settings below are proposed starting values unless identified as current or measured.

[Recurring decision](#the-recurring-decision) · [Evidence](#1-evidence-and-limits) · [Current system](#2-what-to-keep-and-what-to-change) · [Architecture](#3-one-job-many-independent-sites) · [Contract](#4-records-and-state-transitions) · [Traffic](#5-where-to-save-traffic-and-time) · [Placement](#6-how-to-schedule-work) · [Learning](#7-how-a-result-becomes-a-shared-improvement) · [Independent training](#71-independent-local-training-and-combined-results) · [Combining results](#72-choose-how-to-combine-the-results) · [Pilot](#8-field-trial-and-release-decision) · [Delivery](#9-implementation-order)

## The recurring decision

**For each objective, decide what evidence to seek, which test to run, what to change and when to check again.** Each cycle has a cost ceiling and ends with a recorded decision. The objective persists across questions, machines, experiments and model versions.

**Set the objective → Find missing data → Test the current approach → Try alternatives on separate machines → Combine and independently verify results → Decide → Measure real outcomes → Repeat, pause or close.**

For example, “distinguish a genuine zero from a missing reading” calls for a baseline error rate, a target, a deadline and a protected requirement to preserve genuine zeros. Suppose the current system handles 70 of 100 eligible cases correctly and the goal is 95. A proven change to 85 can be retained if it passes all protections. Keep 95 as the goal and investigate the unresolved 15 cases. These figures are illustrative.

### Objective record

Before spending resources, record the following in one owner-controlled objective record.

| Decision | Required information |
|---|---|
| What would count as success? | Intended beneficiary, observable outcome, baseline, target, unit, measurement window, deadline, minimum useful change and protected requirements. |
| What is still unknown? | Current finding, alternative explanations, supporting and conflicting evidence, missing observation, proposed test and what would change the decision. |
| What may the system use? | Permitted sources, machines, models and actions, data rights, review authority, maximum calls, elapsed time, bytes, energy, compute, money and independent verification reserve. |
| When does it run again? | Event triggers, earliest next run, latest review time, evaluation window, minimum evidence coverage, maximum idle interval, stop rules and authorized coordinator. |

### Proposed starting frequencies

A sensor can be sampled frequently while its model changes rarely. Keep observation, investigation, experimentation and release on separate schedules. These defaults are adjustable per objective and subordinate to safety, device and permission limits.

| Activity | Initial trigger or frequency | Work permitted |
|---|---|---|
| Answer or monitor | On a question or an authorized incoming observation | Run the accepted procedure locally when possible. Never wait for a training round to answer. |
| Reconsider immediately | A verified contradiction, critical failure, revoked grant or harmful regression | Stop affected work, contain the error and reassess. A critical issue bypasses batching and may trigger immediate rollback. |
| Search for data | On opening a gap, on relevant source change or when approved evidence expires | Search local records first. For a routine unresolved external query, start with a daily review. Use provider change notices and validators where possible. |
| Screen new evidence | On a complete new incident or outcome, with a daily catch-up for active objectives | Deduplicate, verify and re-rank gaps. Group related arrivals into one investigation. Do no remote work if no pertinent state changed. |
| Run tests and adjust candidates | On a repeatable failure or when the committed evidence coverage is met | Run a cheap diagnostic first. Use the next permitted idle window for competing rule, retrieval, routing or training trials. |
| Combine results | When required contributions arrive or the experiment window closes | Lock a versioned candidate. An incomplete cohort yields a limited or inconclusive finding. A weekly review can reconsider parked experiments. |
| Deploy and follow up | Only on an independently reproduced passing decision | Stage under policy. Check the next real outcome and the committed monitoring window. Revert on breach. Review inactive objectives monthly or on a named wake event. |

Schedule deadlines locally. Wake an authorized host on the earliest relevant event or due time. A timer schedules a review. Evidence and remaining budget determine whether to search or train. If a routine source repeatedly returns unchanged results, double its review interval up to the objective's freshness limit, for example one, two, four and then seven days for nonurgent research. Reset on material change. Coalesce missed routine checks on reconnect. Mark time-sensitive observations missed while offline as unknown.

**End every cycle with a conclusion.** Record the old and new values with uncertainty, which cases were won or lost, evidence for and against the conclusion, what changed, spend, remaining gap, next action, responsible machine or person and next date or event. Select one disposition — adopt, retain, reject, investigate, await evidence, suspend, resolve or retire. Stop spending when the objective is met, authority expires, the budget is exhausted or the next test is unlikely to change the decision. Preserve unresolved goals and earlier failures. Surface this as a short status in **My work** with optional evidence details.

## What a participant should experience

| A participant wants to… | Sifris should do this |
|---|---|
| Ask a question on a phone | Answer locally if a reliable rule or available model suffices. Show the destination and the smallest useful input when another machine is needed. |
| Use both laptops and a server | Pair each once. Offer the specific tasks each can perform. Route separate jobs concurrently. Withdrawing a laptop leaves the other offers intact. |
| Use Public without equipment | Sign in, submit a short question and receive a result. Keep the preview on its declared host. No volunteering, payment or model download is required. |
| Get help beyond their equipment | Show what is missing and offer authorized alternatives with destination, data, expected time and maximum cost. Require a new choice for any expansion. |
| Contribute while idle | Enable individual offers for serving, copying permitted files, testing, providing examples or training. Set limits once. See work performed, verified value and a single stop control. |
| Follow a problem to resolution | Keep the original objective, deadline, result, remaining uncertainty, next measurement and review condition together. Restore progress on reconnect. |

**The default user interaction is one question and one visible result.** Ask for another decision only when required by policy, ambiguity, risk, a new destination or a change in cost or data. An approved standing policy can cover repeated bounded operations. A model cannot expand that policy.

## 1. Evidence and limits

The two supplied Markdown files are successive revisions of *SIRI | Learning from community participation*. Revision 3 adds coordination, transfer estimates and targeted dataset selection. The Markdown inside the ZIP is byte-for-byte Revision 2. Preserve the following fingerprints so that a later evidence bundle can be distinguished from this one.

| Supplied file | SHA-256 |
|---|---|
| `SIRI_Community_Learning (1).md` | `9e8ea837c64fb1cebf7dc2af5d9f561111e054854f28d31a497f8ae71464f9d6` |
| `SIRI_Community_Learning (2).md` | `5014cf7fff31d5aee20eda47a2f0e043051772995a1d7b91ac9b28acd5326bf2` |
| `SIRI_Learning_Trials.zip` | `271fa26aa5d73cb9f9aca4b6b63755fd0964286966c44cb80b67e6722a0de863` |

The archive integrity test and its supplied offline `audit_results.py` passed. The audit recomputed summaries, matched scripts to recorded hashes, checked parent links and checked paired comparisons from saved scores. No models were retrained. Raw text and trained weights are absent. Authorship, independent replication and network performance remain unverified.

| Evidence | Finding | Consequence |
|---|---|---|
| Trial 1, 75 runs | Four projects averaged 37.5653% next-character accuracy. Equal-volume single projects averaged 36.8378%. The retrospectively best one reached 37.4567%. | Compare against a strong baseline selected on separate development cases. |
| Trial 2, 240 stage records | At stage four, repetition reached 36.4052%, more data from one source 37.0474%, and new sources 37.7939%. The last comparison gained about **0.75 percentage points** and won 18 of 20 pairings. Two losses occurred with seed 71. | Test diversity and replication separately. Shared projects, starting weights and evaluation cases make these dependent comparisons. |
| Revision 3 selection study | Reports 3.1821 bits per character for the selected replacement, 3.1967 for a random mix and 3.2340 for the incumbent. | Treat as a proposed experiment to reproduce. The ZIP lacks this study's run records and selection manifest. |
| Revision 3 connector example | Reports 42,931 response-body bytes received near two mock APIs and 36 summary bytes passed onward. | Count both links plus requests and framing. The ZIP lacks the demo, calculator and data-request example. No end-to-end saving is established. |

The two audited trials use a 12,187-parameter character predictor with four logical replicas on one CPU host. They support trying diverse **evidence**. They cannot tell us how many physical workers to use, whether training across homes is worthwhile, or whether a participant gets a better answer. A larger device pool, better routing, better retrieval and a better model require separate comparisons.

## 2. What to keep and what to change

This inventory follows the implementation at the baseline commit. A component or test harness in the repository does not establish that a public endpoint offers it.

| Existing path | What it does today | Required change |
|---|---|---|
| [Question lifecycle](../workspace/QUESTIONS_AND_DEVICES.md) and [follow-up](../live/followup.js) | Tracks objectives, evidence, outcomes and reviews in the workspace. A closed browser cannot collect new observations. | Attach durable job references to the question. Delegate a background review only to a separately authorized, available host. |
| [Personal browser](../live/personal.js), [coordinator](../../src/siri/workspace/personal.py), [worker](../../src/siri/workspace/worker.py) | Signed offers, encrypted requests and replies. An owner-scoped list ranks workers by prior assignment count. A worker handles one request. Liveness lasts about 30 seconds. Requests last at most five minutes. | Preserve encryption. Replace repeated list, take and check calls with scoped changes and notifications. Rank suitable workers by time to verified result. Bind all attempts to one logical request. |
| [Pool worker](../../src/siri/pool/worker.py) and [scheduler](../../src/siri/pool/state_machine.py) | Combines offer, work and verification in a poll. Each poll can trigger a scheduler cycle. Leases carry generations. Checkpoints, withdrawal, evidence holds, independent owner checks and paid reviewer constraints exist. | Make matching event-driven and incremental. Add short-lived capacity claims, coordinated resource reservations and narrow worker credentials. Keep this scheduler authoritative for pool units. |
| [Device trials](../../src/siri/node/efficiency.py), [capability planner](../../src/siri/identity/capability_plan.py), [training router](../../src/siri/pool/capability_router.py) | Owner placement is advisory. Training routing scores cache, memory, measured or assumed speed, interruptions and transfer. One upload rate also estimates model fetch. | Record direction, path, recent measured rates, uncertainty, actual residency and queue time. The reviewed tree has no verified layer-serving runtime behind the placement check. |
| [Public browser](../site/public.js), [service](../../src/siri/hosted/service.py), [router](../../src/siri/hosted/router.py), [preview](../../src/siri/hosted/preview.py) | The preview signs requests, quotes then confirms, sends the same question and context twice, and waits for a complete answer from a single local-to-host model slot. | Offer a single-submit path bound to the selected free host. Keep paid and external approvals separate. Add cancellable progress and safe recovery. |
| [Live journal](SIRI_REAL_TIME_CONTRACT.md) and [research adapters](../../src/siri/workspace/research.py) | Live supports durable cursor replay. Research performs a bounded approved lookup with provider-specific parsing. | Reuse the cursor pattern for job events. Execute bounded, typed, read-only connector plans near the source. Keep the raw stream local. |
| [Browser packs](../live/capabilities.js), [peer artifacts](../../src/siri/node/artifacts.py), [signed record sync](../../src/siri/node/p2p.py) | The starter downloads 8 MiB parts and checks the complete file. Peer pulls verify trees and fetch files. Record pulls can filter by participant but send no change cursor. | Add trusted chunk manifests, resumption and local reuse. Exchange authorized record differences with durable cursors. |
| [Research](../../src/siri/research/daemon.py), [allocation](../../src/siri/research/allocator.py), [releases](../../src/siri/release/state_machine.py), [hosted library](../../src/siri/hosted/library.py) | Research allocation, monitored release decisions, signed packages, evidence retrieval and rollback have separate implementations. Preview routing deliberately excludes shared releases. | Connect verified gaps to scoped data requests, training and protected comparisons. Require a signed distribution decision and a separate host rollout. |

**High-value observations.** A personal requester waits three seconds before each result check. Browser workers wait about 3.5 seconds between idle ticks and CLI workers about three. A fast job can therefore spend several seconds waiting for delivery. The pool worker's default background interval is one second. At negligible processing time, 100 continuously idle pool workers could generate about **8.64 million polls a day**. A 15-second renewal would yield 576,000 renewal intervals. These are rate projections. Actual calls, keepalive frames, headers and bytes require measurement. Pool counters currently measure serialized bodies and response content.

## 3. One job, many independent sites

A **site** is an administrative boundary such as one household or a hosted operator. A site may have several machines and networks. A local network alone proves neither ownership nor permission.

**One coordinator per job, with no global dispatcher.** The requester or a named trusted machine owns the plan, budget and recovery log. The requester can delegate scheduling without granting access to private content. Sites keep their own inventories. Each worker enforces its own limits again. The public operator is one possible site. It has no default authority over private fleets.

| Boundary | Authority | Data movement |
|---|---|---|
| This device | Local user and local settings | No network dependency for an installed local operation. Guests stay local. |
| My devices | Current owner and individual device grants | Send only the explicitly selected input, sealed to the worker. A coordinator can relay ciphertext. An owner may use multiple devices without an outside reviewer for ordinary private results. |
| Public | Authenticated account, admitted service mode, selected host and any approved price | Only reviewed question and context go to the host. Keep encrypted history backup separate. A preview login grants no pool, research, billing or training rights. |
| Community | Independently admitted parties, approved data and worker offers | First pilot uses public or deliberately constructed tasks. Private data never crosses to a community worker automatically. Community verification requires a different controlling owner. |
| External service | Authorized connector and its own source policy | Expose approved fields only to the named provider. Keep credentials at their holder. Treat the response as evidence awaiting validation. |

**Separate scheduling from transfer.** Control messages carry offers, opaque references, grants, reservations, progress and receipts. A payload goes by the shortest permitted authenticated path between its producer and consumer. Prefer same-device then same-site reuse. Use a direct approved path when available. Fall back to an approved encrypted relay within budget, with both legs counted. Never route model traffic through the coordinator merely because it scheduled the work. Keep [person-to-person messaging](../workspace/MESSAGES.md) and its permissions separate from compute.

**One place to decide each fact.** The workspace owns the question and final outcome. The coordinator owns the plan and logical step history. The personal service or pool owns its actual worker lease. The worker owns its local admission and resource limits. The hosted order system owns price, debit and refund. The existing settlement system owns community value. The release controller owns promotion. A shared record references those decisions and cannot override them. One objective can own many successive investigation cycles. Each cycle references its own jobs, frozen tests, candidate versions and signed conclusion.

## 4. Records and state transitions

### Shared records

Use a versioned envelope containing record type, schema version, unique ID, issuer, intended audience, creation time, expiry where applicable, policy revision, parent references and an integrity proof. Bind signatures to purpose and audience using the existing identity and admission rules. Reject unknown required fields, unsupported versions, expired authority and replayed actions. Keep raw private inputs out of shared records. Use opaque owner-scoped references for sensitive material. A public hash of a predictable private value can disclose it.

| Record | Required contents and invariant |
|---|---|
| **Question and job** | Question ID, objective, baseline, success test, authorized destinations, data class, deadline, cost and resource ceilings, risk, review trigger. One question can have many jobs. Each job has a stable submission key across retries. |
| **Grant** | Owner, devices, allowed purpose, operations, fields, recipients, storage and onward-use rules, validity, revision, withdrawal and stop limits. Treat processing, redistribution, example contribution, training and verification as distinct grants. |
| **Offer** | Scoped device or site identifier, grant revision, sequence, expiry, workload classes, approved runtime and model digests, cache state, available slots after reserves, memory, context, rates, measured path and time window. An advertisement cannot reserve capacity. |
| **Plan** | Job, coordinator, epoch, dependency graph, step contracts, selected offers, alternatives rejected and why, placement estimates, uncertainty, route, required verifier and maximum spend by step. Pin versions before dispatch. |
| **Reservation and lease** | Job, logical step, attempt, backend unit and generation, worker, grant, exact executable and input commitments, output schema, resource reservations, start deadline and expiry. One live generation may commit a step. |
| **Operation and receipt** | Stable effect ID, attempt ID, request commitment, authorized provider, idempotency support, state, evidence references, usage, observed cost and settlement reference. Reusing an ID with different content is a conflict. |
| **Evidence and outcome** | Source family, origin and revision, observation, receipt and decision times, units, quality, applicable scope, independent test, uncertainty, contradictions and eventual result. Preserve refutations and corrections. |
| **Dataset, candidate and release** | Objective and split commitments, rights, source lineage, parent, model and adapter compatibility, training recipe, code, seeds, spend, failures, protected evaluation, signed verdict, supported cohorts, previous good version and rollback trigger. |

### Execution rules

1. **Admit.** Record eligibility and the original deadline before checking capacity. Classify which steps can use a local rule, an existing verified result, a model, a connector or a separate verifier. No data transfer on discovery.
2. **Plan and reserve.** Compare feasible paths. Reserve the worker, required verification and remaining resources with bounded holds. Each site admits reservations atomically against its local capacity. Use short expiries and a common reservation order. Release partial holds if the path cannot be assembled. Never hold a database transaction across a network wait.
3. **Dispatch.** Persist the intended step and delivery event together. The receiver deduplicates by logical step and generation, rechecks the grant and acknowledges durable acceptance. Retain the existing personal ciphertext boundary and pool lease generation. A shared local resource counter must prevent the same GPU being promised to the personal worker, hosted server and pool at once.
4. **Observe.** Separate queued, running, waiting for evidence, waiting for capacity, verifying, accepted, rejected, cancelled and expired. A provisional answer may be displayed with its status. Only the agreed verification changes it to accepted. An unknown outcome remains open.
5. **Finish.** Commit a result once, release resources and record the receipt. Reconcile all attempts, including failed and duplicate work. Schedule the next observation or suspend with a reason and wake condition. Resolve the question only when the original success test passes. Retirement cancels future work. A late result cannot turn an interactive miss into a timely win.

### Failure and withdrawal

| Event | Required response |
|---|---|
| Lost response or duplicate submission | Query the stable job or order ID. Return the existing status or receipt. No second inference, settlement or credit for an accepted step. Identical prompts with distinct deliberate submissions remain valid. |
| Worker disappears | Keep verified dependencies. Expire or cancel the lease, fence the old generation and reassign only unfinished, replay-safe work within the remaining budget. Re-encrypt from an authorized source for the new worker. Never forward old ciphertext as usable input to another key. |
| Coordinator disappears | The original issuer or an explicitly delegated durable authority must atomically advance the coordinator epoch after expiry or revocation. Workers reject superseded epochs. On partition, suspend new grants and irreversible effects if authority cannot be established. Resume from the last committed event. |
| Owner withdraws, device overheats or foreground demand returns | Refuse new starts immediately on local withdrawal. Stop active work within the agreed device limit. Revoke access to further input, cancel reservations and preserve permitted checkpoints only. During disconnection, short leases bound the delay for remote withdrawal. Never promise instant remote deletion. |
| Provider write or payment has an uncertain outcome | Hold the reservation, reconcile the original effect ID with the provider and retry only with supported idempotency or explicit resolution. Model replay cannot replay a side effect. The first connector pilot is read-only. |
| Late conflicting result | Reject it as an authority to commit or pay. Preserve the dispute and trigger review if it challenges accepted evidence. |

## 5. Where to save traffic and time

### 5.1 Discover locally and deliver changes

* **Keep inventories local.** Each site keeps exact device state. Publish short-lived, signed capability summaries only to permitted audiences. Include coarse capacity, capability identifiers and freshness. Exclude owner rosters, filenames, exact location, prompts and private cache inventories. A site can keep working if a directory goes away.
* **Bound the search.** Check a local index first. Ask at most two authorized site directories initially and at most four in total for a pilot job. Expand only if time and bytes remain. No recursive broadcasts. Rank summaries, then ask finalists for current offers. Each community site is free to decline. A stale, absent or revoked offer contributes zero capacity.
* **Send changes.** Use one authenticated, narrowly scoped connection per active site relationship, multiplexing subscriptions where policy allows. Record a snapshot and cursor, then ordered changes, expiry and withdrawal notices. Acknowledge only after durable local application. On a gap, resume from the cursor or obtain a fresh scoped snapshot. Each reconnection rechecks grants. Reconcile commitment records by authorized participant, cursor and signed record ID. Never exchange the entire ledger to announce one change.
* **Reduce idle work.** Pilot a 15-second maximum quiet interval for an offered personal worker against today's 30-second liveness window. Piggyback renewal on useful authenticated traffic. Keep signed grant expiry and active work heartbeats distinct. A client with no offer or active job needs no persistent compute channel. Suspended phones must disappear on expiry.
* **Schedule on events.** Wake matching for a new job, material offer change, evidence arrival, checkpoint, completion, cancellation or earliest expiry. Coalesce changes by affected capability. A bounded repair sweep reconciles missed events. A keepalive alone must never trigger a pool-wide scan. If push is unavailable, use one bounded long poll, then randomized backoff within expiry. Retain legacy polling only for negotiated older clients. A notification is a hint. Only an authorized lease starts work.

### 5.2 Remove duplicate uploads and avoid stale answers

**Free preview.** Add a signed, single-submit operation limited to the named zero-price model and server. Bind the exact prompt, approved context, host, model revision, zero maximum, submission ID and short expiry. Admission must atomically enforce existing account and shared quotas, the one-slot limit and deduplication. Keep the 3,200-byte input and 256-token output ceilings. Return a receipt with the remaining allowance. An unexpected destination, price or model change requires fresh review. Refuse any attempt to select a provider, tool, paid plan or personal worker here.

At the current maximum input, eliminating the second copy saves up to 3,200 **unescaped input bytes** per request plus one request and response, before accounting for changed framing. Measure actual bytes and latency separately. The current quote path sends full text even though the price is fixed.

**Metered or external operation.** Keep explicit destination and price confirmation. Where a tariff permits it, issue a short-lived quote from bounded metadata and a keyed input commitment. Send the body once on approval. Recompute the binding, dimensions, price and caps before any charge. If quoting requires content inspection, disclose that before sending and retain the existing path until a compliant alternative is proven. Never save plaintext just to simplify retries.

**Progress and recovery.** Emit acceptance and coalesced progress updates. If streaming is supported, bound the buffer, label provisional text, flush useful batches and cancel upstream work on confirmed cancellation. Preserve the final integrity check. A lost connection can recover status by ID. If output was never retained, say so. A retry requires a deliberate new request. A short-lived encrypted response buffer requires its own retention policy. Repeated account panels should request only changed fields or paged receipts.

### 5.3 Move filtering to the source

Give the planner two operations inspired by [Cloudflare's connector design](https://developers.cloudflare.com/agents/tools/codemode/how-it-works/). Restrict the first version to reviewed operations. Reducing tool descriptions saves model context. Reducing web traffic depends on which link carries fewer bytes.

| Interface | Input | Result and enforcement |
|---|---|---|
| `search(criteria)` | Purpose, task, field requirements, freshness and remaining budget | A bounded list of permitted opaque handles with schema, version, permitted fields, locality, quota, estimated delay and bytes. No secrets, private data or unrestricted listing. |
| `execute(plan)` | Authorized handles, typed arguments, dependencies, projection, deadline, call and byte ceilings, failure behavior | Revalidate each operation at the host. Run independent reads concurrently when budgets allow. Return only bounded fields, provenance, timestamps, validation status, conflict markers and usage. Unavailable or invalid evidence stays unknown. |

Start with local sensor windows, manual lookup and approved public evidence reads. Enforce provider and address restrictions, allowed methods, response types, decoded sizes, redirects, timeouts and quotas at the connector. Credentials stay there. Treat remote content as untrusted data. No generated shell commands, dynamically installed peer programs, unsupervised writes or arbitrary network access. Do not use a broad administrator token as a worker capability.

* Request fewer fields, bounded time windows, pagination and source-side filters **before** downloading. Deduplicate in-flight reads only within the same authorization and freshness scope. Projecting 43 KB to a few fields at a remote connector saves the next hop. If the connector sits on the phone, the phone already paid for the download.
* Keep raw sensor streams in the local journal within owner limits. Transmit permitted changes, interval summaries, quality, sequence gaps, alarms and references. Preserve extrema and counts of missing samples. Reserve a priority path for alarms. Under congestion, coalesce replaceable display values and explicitly signal gaps. Preserve durable evidence, cancellations and receipts. No silent substitution of zero for missing.
* A reusable read must match provider, operation and schema version, normalized arguments, selected fields, source revision, audience, grant revision, units, time window and maximum age. Include the decision's as-of time for historical evaluations. Never reuse future evidence. Revalidate expired reads where allowed using [HTTP validators](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.2). Honor [cache restrictions](https://www.rfc-editor.org/rfc/rfc9111.html#section-3.5). Cache sensitive material only inside its authorized scope. No shared private prompt cache.
* Reuse a derived finding only while its inputs, method, release, permissions and validity are unchanged. Retain opposing evidence. Track duplicate source families even when URLs differ. On uncertainty, surface the gap and the next check.

### 5.4 Transfer a permitted artifact once

1. Publish an authenticated manifest bound to the accepted release, exact artifact tree, per-file size and digest, chunk boundaries and digests, compatibility, rights and expiry. Verify the manifest before trusting its chunk list. A matching digest alone cannot authorize use.
2. Check local content, then authorized same-site caches, then permitted remote mirrors. Transfer only missing chunks. Verify before marking complete, keep a durable progress map, enforce byte, disk and parallel-transfer limits, and coalesce concurrent demands. Use [conditional ranges](https://www.rfc-editor.org/rfc/rfc9110.html#section-13.1.5) only where the server supports them and the representation is stable.
3. Validate the reconstructed file and full tree before atomic activation. If any hash fails, discard the bad part, quarantine the source for review and try a permitted alternate. Keep the last accepted version available. A peer cannot install unreviewed software.
4. Replicate a popular licensed artifact once per willing site when anticipated reuse outweighs transfer, storage and eviction cost. Default to demand-driven transfer. Pre-position during approved idle windows only. Avoid announcing private content digests outside the authorized group. Raw distribution, serving and training rights are distinct.

**Example.** Four machines behind one internet link needing the same 5 GB model would download 20 GB separately. One authorized seed and three local copies require 5 GB over that internet link plus about 15 GB over the local network, before overhead. If a single resident worker can serve them all within deadlines, it may need no extra copies. Always show both internet and local traffic.

## 6. How to schedule work

### Choose the smallest capable plan

| Placement | Prefer it when | Reject or reconsider when |
|---|---|---|
| Local rule, evidence or model | A checkable result fits the device and deadline | Critical input is absent, quality inadequate or compute insufficient |
| Permitted model or adapter copy | Repeated local use repays transfer cost and rights permit copying | A cold start misses the deadline or the device fails the actual fit test |
| Whole job on a ready worker | A personal machine, declared public host or authorized community specialist has the exact model loaded | Permission, capacity, clock, path or independent verification is inadequate |
| Independent subtasks | Evidence lookups, scoring, alternative solutions, source checks or training candidates can proceed independently | Joining, duplication or disclosure costs more than the expected gain |
| Contiguous model stages | No single feasible worker fits and a trusted fast group has passed a matched runtime trial | Unqualified hardware, wide-area token exchanges, frequent churn or insufficient attention cache |

**Admission precedes ranking.** A feasible plan must satisfy every applicable grant, identity check, workload and data policy, required reviewer independence, model and tool compatibility, deadline, availability window, memory after reserves, power, traffic, monetary and retention limits. Unmeasured throughput is an estimate. An unknown permission or critical limit blocks that route. An unknown speed may justify a bounded nonsensitive probe. A benchmark from a different model, precision or context cannot certify a deadline.

**Timing.** For each edge estimate queue and connection setup, missing bytes divided by measured directional goodput, serial round trips, compute, tool calls, verification, delivery and a bounded recovery allowance. Include shared uplink contention and the return path. Use the longest dependent path through the graph, allowing overlap only for genuinely independent work. Calibrate against the measured end-to-end distribution. Treat sums of component percentiles as planning estimates. Measure the end-to-end percentile directly.

**Selection.** Rank feasible plans by estimated probability of an independently acceptable result before the deadline, using recent matched task and device cohorts. Where uncertainty overlaps, prefer less disclosure, fewer internet bytes, lower tail latency, less energy and then better distribution across eligible owners. Prefer local operation when comparable. If the local path clearly misses the target, skip the futile attempt. A new destination still requires authorization. Permit a second speculative attempt only when preauthorized, budgeted in full and likely to change the outcome. Never speculate on an external write.

**Fair allocation.** Count each controlling owner once when allocating community opportunities, then distribute within their eligible fleet. Use weighted fair service by resource class and historical service relative to offered capacity, with aging for waiting jobs. Distinguish a phone doing checks from an accelerator training an adapter. Keep immediate owner use, live work, fallback and independent verification capacity ahead of idle research. Use Protocol 001 to assign remaining resources, including bounded exploration. Recompute at offer changes, urgent failures, checkpoints and releases. A phone can be a requester or verifier without ever training.

**No feasible route.** Show the missing permission, evidence, resource or budget. Offer to wait for a qualifying event, work within a smaller approved scope or stop. Preserve the original objective and any valid partial improvement. Waiting holds no compute reservation. The original deadline still counts.

### Why model splitting is a later experiment

Recalculation of Revision 3's illustrative warm path uses 4,096 input tokens and 256 output tokens. Prefill produces the first output, leaving **4,351** positions to cross one boundary. Assume one two-byte-per-element hidden vector per position, one four-byte return ID per output token, 20 Mb/s and 40 ms round trip. The link time includes 256 serial round trips worth 10.24 seconds. No cold weights, compute, contention, tools, verification, framing, user link or failures are included.

| Simplified payload or delay | [Qwen3-30B-A3B config](https://huggingface.co/Qwen/Qwen3-30B-A3B/blob/main/config.json) | [DeepSeek-V3 config](https://huggingface.co/deepseek-ai/DeepSeek-V3/blob/main/config.json) |
|---|---:|---:|
| Whole remote model with matching tokenizer and packed IDs, client link | 17 KiB | 17 KiB |
| Hidden width | 2,048 | 7,168 |
| One internal stage boundary, forward payload | 17.00 MiB | 59.49 MiB |
| Estimated internal link time including 1 KiB return | 17.37 s | 35.19 s |
| Alternative stress case, one remote expert host per routed layer, both directions | 1.59 GiB | 6.74 GiB |

These are different links and hypothetical model layouts. The running preview uses Qwen2.5 1.5B over a text API. A 5 GB cold transfer alone would take 2,000 seconds at 20 Mb/s. The practical first investment is resident whole-model serving and independent work. [Published distributed inference research](https://arxiv.org/abs/2312.08361) motivates testing partitioning under measured conditions.

For a later split, pin the exact weights, template, tokenizer, runtime, precision, activation format, layer intervals, context, sampling state and cache leases. Require complete, nonoverlapping stage coverage. Let the trained gate select experts inside a stage. Keep attention state and expert groups together. Workers exchange protected activations directly and return token IDs to the entry stage. The coordinator stays outside this loop. Treat activations as sensitive.

Pause only on a complete typed tool request. Record the last committed token and tool receipts. Resume by appending the compact verified result when the prefix still matches. On cache loss, reconstruct only from authorized retained inputs, recorded results and compatible state. Otherwise suspend or explicitly restart. Test stage loss, slow links, withdrawal, tool pauses and quality parity against a whole-worker baseline before enabling any split. First qualify an owner-controlled fast network. Household-to-household splits remain off in v1.

## 7. How a result becomes a shared improvement

### First end-to-end case

A person asks on a phone, “Did the sensor stop reporting, or was the reading really zero?”

1. The phone retains the raw log. A local rule checks presence, units, quality, measurement time, arrival time, decision time and the device's status convention. A valid zero is preserved. Missing, stale, invalid and unknown remain distinct. If evidence settles the question, return the finding immediately.
2. If the firmware convention is missing, look for an approved manual revision. An authorized connector can fetch the relevant status definition and a permitted specialist can examine a synthetic example in parallel. Neither needs the raw stream, location or owner's chat. If de-identification is insufficient, keep that step private.
3. The phone checks the evidence against its private log. A stale value of 46 cannot be compared as current against a threshold of 30. For a fresh valid sample, check matching units and the applicable limit version before computing the comparison. If the inputs conflict, state what is unknown and request the next discriminating observation.
4. A community result requires an independent owner to reproduce the public test. A third machine under the original worker's control cannot satisfy that requirement. If the manual worker drops out, retain the other result and reassign only the missing lookup. Do not manufacture a verified answer when no verifier is available.
5. A later confirmed correction can open an improvement case with separate consent. The next household receives an approved parser rule or verified reference without receiving the first household's data. If the original question concerned restoring service, leave it open until the agreed series of fresh readings or an explicit suspension.

### Learning procedure and release gates

| Stage | Required decision and record |
|---|---|
| **1. Diagnose** | Record the verified failure, affected group, current baseline, counterexample and expected outcome. Distinguish parser defects, missing evidence, stale knowledge, poor allocation and model weaknesses. Try the lowest-cost plausible correction first. |
| **2. Request evidence** | Create a versioned request specifying skill, labels, coverage gaps, required fields, time range, permitted uses, error costs, rights, proposed comparators, protected tests, minimum gain, budget and expiry. Ask approved local sources first. Seek metadata from community catalogues and permitted external providers before transferring examples. |
| **3. Qualify** | Check origin, digest, derivation, terms, grant expiry, schema, units, label method and reliability. Separate inspection, local training, remote training, validation, derived distribution and raw redistribution. Hold contradictions. Record verified false claims as scoped negatives. Do not label an unresolved claim false. |
| **4. Protect evaluation** | Group mirrors and derived copies by source. Split households, incident groups, device or firmware families, time periods and generator families before augmentation. Screen exact and near matches across training, development, protected cases and retrieval. The independent evaluator keeps protected answers inaccessible. Exposure invalidates the comparison. |
| **5. Compare** | Keep the accepted parent, a rule or tool correction and a model candidate. Compare one strong source, multiple sources at equal volume, random eligible selection and targeted selection. Match token and compute budgets, tools and starting checkpoints. Use development cases for selection. Freeze the manifest before fresh confirmation. Keep failures, estimates and source-removal comparisons. |
| **6. Verify and reproduce** | Evaluate the actual served artifact after conversion or quantization, including older skills, uncertainty, valid zeros and fabricated readings. Separate contributor, trainer, evaluator and release authority. Require independent replication with fresh cases. Apply all existing protected gates. No average gain excuses a critical regression. |
| **7. Distribute and monitor** | Sign the exact release, compatible parents, supported task and device groups, evidence, limitations, rights, rollback target and trigger. Announce a small manifest. Eligible recipients fetch only what is missing, verify locally and stage under policy. Monitor matched outcomes. Retain the parent on inconclusive evidence and automatically restore it on a triggered regression. |

A source change or withdrawal blocks future uses under the old authority. Trace dependent releases, quarantine where warranted and decide whether to retrain, replace or roll back. Preserve permitted audit evidence. Revocation cannot remotely erase distributed copies or reverse prior training by itself.

**Two sources to screen.** The [UCI household power dataset](https://archive.ics.uci.edu/dataset/235/individual+household+electric+power+consumption) includes timestamps with missing fields. It can inform import tests after qualification. Require independent true-zero and cross-family examples. The [UCI air-quality catalogue](https://archive.ics.uci.edu/dataset/360/air+quality) documents a −200 missing marker and a research-only restriction. Hold disputed uses pending rights review. Neither source is an approved training set here.

**How learning travels.** Prefer a small signed rule, tested workflow or evidence package when it fixes the failure. Cross-model knowledge can travel through qualified examples and tests. Attach a trained adapter only to a compatible verified parent. Independent trials come before synchronized updates. Extend the [existing merge checks](../../src/siri/specialization/diloco.py) with the stricter comparison in section 7.2. Require compatible base, adapter shapes and scaling, training protocol, update semantics, cohort and round. Never assume that independently produced low-rank factors can be averaged safely.

[QLoRA](https://arxiv.org/abs/2305.14314) and [federated averaging](https://proceedings.mlr.press/v54/mcmahan17a.html) are candidate techniques. Require separate training qualification and compare communication, quality and privacy against independent local trials. At 10 million trainable parameters and two bytes each, sending and receiving a full update is 40 MB per worker per round, or 4 GB for 100 workers, before overhead. A local training grant alone cannot authorize exporting updates.

**When to improve.** Follow Protocol 001 levels 0–4. Restore broken protections first. Next obtain the cheapest observation that unlocks a decision. Then rank competing changes by expected additional verified outcomes per scarce resource, including expected future use, independent checks, reruns, bandwidth and rejected trials. Preserve exploration for underserved problems. Revisit on a material change or checkpoint, record the next review condition and stop on exhausted budgets or diminishing value. Compare a parent and successor choosing experiments on the same starting model and budget before claiming better research decisions.

**How to recognize work.** Attribute execution, new evidence, independent replication and useful refutation separately. Reward only eligible independently accepted work under an agreed funded order and [existing credit rules](../guides/COMMUNITY_CREDITS.md). Mirroring, retrying, being online and verifying one's own work cannot mint another reward. A zero-price pilot creates no payment obligation.

### 7.1 Independent local training and combined results

**Recommended first learning pilot.** Give different machines different experience. Let each improve independently where its data already lives. Compare the resulting specialists on shared, permitted cases. Combine what each demonstrably does well and test whether that advantage transfers to someone else. A user should normally need **one** answer from **one** selected model. Most of the combination work can happen between requests.

Separate three activities. Machines can train on distinct permitted datasets. They can run their resulting models locally against newly arriving real observations. They can also combine predictions, lessons or model changes. Each activity has its own grant, input and test. A device may participate in only one.

| Example role | Locally available information | Permitted result |
|---|---|---|
| Laptop A | Historical data with documented missing-value conventions | Specialist A distinguishes missing fields from genuine zeros. |
| Laptop B | Different sensor models with delayed, repeated and out-of-order events | Specialist B estimates freshness and flags timing errors. |
| Server C | Approved public manuals and constructed counterexamples | Specialist C identifies the applicable convention and can host a combined candidate. |
| Phone D | The owner's current readings and later observed outcome | Run the selected rule or model locally. Return an approved score summary or a separately reviewed correction. Keep raw readings local. |
| Independent test households | Unseen sensor families and outcomes under separate control | Evaluate the frozen candidates and return signed aggregate comparisons. |

One owner can run A through D. This makes effective use of their equipment. Independent community acceptance still needs separate control. A machine can disconnect after its work is saved. Other machines continue without a barrier at every training step.

**Three distinct data partitions per site.**

1. **Local training and development.** Freeze the source window and versions. Keep related cases together. A site may use real historical examples only under a training grant. Reserve local development cases for calibration and choosing a specialist.
2. **Shared practice cases.** Give each eligible specialist a versioned public or constructed set with common case identifiers and output meanings. For a common classification task, return bounded scores, uncertainty and abstention. For different tasks, return typed findings for the applicable fields. This set may be used to train a combined model and is therefore excluded from confirmation.
3. **Unseen real outcomes.** Freeze each prediction before the outcome arrives. Compare in shadow mode at the data-owning site, without changing a user's equipment or actions. Record when ground truth becomes available. Unresolved outcomes stay pending. Reassign a retired case to a future training revision only with permission and fresh replacement tests. Never train and claim independent success on the same incident.

**When raw data cannot travel**, send a permitted evaluator and approved candidate to the site if compatible and allowed. Another option is to run its local model on the common practice cases and share only authorized predictions. If neither path is permitted, keep the result local. Predictions, scores, adapters and evidence excerpts can all disclose sensitive information.

### 7.2 Choose how to combine the results

| Method | Conditions and combination rule | Communication and release |
|---|---|---|
| **Combine findings** | For complementary tasks, join typed facts by incident, time, units and revision. A validity check can veto a numeric prediction. An absent reading stays missing regardless of the other models' confidence. | Return only the required fields. Prefer a tested deterministic rule when it fully solves the problem. |
| **Route to specialists** | Keep distinct models. Learn a task-to-specialist choice from development performance, cost and coverage. Test the routing policy as a separate candidate. | Normally contact one qualified worker. Request a second opinion only for a material unresolved uncertainty within budget. |
| **Combine predictions** | For the same task, align case IDs, label meanings and forecast horizons. Fit bounded weights on separate development cases and calibrate them. Limit influence per shared source and owner. Record disagreements. Compare against equal weighting and the strongest specialist. | Batch on common practice cases first. On live cases use selective escalation. A majority vote cannot establish truth. |
| **Distill into one model** | Teach a smaller student from independently checked answers or calibrated outputs on the practice set. Different architectures can contribute. Use verified text or common label scores when tokenizers differ. | Distribute one validated artifact or serve it on a warm machine. The student must survive the same independent tests as the ensemble. |
| **Combine model changes** | Only for a declared compatible cohort. Pin the common parent, parameter map, representation, rank and scaling rules, training protocol, round and permitted weights. Reject stale or mismatched updates. | A scheduled exchange can produce a new candidate. Independently validate the actual converted artifact. Keep the specialists available if the combination loses a skill. |

For instance, if A finds a genuine zero and B finds that its timestamp is stale, the conclusion is “last known value zero, current value unknown.” Averaging the answers would discard the distinction. If two models answer the **same** question differently, check the evidence or request the smallest discriminating observation. Count shared sources once.

**Transfer contract.** A signed contribution binds the objective revision, site and grant, parent and candidate digests, local experiment ID, input partition commitment, learning or observation window, practice-set hash, task and label schema, calibration version, represented case IDs, missing outputs, usage, intended recipient and permitted downstream uses. An aggregator accepts each contribution once per frozen comparison. It records exclusions, coverage, weights, source dependencies and deadlines. A late contribution goes to the next comparison. If an essential cohort is missing, hold the decision. An independent specialist may continue training while others are offline. Never silently substitute its new version into a frozen trial.

**Traffic illustration.** With four machines, 1,000 cached practice cases and six aligned 16-bit scores per case, one collection carries 48,000 bytes of scores. Four separate 10-million-parameter changes at two bytes each total 80 MB outbound. The example excludes distributing the practice set, case identifiers, headers, authentication, retries, returned models and validation. Count those costs before choosing. Full language-model token distributions may exceed an adapter's size. Prefer compact verified outputs when they preserve the useful distinction.

**Existing implementation boundary.** The [site merger](../../src/siri/specialization/diloco.py) clips and averages named arrays weighted by reported local steps. Its submission type defaults signature and trust flags to true. The helper checks flags, dimensions and a base reference. It does not itself prove those assertions, recompute each submitted artifact's provenance or establish update semantics. Its comparison helper allows a tie with the best site and takes a configurable domain regression allowance. Treat both as research components. Require independently verified signed bytes, current authority, bounded contribution weights and a fresh protected decision before activation. Never let a participant purchase influence by reporting extra steps.

For a low-rank adapter the effective change is a scaled matrix product. Multiplying separately averaged factors introduces cross terms. Compare a mathematically defined weighted sum of effective changes or a validated equivalent representation, then reevaluate after any rank reduction. If these conditions fail, route to the independent models or combine verified outputs. [FLoRA](https://proceedings.neurips.cc/paper_files/paper/2024/hash/28312c9491d60ed0c77f7fff4ad86dd1-Abstract-Conference.html) examines this issue. [FedMD](https://arxiv.org/abs/1910.03581) and [ensemble distillation](https://arxiv.org/abs/2006.07242) motivate the different-model path. Sifris already has [teacher filtering](../../src/siri/specialization/teacher_distill.py) and [top-K distillation experiments](../../src/siri/specialization/logit_kl.py).

**Decisive comparison.** On identical unseen requests compare the current parent, the best development-selected specialist, routed specialists, a combined predictor, a distilled student and a compatible merged candidate where applicable. Include simple rules. Repeat with one site omitted and with a late or conflicting report. Match training and inference budgets or disclose their differences. Measure accuracy, calibration, false claims, protected groups, time and total traffic. A cheaper student can qualify as an efficiency improvement under a precommitted quality floor. Claim improved accuracy only if it is measured. A merged accuracy candidate must beat the parent and strongest single contributor by the agreed margin.

## 8. Field trial and release decision

### Count the experience and every link

Freeze the task mix, eligibility, deadlines, reference version, evaluator, budget, workload order and stopping rule **before** observing worker availability. Begin with the proposed four contributing households and two independent test households. Include a phone, ordinary computers and an adapter-capable machine. Withhold at least one sensor family and the test households from training. Use public or constructed inputs first. Add a distinct software-repair exercise with approved executable tests. Preserve fresh replication cases. This small group can demonstrate feasibility only.

**Primary outcome.** For each test household report 100 times the number of unique eligible requests with a verified result by the original deadline divided by all eligible requests. Give each household equal weight in the headline average. Use 60 seconds for bounded interactive work and the agreed deadline otherwise. Count waiting, unavailable, incorrect, timed-out and unresolved requests. Report late successes, newly solved cases and lost capabilities separately. One question may require several jobs. One eligible request counts at most once.

| Measure | Collection rule |
|---|---|
| Distribution and access | Count distinct independent owners completing useful work, task coverage, the largest owner's share, verified jobs per hour, denied or waiting jobs, and extra completions beyond the requester's own equipment. Break down by hardware and connectivity class. |
| Network | Count internet, local network, loopback, relay ingress and egress separately. Label each direction as control, artifacts, input, activations, token return, cache, provider, evidence, result, learning, verification or receipt. Tag retries and idle traffic without adding a second copy to totals. |
| Accounting | Count each directed transfer once at the sending edge. Reconcile receiver observations without double counting. Show application payload and observed wire totals separately, including framing, handshakes and retransmissions where observable. Mark unobserved legs unknown. Record origin traffic separately from total traffic. |
| Efficiency | Report total internet bytes per eligible request and per timely verified success, including cold fills, failed work, retries and amortized background traffic. Show idle bytes per offered device-hour separately. A zero-success denominator is undefined. |
| Latency | Measure from user submission through plan, queue, first useful output, verification and delivery. Report median and 95th percentile by task and link class, plus deadline misses. Keep interactive misses in the denominator and report the unfinished count beside latency for finishers. |
| Owner impact | Measure foreground slowdown, release delay after withdrawal, peak memory, energy above matched idle, accepted work per incremental kWh and rejection cost. Missing measurements stay unknown. |

Use ephemeral trace IDs and coarse cohorts. Keep detailed observations at the originating site under an explicit retention policy. Share only authorized aggregates. Do not log prompts, raw readings, secrets, full private URLs or stable household identifiers in central metrics.

### Experiments that can change the decision

| Comparison | Hold fixed | What it establishes |
|---|---|---|
| Current polling versus change delivery | Same workers, grants, task arrival trace, idle window and churn events | Control traffic, dispatch delay, missed notifications and recovery |
| Two submissions versus one free submission | Same declared host, prompts, model, response limits and accounts | Actual request savings, latency, correct quota use and replay behavior |
| Full fetch versus source filtering and verified cache | Same source snapshots, freshness, query and required facts | Bytes saved by link, information lost and stale-answer risk |
| Owner-only versus all permitted workers | Same cases, software and deadlines, alternate matched windows | Additional capability attributable to access |
| Old and new allocator crossed with parent and candidate model | Four combinations, comparable load, precision, tools, cases and budgets | Scheduling gain, learning gain and interaction. Avoid adding overlapping gains. |
| One worker versus a trusted two-stage group | Same checkpoint, prompts, outcome test and available budgets. Include cold and warm paths, tool pause and worker loss. | Whether partitioning enables a new job or beats a feasible whole-model route |

### Proposed pilot gates

These are initial decision thresholds for preregistration. They are neither existing guarantees nor estimates of current performance. Report paired wins, losses and uncertainty by household and task family. Run a baseline first and agree on sample size and precision before confirmation. Inadequate coverage or missing required measurements yields **inconclusive**.

| Change | Minimum evidence to advance to independent replication |
|---|---|
| Control and delivery | At least 70% less idle internet traffic per offered device-hour on matched remote links and at least 50% lower p95 dispatch-to-start delay for a ready, unloaded worker. No missed committed event after recovery. |
| Free preview | One signed body submission per new answer on the upgraded path. Lower measured upload bytes and no regression in p95 verified completion or timely success on matched requests. Each deliberate request uses at most one allowance. |
| Expanded access | At least one previously infeasible case verified on time for each held-out household, and at least five additional timely verified completions per 100 across the equal-weight average. No household loses timely success. |
| Bandwidth and latency | On the common feasible task set, target at least 25% lower internet bytes per timely verified result and 20% lower p95 verified completion time. Separately account for newly reachable tasks under their approved ceilings. Do not make the figures look better by removing hard requests. |
| Shared learning | Beat the strongest preselected applicable baseline by the committed task-specific margin on fresh cases. Retain old capabilities and pass the existing release, ownership and evidence requirements. A rule fix may win without any training. |

A change is judged on its own applicable gates. Preserve valid partial gains as bounded candidates. A useful access gain does not establish a bandwidth win. Any unauthorized disclosure, stale authority accepted, duplicate settlement, protected regression or test contamination stops the affected release. Restore the last good version, preserve evidence and reopen the failure. Use an independent replication before broad rollout.

## 9. Implementation order

Deliver independent changes behind separate versioned capabilities. Start with measurement on the current path. A legacy client can keep using its current authorized protocol. A version mismatch must never broaden permission or downgrade a protected operation. Switch back without losing in-flight job IDs, order history, accepted artifacts or owner settings.

| Order | Responsible component and deliverable | Acceptance and failure drills |
|---|---|---|
| **D0 · Baseline** | Extend [pool telemetry](../../src/siri/pool/telemetry.py), [WAN pilot](../../src/siri/pool/wan_pilot.py) and local, browser and hosted timing records. Define the objective record, recurring decision log, trial contract and trace definitions. | Reconcile known payloads, one direct and one relayed transfer, cold install, warm cache, retry, disconnection and a failed job. Establish the current idle, queue and completion distributions. |
| **D1 · Low-risk savings** | Personal and pool transports deliver scoped changes with resumption. Schedule from events. Implement free-host single submission separately. Preserve the existing remote approval path. | Compare old and new on identical traces. Lose an acknowledgement, duplicate a request, revoke a grant, exhaust quota, retry after restart and test two simultaneous clients. No new worker authority, lost job or double debit. |
| **D2 · Owner fleet** | Add the common job references, local capacity accounting, timed offers, explicit policy gates and advisory planner. Run planning without dispatch first. Enable whole jobs on paired devices after comparing estimates with actuals. | Phone, two laptops and server under one owner. Reject an incompatible model. Withdraw one laptop mid-job. Disconnect the coordinator, replay an old epoch and recover. A private task must never escape to Public or the pool. |
| **D3 · Evidence and reuse** | Add typed read-only connector plans, local filtering, signed difference exchange and resumable artifact transfer. | Revoke a connector, change a unit, expire a source, return a conflicting reference, interrupt a download and corrupt a chunk. Verify limits on every leg and zero provider calls after a denied request. |
| **D4 · Cross-owner pilot** | Add bounded site discovery, independent verification reservations, narrow device credentials and supervised execution of approved tasks. Use whole jobs only. | Run the sensor and software tasks. Remove a worker and the only verifier separately. Test related identities, duplicate receipts, no available peer, a delayed result and a backlogged owner. Require the full participant outcome report. |
| **D5 · Shared learning** | Connect [outcome learning](../../src/siri/research/outcome_learning.py), [dataset construction](../../src/siri/specialization/dataset_builder.py), [leakage checks](../../src/siri/specialization/leakage.py) and [signed release bundles](../../src/siri/release/bundle.py). | Hold a rights conflict. Detect a mirrored source and hidden sibling. Compare rule, retrieval, independent specialists and combined alternatives. Confirm that an unchanged source produces no repeat training job. Demonstrate one benefit on a different household, then force a regression and roll back. |
| **D6 · Conditional research** | Evaluate model-stage placement and synchronized updates independently if D0–D5 leave a measured gap. Investigate [LocalAI workers](https://localai.io/docs/administration/p2p/) as an optional runtime adapter. | Test failure recovery, memory, measured transfer, quality and interoperability. Keep each experiment disabled if a simpler plan meets the need at lower cost. |

**Migration safeguards.** The current [node pool API](../../src/siri/node/server.py) includes control-authorized operations. Issue scoped, expiring worker and verifier capabilities before extending access beyond trusted administration. The personal coordinator must never see decrypted content merely to rank devices. A cross-site broker can route offers without possessing the authority to accept work, publish learning or settle a receipt.

**Regression suites to extend.** [Personal fleet](../../tests/test_personal_fleet.py), [pool scheduling](../../tests/test_pool_state_machine.py), [worker HTTP](../../tests/test_pool_worker_http.py), [telemetry](../../tests/test_pool_telemetry.py), [artifact transfer](../../tests/test_p2p_artifacts_and_two_owner_pilot.py), [hosted accounts](../../tests/test_hosted.py), [source access](../../tests/test_workspace_sources.py), [research policy](../../tests/test_protocol_001_research.py) and [signed releases](../../tests/test_release_signed_bundles.py). These suites supply starting fixtures. The cross-household measurements above still have to be collected.

**First implementation decision.** Fund D0 and D1 first. They address a visible delay and redundant traffic without requiring new community access. Use D2 to rehearse independent local training with public fixtures on two owner machines and to solve the sensor case. Keep the outputs experimental until the shared learning gates pass. The first shared learning milestone is D5 when a previously unseen household benefits from a verified, reversible improvement without needing the originating private data.
