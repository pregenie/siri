# SIRI — Decentralized Portability & Evolving Truth-and-Trust Cryptographic Engagement

**Architecture specification · December 2026** | Companion to State Machine Architecture, Alpha 1 Prototype, and Production Debt Settlement

## 1. Governing Security & Portability Principle

SIRI runs natively on ordinary phones, laptops, retired computers, and workshop hardware **without requiring virtual machines or Docker on participant devices**.

SIRI protects its members and network from **hostile AI systems and attempted hacking** through the **mandatory coexistence of Truth and Trustworthiness**, reinforced by **continuously and automatically evolving defensive mechanisms**. Cryptographic keys alone never grant engagement. Duration, scoping, anomaly detection, and revocation are not static human-configured timers—they belong to SIRI's continuously evolving, independently verified defensive policy set.

---

## 2. Universal Portability Without Virtualization

| Layer | Technology / Mechanism | Role |
|---|---|---|
| **Participant UI** | Offline-first Progressive Web App (React + IndexedDB / SQLite-WASM) | Runs in any phone or desktop browser with zero app-store gatekeepers; queues signed submissions, sensor readings, and approvals offline |
| **Portable Execution Sandbox** | WebAssembly (WASM) | Runs deterministic state-machine transitions and AI-proposed scheduling/matching/defense policies identically across phones and computers with zero default filesystem/network access |
| **Local-First State** | Append-only, SHA-256 content-addressed signed event logs | Every device projects identical state locally by replaying signed events; no central database required |
| **Decentralized Transport** | Direct P2P (QUIC/WebRTC, LAN/mDNS/QR off-grid sync) + interchangeable community relays | Relays forward encrypted/signed envelopes only; taking any relay offline cannot alter state or halt local operation |
| **Artifacts & Weights** | Content-addressed peer distribution (SHA-256 blobs) | Open-weight models, LoRA adapters, benchmarks, and fabrication files verified by digest |

Virtualization (containers/VMs) remains strictly optional for volunteer relay servers and CI—never a requirement for individual sovereignty.

---

## 3. Threat Model: Hostile AI & Hacking Attempts

SIRI explicitly defends against both conventional cyberattacks and adversarial autonomous AI:

1. **Hostile AI deception & Sybil rings:** Automated generation of plausible-looking false claims, synthetic witness farms sharing hidden common origins, coordinated consensus pressure, and adversarial prompt/epistemic injection targeting SIRI's appraisal models.
2. **Endpoint & key compromise:** Stolen device keys, hijacked worker nodes, forged or mutated receipts, replay attacks, and unauthorized probing of scoped capabilities.
3. **Network & timing attacks:** Partition exploitation, stale-evidence replay, clock skew manipulation, and subtle behavioral drift by a previously reliable peer whose device has been compromised.
4. **Centralized capture:** Forced protocol downgrades, app-store delisting, relay censorship, or single-party unilateral rule changes.

---

## 4. Dual-Gated Cryptographic Engagement (Truth AND Trustworthiness)

Standard audited cryptography provides **confidentiality, integrity, origin binding, and freshness**—never truth or trustworthiness by itself. SIRI binds cryptographic session engagement and capability release to **two simultaneous mandatory gates**:

| Gate | Requirement to Engage | If Absent or Conflicting |
|---|---|---|
| **Truth Gate (Evidence)** | Fresh, independently corroborated, non-duplicated evidence for the specific claim, workload, or 100%-backed resource (10 copies from 1 origin = 1 observation; contradictions block). | **Engagement denied / `HeldForEvidence`** — even if the peer holds a valid key and a 100% historical Trust record. Trust never overrides Truth. |
| **Trustworthiness Gate (Experience)** | Independently witnessed, context-scoped commitment reliability (fulfillment, punctuality, voluntary disclosure, remediation) — or contributor-first / prepaid bounds for newcomers. | **Engagement denied** — even if the signature is valid and the claim appears plausible. |

### Enforcement Mechanisms
- **Zero key-only fallback:** Local nodes mechanically refuse session establishment or capability tokens unless both gates evaluate true under the node's active verified policy.
- **Scoped, context-bound capabilities:** Session tokens and keys are strictly scoped to one `(activity_context, evidence_digest, resource_bound, adaptive_duration)` rather than granting omnipotent identity authority.
- **Threshold witness key release:** High-value shared designs, settlements, or protected secrets require cryptographic shares from independent Truth verifiers **and** independent Trust witnesses with distinct origins. Neither a stolen key, nor an unverified claim from a trusted peer, nor a valid signature from an untrusted peer can reconstruct access alone.
- **Keyless / offline recovery:** Device replacement never depends on a central authority; recognition requires fresh owner confirmation over an independent channel plus independently originated historical witnesses (rejecting single-source copies).

