# Sensor capabilities and human reports

Open **Monitor → Sensor settings, checks and forecasts → Sensor capabilities** in the workspace. Selecting a capability never starts a sensor, grants permission or enrolls a device. Processing stays on this device. Numeric analysis works without model files.

## Choose what to run

1. Choose an input, including **External instrument** for manual observations. Choose whether to flag changes and select 30, 120, 300 or 600 reports per new channel. Existing channels keep their windows. Settings apply to this chat.
2. In **Add sensor**, use **Configure → Private history** to retain scalar reports. Start alone opens a temporary preview. For an already running preview, use **Assign sensor** and select **Private history** for future reports. Location remains temporary. Guest history is unencrypted.
3. Open **Models and storage** for optional English transcription, text and scene recognition or local explanations. Import the matching model and runtime files. Only the dependencies of the selected pack are needed. Files are checked against [the packaged manifest](../live/assets.json). Set up speech or vision in **Live observations** before starting the corresponding source. Speech recognition requires audio, and image recognition requires frames. A history of sound levels or brightness cannot reconstruct them.
4. A flag above or below the recent range compares the current scalar with the previous 5–20 reports in that series. The margin is half the observed range on each side. This inexpensive rule has no field accuracy estimate. It can flag small changes in a stable signal. It cannot diagnose a fault or identify a sound.

## Describe what happened

In the observation log, choose **Label event** next to the exact report. Check the value and time before saving. If a pump started when pressure changed, describe the start if you saw it. Choose **Unsure** for a guess. A label is a local human report. A matching reading and a label about it are related evidence.

**Event labels** shows saved reports and their revisions. Corrections and retractions append a revision. A retained event protects a copy of the selected scalar and up to 15 other retained readings on the same system at or within one second before its timestamp. Standalone channels have no automatic association. These times are browser timestamps with unknown physical synchronization. Previews, location and replay data are excluded. Raw media is never attached. A chat holds up to 500 labeled events with up to 100 revisions each. The workspace refuses more at the limit. Exported chats include their labels.

**Local comparison** checks whether earlier labels help interpret later changes. It compares the most common label for the same direction of change with the most common label regardless of direction. It uses earlier, separate sessions of the same system, channel, instrument, site, method, calibration and unit. Each supporting session counts once per label. It requires at least two supporting sessions and a unique winner for both estimates. Ties and insufficient support count as withheld. Only the latest observed revision saved before the later reading is eligible as prior evidence. Corrections can therefore invalidate an earlier comparison. Repeated events can still be correlated.

Agreement is a diagnostic on selected events. It cannot measure missed events, verify a cause, or establish that an updated model works better. Keep independent reference measurements and test later sessions, devices and sites before adopting any learner. No labels enter automatic training, model promotion, peer messages or prompts.

**Live observations → Activity** also supports labels for sensor, audio and video reports. Labels belong to that Live room. Standalone browser rooms hold 500 label records including revisions, separately from the rolling activity feed. Clearing a room deletes its labels. The node stores append-only records, returns the latest 100 label records at startup and checks the target and prior revision in the same transaction. These stores and the workspace remain separate. The workspace comparison uses workspace history only.

## Storage and placement

- Browser packs use one budget per app location and browser profile, initially 256 decimal MB. The display totals the current manifest's cached files, including the shared runtime once. It excludes browser overhead, unrelated files, local desktop models, histories and other versions. Browser storage can be evicted by the browser.
- Packs are pinned by default. Select **Allow automatic removal** and save the budget to make a pack removable. A later import can evict eligible packs in display order when needed. Lowering the limit previews the removals before applying. Remove an unpinned pack manually using **Remove**. A remaining pack keeps its shared files. Busy inference blocks changes across tabs. Installations require browser support for coordinating these changes. An interrupted installation may require a retry.
- Desktop model selection keeps its [existing memory and disk checks](MODEL_SELECTION.md). The browser manager cannot remove an Ollama or MLX installation. The node Live SQLite database defaults to 512 MiB. Set positive integer environment variables `SIRI_LIVE_MAX_MIB` and `SIRI_LIVE_RESERVE_MIB` before startup to change its page budget or the default 256 MiB free-space reserve. New writes pause at the limit, under disk pressure, or if the write-ahead log reaches 16 MiB. The log and temporary filesystem overhead are separate from the page budget. Exact retries and reads remain available. Resolve storage pressure, allow pending readers to finish or stop the node and make a verified archive before rotating the journal. The service never prunes evidence automatically.
- **Processing location** can check site offers after a verified node sign-in with the compute grant. The signed request includes a task and explicit site, with no readings or labels. It checks the owner's enrolled, available devices, standing private-data and workload policies, exact cached pack reference and declared capacity. The pack reference covers the model and runtime file digests. Pack size is only a memory lower bound. Results are declarations, with no proof of current latency, memory or accuracy. This check never leases a worker or forwards a sensor stream. Remote sensor inference is outside this release.

## Implementation and checks

| Responsibility | Existing owners and integration |
|---|---|
| Sensor discovery and capture | [Input adapters](../live/sensors.js) and [media capture](../live/capture.js) provide device support information and own permission requests. |
| Catalog and execution | [Shared capability rules](../live/capabilities.js), [workspace controls](../live/capability-panel.js), [local model selection](MODEL_SELECTION.md) |
| Model files and storage | [Manifest](../live/assets.json), shared cache and leases, [node journal](../../src/siri/live/journal.py) |
| Placement | [Signed owner check](../../src/siri/identity/capability_plan.py) reuses the [pool router](../../src/siri/pool/capability_router.py) |
| Feedback | Workspace snapshots and revision comparison, standalone IndexedDB, [node label schema](../../src/siri/live/schema.py) |

Run `node tests/workspace/capability-rules.cjs` and `.venv/bin/python -m pytest tests/test_live_capabilities.py`. With Playwright configured as in the [workspace checks](README.md), run `.venv/bin/python scripts/check_workspace.py --mode both --script capabilities`. The offline AI test also exercises a real language pack, pinned and busy protection, automatic cleanup and preserved chat history in disposable profiles.
