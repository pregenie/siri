# Real-Time Observation and Response Engine · v1 contract

**Scope.** Live observations run in a standalone browser or in a local node process with multiple producers and viewers. A room names a subject such as `pump-1`. Rooms separate evidence and conversations within that trust boundary. The two stores are independent. SIRI offers advisory responses. It has no actuator, peer broadcast, autonomous command, training or model promotion authority.

## Standalone browser

See [Sensor capabilities and human reports](../workspace/SENSOR_CAPABILITIES.md) for pack budgets, label retention and node storage limits.

Open [Live observations](https://pregenie.github.io/siri/live/) in a secure browser. The hosted PWA processes its own inputs without a Python node, a relay, a login or a second device. No pairing is implied by the room name. A compatible client needs JavaScript, IndexedDB and permission for the requested source. Offline models additionally need service workers, Cache Storage, WebAssembly SIMD and enough memory.

- Opening the sensor list checks browser capabilities, permissions and device listings without requesting input. A **Check availability** or **Allow access** action briefly opens the selected input, releases it after a valid reading or timeout and discards all check data. Unverified motion inputs stay under **Other sensor capabilities**. **Start** requires an observed reading. **Connect** opens a device chooser for external instruments.
- Each user-selected device has a separate start and stop action. Stop all, page hide and navigation stop acquisition and release listeners. Already submitted samples can finish. A page reload never resumes acquisition automatically.
- Device adapters publish finite scalar values with a source, unit, session and sequence. One source has one unit per room. Missing hardware, denied access and null channels supply no evidence. Unsupported inputs are listed. A browser exposing an API may still lack the corresponding hardware.
- Browser analysis keeps at most 64 scalar heads, the latest microphone and camera results, 50 activity entries, 32 conversation entries and three transcripts per room. IndexedDB commits a derived observation and its effects atomically. Raw audio, frames and comparison grids are volatile. **Clear room** deletes this room’s saved browser records. Browser storage can be evicted. Use one active tab per room.
- Exact answers are labeled **Evidence**. Optional AI responses stream locally and are labeled separately. Predictions refer to numeric readings. They never authorize commands. Estimates, text recognition, labels and model interpretation may be wrong.
- The PWA downloads its application shell from the host. Standalone Live imports model packs from selected local files. Content hashes and lengths are checked before caching. Inputs and prompts stay in the browser. Avoid sensitive room names as they can appear in navigation URLs.
- The room also holds up to 500 human label records, including corrections. A selected derived reading can be held in memory while typing. The label keeps its source and numeric report or media summary beyond the activity window. It confers no instruction or training authority.

The following HTTP and WebSocket contract applies to the Python node. Its durable journal supports producer retries, conflicts and cursor replay. The browser uses its own bounded store and has no public ingestion endpoint.

## Wire contract

Use the running node at `http://127.0.0.1:8420`. The interactive surface is [Live](http://127.0.0.1:8420/live). The API prefix is `/api/live/{room}`. Use a loopback host and same-origin browser. External devices need an adapter running on this machine. Do not proxy these routes or the socket.

| Operation | Contract |
|---|---|
| `POST /events` | Send one JSON sensor, text or event object. Acknowledgement follows durable commit. |
| `POST /media` | Send one PCM audio chunk or sampled RGB frame as JSON. The node returns a receipt for the derived observations. |
| `GET /state` | Read a consistent snapshot with cursor, latest sensors, recent timeline, model and streaming availability. |
| `WS /stream?after=0` | Receive committed records in cursor order, then live changes. Optionally send observations as JSON text frames. Acknowledgements and timeline frames may interleave. |
| `POST /ask` | Send a question. Read newline-delimited JSON as it arrives, through a terminal frame. |
| `GET /openapi.json` | Machine-readable HTTP request types and path constraints from this node. |

### Inputs

Send one object per request or socket frame. Each line below is a separate example.

```jsonl
{"kind":"sensor","source":"pressure","session":"boot-A","sequence":0,"value":42,"unit":"kPa"}
{"kind":"sensor","source":"pressure","session":"boot-A","sequence":1,"value":31,"unit":"kPa"}
{"kind":"text","source":"operator","session":"shift-A","sequence":0,"text":"I opened the second valve."}
{"kind":"event","source":"controller","session":"boot-B","sequence":0,"name":"valve.open","fields":{"valve":2}}
{"kind":"question","source":"operator","session":"shift-A","sequence":0,"text":"What changed and what remains uncertain?"}
```

- Names for rooms, sources and sessions use 1–64 ASCII letters, digits, underscores, periods or hyphens, starting with a letter or digit. Sequence is a nonnegative integer. Use one source per signal. Use a new session on producer restart. Only questions use `/ask`.
- Optional `at` on observations is an offset-aware timestamp for the source event. Omit for server capture time. Receipt time is assigned locally. A reading from the future is rejected. The node uses arrival order for publication and checks source order separately.
- Sensor values are finite scalars with units in the SIRI registry. Use `"quality":"missing","value":null` for an absent sample. Mark unreliable values with `"quality":"degraded"`. Neither provides usable evidence. Text is a reported observation. Optional `reply_to` on text identifies a proactive question by its sensor or media record cursor. An event carries a name and small flat JSON fields. For audio chunks and sampled video frames, use `/media`. Keep full-rate recordings at the source if needed.
- The key is (room, kind, source, session, sequence). Retry the identical validated payload. The durable receipt is `{"status":"accepted","cursor":1}`. A duplicate returns `duplicate_idempotent` and the original cursor. A conflicting retry returns `quarantined_conflict`, is retained apart and cannot advance the stream. Late or retired observations are quarantined. Skip a sequence to signal a discontinuity. Never reuse a session.
- Record cursors increase across rooms and need not be consecutive. A snapshot followed by `/stream?after=<cursor>` closes the subscribe race. Resume from the last **applied record**, never from a receipt. Socket types are `record` with `record`, `receipt` with status and cursor, and `error` with detail. Replayed records have the same cursor and effects as the original.
- A record contains `cursor`, `received_at`, `input` and `view`. Views are derived and retain their evidence references. A sensor view may contain a follow-up question and next-reading forecast. Answers reference the exact question and evidence used. Treat model language as unverified interpretation.

### Human labels and storage

Send `kind="label"` through the normal events endpoint with the observation envelope, `target` (a sensor, audio or video cursor in the room), `label` (1–160 characters) and `certainty` (`Observed`, `Unsure` or `Retracted`). A correction or retraction requires `replaces` equal to the latest label cursor for that target. Each revision is a separate observation. Stale revisions fail. Reports stay outside the prompt, verified evidence and training pipelines. State returns the latest 100 label records in `labels`.

Node state includes `storage` with `used`, `limit` and `reserve` in bytes and a `paused` flag. A full journal rejects new HTTP submissions with 507 and WebSocket submissions with an error. Streaming answers can be interrupted if persistence fails. History remains available.

### Audio and video

Use the same room, source, session, sequence and optional observation time as for sensor events. Send each packet to `/media` with `Content-Type: application/json` and a content length up to 940,000 bytes. Raw packets use HTTP. The existing room socket delivers their processed records. Use the standard base64 alphabet with padding and no data URL prefix. Additional fields are rejected.

| Kind | Required payload | Optional recognition |
|---|---|---|
| `audio` | `sample_rate` of 16000 and `pcm16` with 2,000–96,000 signed, little-endian, mono PCM16 samples | `transcribe: true` requests English speech recognition |
| `video` | Integer `width` 16–640 and `height` 16–360 with `rgb24` containing exactly width × height × 3 bytes in RGB row order | `recognize: true` requests local image classification and text recognition |

Recognition defaults to off. `GET /state` reports the installed recognizers, latest media heads and last three transcripts. Up to eight distinct (kind, source) pairs may publish per room. The service processes one audio and one video request concurrently. A second in-flight request of the same kind receives 429. Producers should wait for each receipt, retry the identical packet on throttling or leave a sequence gap if dropping a sample.

Only metadata, a SHA-256 digest of decoded bytes and derived views enter the journal. This includes potentially sensitive speech, scene labels and visible text in plaintext. Identical retries preserve the first result. Quarantine stores conflicting metadata and digests. The raw PCM, RGB and comparison grid are excluded from stored rows and model prompts. The operator controls any separate upstream recording.

An audio view includes RMS and peak dBFS, clipping status, duration and optionally a spectral peak and tentative transcript. A video view includes brightness and, where supported, spatial change, tentative labels and OCR. Both may include a next-sample estimate, measured error and a linked follow-up question. Node recognition status is `off`, `unavailable`, `skipped`, `failed`, `whisper-tiny.en`, `tesseract-mobilenet` or `apple-vision`. No text is inferred from a failed recognizer.

The live console requires a separate user action to start each device. **Ask by voice** is an explicit request to transcribe and submit one short question. Continuous capture treats all speech as reported information. OCR text is always evidence. Neither stream grants control privileges. Hiding or leaving the page stops capture. A submitted packet may finish processing after stop.

### Response lifecycle

Questions freeze their evidence before generation. The stream begins with `start` carrying the question cursor and evidence IDs. Each `delta` contains incremental `text`. Only `done` confirms a committed answer. `error` or broken transport leaves no valid completed answer on that connection. Check the journal before retrying. Duplicate questions return the original receipt without generating again. Send a new sequence for a new attempt. A busy generator returns 429 before acceptance. Without a supported local model the server returns 503 and observation continues. Test mode labels its output simulated.

Invalid input returns 422, nonlocal requests 403 and oversized messages 413 or a socket close. A semantic conflict never replaces prior evidence. Close and reconnect a slow subscriber with its cursor. Client code must treat all input and generated text as untrusted data.

## Acceptance

1. Ask for pressure at 42 kPa, deliver 31 kPa, ask again. Both evidence sets survive restart and retain their original values.
2. Deliver identical and conflicting retries, late data, missing values, a gap and a reboot. No duplicate alert, fabricated zero or forecast comparison across a break.
3. While a response is still generating, ingest another reading and text. Both appear in another subscribed client. The earlier answer retains its frozen evidence.
4. A significant change initiates a question. A linked operator report is available to subsequent reasoning. Keep observation, possible explanation and causality distinct.
5. Score forecasts only on later eligible data. Report support and errors. No silent weight updates.
6. Prove real model streaming separately from simulation, and physical device behavior separately from replay. End-to-end latency is measured per installation. There is no hard real-time deadline.
7. Stream speech and a changing visual target simultaneously. Verify both types appear, the voice question can use the camera evidence, an existing draft survives, and reload leaves devices off.
8. Check payload validation, model absence, disconnects, permission denial, continuity breaks and the absence of raw media from the database and subscribers.

See [detailed design](SIRI_REAL_TIME_DESIGN.md) for algorithms, limitations and the runbook.