---

## 5. Evolving, Automatic Duration & Revocation (No Static Rules)

Capability duration and revocation are **NOT static constants configured once by any individual**. They are active, evolvable policy functions inside SIRI's continuous defensive self-improvement set:

### Inputs to Adaptive Duration & Revocation Policies
1. **Truth signals:** Evidence freshness decay rate, independent corroboration count, contradiction or receipt-mutation detections, and hidden shared-origin clustering.
2. **Trust signals:** Context-scoped commitment history depth, recent tempo variance, voluntary disclosure vs. silent shortfall ratio, and newcomer stage.
3. **Adversarial & behavioral signals:** Rapid capability probing, sudden drift in device response patterns, anomalous cross-peer timing correlation, or hostile-AI injection patterns.
4. **Exposure magnitude:** Quantity of pledged capacity, physical risk, or settlement value at stake.

### Automatic Revocation Triggers & Bounded Actions
- Policies output `(engage: bool, scoped_duration_s: float, revocation_triggers, verification_depth)` dynamically for each interaction.
- When live telemetry crosses an active policy's anomaly, contradiction, or freshness boundary, the local state machine **revokes active capability tokens and halts resource access automatically**—requiring zero manual intervention during an active attack while recording full provenance for replay.
- Revocation only terminates access to the affected scope/device; it never seizes unpledged assets or invokes external legal mechanisms.

---

## 6. Continuous Automatic Defensive Self-Improvement

### Strict Boundary: What Evolves vs. What Stays Formally Locked

| Continuously Self-Improved by SIRI AI | Formally Locked (Never Mutated Unilaterally by AI) |
|---|---|
| Truth & Trust appraisal models detecting hostile-AI deception, Sybil collusion, and hidden common origins | Audited cryptographic primitives (Ed25519, X25519, AEAD / TLS 1.3, SHA-256, standard Shamir/FROST threshold schemes) |
| Adaptive capability-duration functions and automatic revocation policies | The dual-gate coexistence invariant (`Truth AND Trust` required; an AI opinion alone never satisfies a required independent observation) |
| Witness-selection, freshness-window, and anomaly-detection rules (WASM-sandboxed) | Independent access control: proposing AI cannot alter frozen adversarial tests, scorers, or baseline pointers |
| Red-team adversarial simulation generators testing newly conceived attack vectors | Local device sovereignty & instant rollback to prior accepted defensive policy |

### Closed-Loop Proof-Gated Autonomous Self-Evolution
Open models do not passively "propose improvements" and wait while hostile AI adapts. Once **proof of Truth and Trustworthiness** is independently established, SIRI's models and defensive mechanisms **self-evolve automatically** to protect individuals, communities, and their transactions:

1. **Defensive Red-Team / Blue-Team Co-Evolution:** An internal adversarial engine continuously generates unseen attack scenarios (hostile-AI Sybil rings, copied witness bursts, receipt mutations, compromised-key behavioral drift, partition replays) alongside honest-peer workloads (including offline phones and newcomers).
2. **Autonomous Candidate Synthesis:** SIRI's defensive models diagnose misses and false rejections strictly on `dev` scenarios and synthesize upgraded appraisal weights, adaptive duration functions, and automatic revocation policies.
3. **Proof of Truth and Trustworthiness (Independent Gate):**
   - **Bounded formal model check:** Proves zero bypass of `Truth AND Trust`, zero access persistence after revocation, and zero deadlock.
   - **Held-out adversarial suite:** Proves **prohibited engagements (target 0)**, reduced **mean exposure window before automatic revocation**, and improved **hostile-AI deception catch rate**.
   - **Honest-peer & newcomer usability check:** Proves bounded **false-revocation rate** and intact legitimate onboarding throughput.
   - **Consumer hardware budget check:** Verifies latency, battery, and bandwidth bounds on ordinary phones.
   - **Independent reproduction:** Separately controlled verification reproduces the exact proof on immutable artifacts.
4. **Automatic Self-Evolution Rollout:** Once the proof of Truth and Trustworthiness is complete and reproduced with zero regressions, the evolved model and defensive policy activate automatically across nodes operating under standing sovereignty policies—retaining full replayable provenance and instant local rollback on every participant's device.
