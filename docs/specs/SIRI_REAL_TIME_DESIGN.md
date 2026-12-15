# Real-Time Observation and Response Engine · v1 design

**Goal.** Give the local SIRI node a continuously updated view of a subject. It can register a change, ask the operator for context, answer against a fixed point in time, and measure its next prediction when another reading arrives. The [contract](SIRI_REAL_TIME_CONTRACT.md) defines the externally observable behavior. The [acceptance tests](../../tests/test_live_engine.py) exercise the implementation.

## Start on any device

Open [Live observations](https://pregenie.github.io/siri/live/) directly, or select **Live observations** on the [PWA home screen](https://pregenie.github.io/siri/). This works independently of any paired computer. The browser hosts its own room. Use a current browser on Windows, macOS, Linux, ChromeOS, Android, iOS or iPadOS. Support follows browser capabilities, device hardware, available memory and user permissions. A missing API cannot be enabled by SIRI.

1. Open **Device sensors and instruments** to inspect available sources. Select **Start** beside an input. Check its units and time before relying on the reading. Each available channel is sampled at most once a second. The browser may provide slower updates. **Unavailable here** lists absent APIs.
2. Start camera or microphone monitoring separately. Select **On-device speech, vision and AI** to import verified local files. Open **Monitor → Models and storage** in the workspace to manage the shared browser packs. Enable recognition before starting the relevant device. To ask about a printed sign, enable **Read text and label scenes**, start the camera and wait for visible text. Use **Ask by voice** with the English speech pack, or type your question. Exact readings and reports work without a language model.
3. Try **Add a reading** or **Add observation**. Change a reading substantially and reply to SIRI's follow-up. Switch rooms to separate subjects. Select **Stop all device inputs** or hide the page to release devices. Reload to review recent records. **Clear room** removes saved records for that room.
4. After the service worker caches the app and selected packs, reopen the same URL offline. Clearing site storage also removes downloaded packs. Devices with insufficient space can continue using measurement and direct evidence mode without installing the packs.

### Device coverage

| Input | Derived readings and constraints |
|---|---|
| Motion and rotation | Acceleration with gravity, linear acceleration, gravity, angular velocity, orientation, compass where supplied and absolute or relative orientation quaternions. Generic Sensor APIs or motion and orientation events. |
| Environmental | Light, proximity, air pressure and magnetic field including uncalibrated readings when exposed. Browser support varies. |
| Position | Explicit geolocation permission. Latitude, longitude, horizontal accuracy and available altitude, altitude accuracy, heading and speed. Precise coordinates are sensitive. |
| Device and pen | Battery level, charging state, screen rotation, pen pressure and tilt during contact. |
| Bluetooth | A user-selected standard heart-rate monitor or Environmental Sensing device with readable temperature, humidity or pressure characteristics. |
| Serial | Browser-selected port, 115200 baud, one UTF-8 JSON reading per line, for example `{"source":"pump","value":31,"unit":"kPa"}`. The adapter prefixes the source with `serial.`. Other protocols require a producer that translates them into readings. |

The [shared adapters](../live/sensors.js) and [capture controls](../live/capture.js) feed either the local node or the [browser engine](../live/device.js). Browser rooms use IndexedDB with bounded histories and per-source continuity checks. Capture starts a new session. The adapter omits absent channels and stops on errors. Fast instrument channels are sampled, so preserve full-rate data upstream when needed. Neither browser APIs nor this implementation expose every proprietary hardware sensor.

The [service worker](../sw.js) caches the shell and serves installed model files locally. The [manifest](../live/assets.json) pins every dependency by size and SHA-256. Download buttons include the uncached shared runtime in their size estimates. English Whisper Tiny, MobileViT and Tesseract, and optional SmolLM2 135M run in browser workers. The AI path uses a bounded prompt and a 96-token generation limit. Exact lookups, summaries and prior-question recall read the saved facts directly. Free-form AI can repeat or invent explanations. Check the observations shown with the response. The journal stores sensitive derived text in browser storage and the node journal is independent.

### Desktop node on Windows, Linux or macOS

Install Python 3.12, uv, Tesseract with English data on PATH, and an available local model runtime. With Ollama running and a local model already installed, replace `your-model` below with its installed name. These commands work from the checkout in PowerShell or a POSIX shell.

```sh
uv sync --locked --inexact --extra live-audio --extra live-vision
uv run --no-sync python -m siri.live.setup_media --speech --portable
uv run --no-sync siri start --backend ollama --model-ref your-model
```

The portable path uses CPU ONNX Runtime with a checksum-verified MobileNetV2 classifier and Tesseract over stdin. It needs neither Swift nor MLX. It checks English language data at setup. Use `--vision` to select the native helper on a Mac with Swift or the portable backend elsewhere. An installed portable pair takes precedence. Use the standalone browser on devices lacking native packages. For other producers and replay use the node API below.

### Optional MLX node

From this checkout, with the development environment installed and the configured MLX weights cached, run the following command.

```sh
.venv/bin/siri start --backend mlx
```

Go to [Live observations](http://127.0.0.1:8420/live) or use the link on the local node home page. **Run pressure example** writes to a fresh, clearly labeled example room. It creates two signals, displays a pressure drop from 42 to 31 kPa, and prompts for a possible explanation. Choose **Reply**, enter “I opened the second valve”, then use **Ask SIRI** to ask for the current pressure. Reload to see the conversation and readings. The server can keep receiving data with the browser closed.

On machines without MLX, `.venv/bin/siri start --backend mock` gives an explicitly simulated summary. For a locally installed Ollama model, select `--backend ollama --model-ref <installed-name>`. Select `--backend openai-compat --model-ref <local-model>` for a compatible local server. HTTP model URLs must point to loopback. Use an entirely local model and runtime. An observation-only session remains possible when the auto backend is unavailable. Streaming availability indicates a configured path. The model loads on demand.

### Use audio and video

In **Audio and video**, choose the optional recognition functions before starting a device. The browser asks for microphone and camera access separately. The microphone can monitor sound levels continuously, and the camera can run alongside that stream. To see the results, point the camera at a clearly printed label and ask what text is visible. For one spoken question, stop continuous microphone capture first, then select **Ask by voice**. The microphone closes when you pause or reach six seconds. The question goes to the existing streaming model with the latest eligible camera and sensor evidence. The typed draft stays intact.

Use **Start microphone** with **Transcribe English speech** for ongoing reports. You can copy a transcript into the composer to review it, ask a question or reply to an alert. Use **Stop** to end a stream. Changing tabs, leaving the page, device loss or permission failure stops the affected capture. A reload requires a new start. The camera preview exists only in the capturing browser. The derived records are visible to other local clients of the room.

Sound-level, brightness and image-change analysis use NumPy and work without recognition packages. On a new Apple Silicon Mac, provision the optional recognizers from the repository root with the following commands. The vision build needs the Swift compiler and macOS Vision. The speech setup downloads and verifies approximately 78 MB of English Whisper Tiny weights. The independently configured MLX answer model must already be installed.

```sh
uv sync --locked --inexact --extra live-audio --extra train-mlx
.venv/bin/python -m siri.live.setup_media --speech --vision
.venv/bin/python -m siri.live.setup_media
.venv/bin/siri start --backend mlx
```

For offline installation, replace `--speech` with `--weights /path/to/ggml-tiny.en.bin`. The pinned SHA-256 and download location are in [setup_media.py](../../src/siri/live/setup_media.py). The setup stores the weights and the compiled helper in `~/.cache/siri/live/`. Capture never downloads weights. Omit `--vision` on other platforms. The voice button appears when speech and a streaming answer path are configured.

### Connect producers

Open [the rig room](http://127.0.0.1:8420/live?room=rig) and run the following commands in separate terminals. The first process converts each line to a numeric observation. A second producer can enter operator notes at any time. Replace the first command's parenthesized producer with a line-buffered device reader. Values are timestamped at local receipt in this mode.

```sh
(printf '42\n'; sleep 2; printf '31\n') |
  .venv/bin/python -m siri.live.feed rig --format value --source pressure --unit kPa
```

```sh
.venv/bin/python -m siri.live.feed rig --format text --source operator
```

Enter one observation per line and use Ctrl-D to finish. For a finite live system test on macOS or Linux, run `.venv/bin/python -m siri.live.feed system --format load --count 10`. This samples the OS one-minute load average once a second. The value may remain unchanged across several reads.

On this Mac, the built-in battery voltage provides a real hardware test. The producer reads only the voltage field and converts millivolts to volts. A machine without this field will send no samples.

```sh
for n in 1 2 3 4; do
  /usr/sbin/ioreg -r -c AppleSmartBattery -d 1 |
    awk '/^ *"Voltage" = [0-9]+$/ {print $3/1000}'
  sleep 1
done | .venv/bin/python -m siri.live.feed battery --format value --source voltage --unit V
```

In [battery](http://127.0.0.1:8420/live?room=battery), ask “What is the current voltage?” while the last reading is fresh. Compare the answer with the displayed value and its evidence ID.

For application integrations use `--format jsonl` or the HTTP or WebSocket API. Each line is one full contract object. A producer that owns a clock or needs retries should supply its own timestamps, session and sequence. Plain value and text feeds create a random session at startup unless `--session` is supplied. Use `--start` to resume the same sequence space. A failed or quarantined record stops the pipe. Persist the original events upstream if retry after a process failure matters.

For audio or video producers use the [media packet contract](SIRI_REAL_TIME_CONTRACT.md#audio-and-video) with `--format media`. This example reads a 16 kHz mono PCM16 WAV file and feeds chunks to the [rig-replay room](http://127.0.0.1:8420/live?room=rig-replay) at roughly the recorded pace. A final fragment shorter than 125 ms is skipped. Use a fresh room for simulated evidence.

```sh
.venv/bin/python - <<'PY' | .venv/bin/python -m siri.live.feed rig-replay --format media
import base64, json, time, uuid, wave
session = uuid.uuid4().hex
with wave.open("sample.wav", "rb") as f:
    if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, 16000):
        raise ValueError("Expected mono PCM16 at 16000 Hz")
    for sequence in range((f.getnframes() + 63999) // 64000):
        chunk = f.readframes(64000)
        if len(chunk) < 4000:
            break
        print(json.dumps(dict(kind="audio", source="wav", session=session, sequence=sequence,
                              sample_rate=16000, pcm16=base64.b64encode(chunk).decode(),
                              transcribe=True)), flush=True)
        time.sleep(len(chunk) / 32000)
PY
```

## Data flow and ownership

```text
local device / stdin / software event / text
        │
        ▼
typed input → validate source order → SQLite transaction → receipt
                      │                      │
                      │                      ├─ snapshot + cursor → viewer
                      │                      ├─ forecast + score → next observation
                      │                      └─ change question → linked operator reply
                      ▼
              separate quarantine

question → freeze room evidence → local generator → incremental text → terminal record
                     │                                         │
                     └───────── journal and live subscribers ──┘
```

| Module | Responsibility |
|---|---|
| [schema.py](../../src/siri/live/schema.py) | Typed envelope, scalar validation, registered units and bounded text or event data |
| [feed.py](../../src/siri/live/feed.py) | CLI producer and bridge from existing `SignalBlock` records |
| [capture.js](../live/capture.js) and [audio-worklet.js](../live/audio-worklet.js) | Explicit device capture, PCM segmentation, frame sampling, preview and device cleanup |
| [media.py](../../src/siri/live/media.py) and [vision.swift](../../src/siri/live/vision.swift) | Local measurements, speech, image labels, OCR and cross-frame analysis |
| [journal.py](../../src/siri/live/journal.py) | Deduplication, event ordering, accepted inputs, derived views, quarantine, question evidence and restart recovery |
| [analysis.py](../../src/siri/live/analysis.py) | Continuity, change detection, related signals, next-reading prediction and error comparison |
| [generation.py](../../src/siri/live/generation.py) | Local provider selection, construction of an evidence-only prompt and native stream parsing |
| [api.py](../../src/siri/live/api.py) | HTTP, WebSocket, live subscribers, backpressure, model worker and response framing |
| [Live console](../live/index.html) | Sensor cards, activity, proactive conversations, notes, token display and reconnection |
| [node/server.py](../../src/siri/node/server.py) and [cli.py](../../src/siri/cli.py) | Mount the live service and share the model and inference lock with the existing local node |

### Evidence and continuity

One room represents a single subject. Assign a unique source to each physical channel. Multiple producers may concurrently write different sources. For every sensor, the current head, append-only input and calculated view are committed together. A receipt is sent after commit. The journal assigns the publication order. A producer timestamp defines when a sample was observed. These clocks can differ.

The existing unit registry and canonical digest function are reused. `--format block` accepts one serialized SIRI `SignalBlock` per line. It checks the original digest when supplied, validates the block through `StreamIngestionStore`, and maps a single scalar to its stream ID, boot, sequence, sample end, unit and a reference to the raw block. A masked, flagged or time-uncertain measurement is treated conservatively. The raw archive stays with the producer. A multi-channel waveform needs an explicit adapter that declares how each feature is produced. Keep the full panel and its lineage intact for the existing episode classifier. This live view has no authority to substitute a partial panel for a validated full-cycle decision.

A source cannot change its unit in place. A late sequence, older sample or attempt to revive a superseded sensor session cannot replace the current head. A gap, reboot, unusable predecessor or reading older than 60 seconds breaks continuity. Missing data remains null. Stale or degraded samples carry no current estimate into the model. The UI shows the last value with its status. When observations resume, start with a new baseline. A report linked to a change remains a claim by the operator. It can inform the next answer without establishing causality.

### Media processing and retention

The [browser adapter](../live/capture.js) uses a muted Web Audio worklet to integrate the native sample stream into 16 kHz mono PCM. It reports one-second sound windows or groups speech until a short pause or four seconds. In voice-question mode it waits for a pause of roughly 600 ms or a six-second limit. One packet may wait behind a submitted audio chunk. If new data replaces a waiting packet, the skipped counter and sequence gap expose the loss. Recognition occurs after a chunk closes. Cold startup can add seconds to the first transcription.

The audio path measures RMS, peak and the strongest non-DC FFT bin with a Hann window. Values are relative to digital full scale with a −100 dBFS floor. Calibrated sound pressure requires a separate physical measurement. A rise of at least 12 dB to at least −45 dBFS prompts for context. The optional CPU Whisper recognizer runs with a fresh decoding context per chunk. Quiet, very short or clipped chunks skip recognition. Words at chunk boundaries can be missed.

The browser samples video at up to two frames per second for motion, or one every 1.5 seconds with recognition enabled. Each RGB frame fits inside 480 × 360. The node compares 16 × 12 regions, subtracting the median brightness change before counting regions that changed by at least 20 grayscale levels. At least 15% changed regions or a 25 percentage-point brightness change triggers a follow-up. The 30-second cooldown applies per continuous source. Camera movement, exposure and shadows can all cause changes. The optional macOS helper receives one frame over stdin and returns up to four tentative scene labels and up to 512 characters of visible text. It can miss small print and misclassify scenes.

At most 32 prior luminance grids are held in memory across rooms. No comparison crosses a sequence gap, reboot, missing grid or incompatible frame shape. Audio and video measurements age out of current model evidence after 12 seconds. The last three speech reports stay in the room's historical context. Next-sample estimates for RMS and brightness use the same hold-versus-trend comparison as scalar sensors, with bounded output. Clipped sound windows suspend forecasting. The estimates concern numeric levels only. The engine does not forecast future words or classify causes of movement.

The video helper, speech decoder and answer generator can run concurrently. Only derived measurements and recognized text enter the language model, which can make mistakes. No actuator, external message, peer sharing or recording is invoked by a recognized phrase. Review sensitive content before enabling recognition because the local journal retains recognized text.

### Continuous response policy

The local change detector runs on each accepted sensor reading, even with no viewer or model. It first looks for a single step of at least 20% relative to the absolute previous nonzero value. For slower changes it can walk backward through contiguous predecessors in the last 32 room records within 30 seconds. It uses the oldest eligible reference in that window. A zero baseline alone cannot establish a relative change. A new prompt is suppressed for 30 seconds per continuous signal after an alert. The prompt may mention one other fresh signal that changed in that interval. It cites the reference cursor and any related signal. The new reading is the record carrying the question.

These defaults demonstrate the interaction. They have no domain-specific calibration. For a field deployment, establish meaningful absolute thresholds around zero, physical ranges, device-specific freshness, false alarms, missed changes and acceptable delay against real labeled data. A pressure change alone cannot distinguish a valve opening from other causes.

### What the engine learns

Every usable reading x issues a next-reading estimate. The baseline holds x. Given a contiguous predecessor p, a second candidate continues the last step to x + (x − p). When the next eligible reading arrives, compare it with the predictions already issued. Only a sample observed later than the prior issue time can score them. The journal records the selected prediction's absolute error, each candidate's cumulative absolute error and the number of paired comparisons.

After three paired outcomes the lower-error candidate is used for the next estimate. Ties favor holding the last reading. The candidates can switch again as later observations contradict an earlier pattern. A continuity break clears their comparison history. This is within-stream predictive feedback. The next reading comes from the same instrument and cannot independently validate the instrument or diagnose a cause. Independent physical outcomes and promotion remain with the [temporal](SIRI_TEMPORAL_STATE_ESTIMATION_AND_FORECAST_VERIFICATION.md) and [outcome-learning](SIRI_LEARNING_FROM_OUTCOMES_V1_1.md) procedures. No weights or release criteria change here.

### Streaming and persistence

- The node opens a private SQLite sidecar on first use, normally `data/siri.db.live.db`. Its parent is the node database directory. The live routes are disabled for non-SQLite database URLs. In-memory databases are for tests. Use a single serving process and one owner per database. There is no room-level authentication between local processes.
- The service accepts loopback clients with local host names and same-origin browser requests. It rejects remote forwarding markers. The public PWA export runs the standalone browser engine. The peer question endpoint never receives room context. Restrict access to the machine and the data directory. Raw records, reports, prompts, answers, and conflicts are retained locally in plaintext. Archive the database with a consistent SQLite backup or after a clean shutdown. New writes pause at the [journal storage limits](../workspace/SENSOR_CAPABILITIES.md#storage-and-placement). Existing evidence is retained.
- A snapshot includes the latest head of each of up to 24 sensors, 50 activity records and 32 conversation entries. A socket replays pages of 64 records from its cursor. Each viewer has a wake-up flag and reads pending records directly from the journal. Delivery can repeat after reconnection. Clients deduplicate by cursor. Socket record writes time out after five seconds. The console redraws sensor activity at most about every 70 ms under load.
- Before generating, freeze the current heads, four recent notes, three software events and three earlier questions in that room. Only the first 512 characters of each historical text go to the model. Prior generated answers stay in the conversation history and are excluded from model evidence. This prevents an earlier answer from masquerading as a current measurement. The answer carries its question ID, cutoff, model, evidence IDs and simulation flag. The UI marks answers with newer sensor readings.
- One live answer may run at a time. A worker thread holds the node's inference lock during model iteration. Sensor analysis and storage use a separate lock. MLX reads installed local files and emits native generation steps. Loopback Ollama and OpenAI-compatible servers use their native streaming protocols with redirects and environment proxies disabled. Each response is capped at 256 requested tokens, 512 fragments and 8,192 characters. Network reads have a 60-second timeout. A slow native call can still occupy the model until it returns.
- The accepted job can finish after the viewer disconnects. Partial deltas are provisional. A provider failure records an interrupted answer with no partial text. A process crash can leave a question with no terminal record. Reconnect, inspect the journal and ask again using a new sequence if needed. The engine never regenerates an old question in the background.

## Local verification · 2026-12-13

The local CLI ran on loopback with an isolated database, offline Qwen2.5-1.5B-Instruct-4bit on MLX and the repository's multi-suite adapter. A repeated pressure question answered 42.0 and 31.0 kPa after the corresponding simulated inputs. An earlier experiment that included the previous answer in the prompt incorrectly repeated 42.0. The regression suite checks the revised evidence boundary.

In a separate concurrent run, the first model fragment arrived around 161 ms after the local request. A new pressure reading triggered a question and a linked text report was committed by 164 ms. The original response finished around 335 ms using its earlier 42 kPa evidence. The room's current state was 31 kPa and survived a server restart. These individual loopback observations do not establish service guarantees.

Four hardware samples from the local battery and one interleaved text note produced an answer of 12.332 V, matching the latest reading. The cold model's first fragment arrived in about 1.10 seconds. Browser verification included the example, a proactive reply, real AI streaming, manual input, reload and a 390-pixel mobile viewport. HTTP provider parsers were tested with fixtures. The physical pump, independent instrument accuracy and continuous high-rate field operation remain unverified.

In a browser test using synthetic Web Audio speech and a changing canvas stream, Whisper transcribed the pressure report and Apple Vision read “PUMP 31”. A separate one-shot voice test asked “What text is visible in the camera?” The local MLX answer was “PUMP 31”. Browser checks covered stopped tracks, simulated permission denial, a hidden page, retained drafts and reload. These tests used controlled inputs. Physical microphone and camera performance still needs the owner's device check.

Run `.venv/bin/python -m pytest tests/test_live_engine.py tests/test_live_media.py tests/test_live_portable.py` for focused checks. Use the full repository suite, Ruff and strict mypy before integrating changes.


### Standalone verification

With Playwright and its three browsers installed, run `node tests/browser/live.cjs`. To exercise the public static app with synthetic data, set `SIRI_PWA=https://pregenie.github.io/siri/`. The tests cover an initially idle device, location and battery channels, absent fields, light changes, permission denial, device cleanup, room isolation, mobile layout, recall, clearing and offline reload in Chromium.

Local trials ran the browser workers against downloaded, verified assets delivered by a test fixture. Chromium, Firefox and WebKit correctly combined synthetic spoken input with the printed card “PUMP 31”. Chromium also ran with the network disabled after setup. The portable desktop recognizer independently read the card. A weak free-form answer from the small browser model prompted the direct evidence path for exact requests. Physical hardware and device-specific permission behavior still need independent qualification.
