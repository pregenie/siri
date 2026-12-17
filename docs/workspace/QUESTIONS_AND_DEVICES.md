# Questions, evidence and personal devices

To carry a question into a series of tests, open its plan and choose **Investigate**. See [Investigations in Sifris](INVESTIGATIONS.md) for testing rival explanations, reviewing evidence and scheduling further checks.

## Use the local workspace

Run `.venv/bin/siri workspace` from the checkout after installing the locked dependencies. Open the loopback address it prints. Choose **Evidence only** to see calculations and excerpts without a language model. Choose an installed local model for suggestions. The personal workspace works without an account. Guest history is unencrypted and visible to others who use that browser profile.

Use the paperclip or **+ → Attach files** for documents, images and recordings. Each attachment can be up to 2 MiB. Attach up to eight at once. The decoder on this computer runs in a child process. Chat stores extracted text, observations and source identifiers. Keep your originals for checking against the extracted record. Static browser installations support the original text formats. The new binary file processing requires a locally running SIRI workspace or node.

| Input | What to review |
| --- | --- |
| Text, Markdown, CSV, TSV, JSON and logs | Check line numbers, units and whether entries cover the whole period. |
| PDF, Word 97–2003 DOC, DOCX, XLS, XLSX, PPTX and HTML | Look for page, paragraph, slide, sheet and cell references where available. Tables, diagrams, protected files, embedded objects and scans may be incomplete. Spreadsheet results use the values in the file. Recalculate formulas in the original workbook when freshness matters. |
| JPEG, PNG, WebP, HEIC, GIF and TIFF | Check sampled frames, possible visible text and tentative objects. OCR and classification require a compatible local recognition engine. |
| MP4, MOV, AVI, WebM and audio recordings | Inspect time labels, visual changes, levels and speech estimates. The decoder accepts clips up to ten minutes subject to file size, processing time and codec support. It samples frames and can miss short events. Speech requires the local speech pack. |
| Live camera, video and microphone | Grant permission when prompted. Review observations before attaching. Live video samples camera frames and microphone windows for up to one minute. Closing the capture discards it. |

### Check local recognition before testing media

Run `.venv/bin/python -m siri.live.setup_media` in the environment that launches SIRI. It reports the speech and vision engines separately. If either is unavailable, follow [the local media setup](../specs/SIRI_REAL_TIME_DESIGN.md#use-audio-and-video). For example, to enable the optional runtimes and use an existing English speech pack, run the following with the actual path to your weights.

```sh
uv sync --locked --inexact --extra live-audio --extra live-vision
.venv/bin/python -m siri.live.setup_media --weights /path/to/ggml-tiny.en.bin
.venv/bin/python -m siri.live.setup_media
```

For vision, use `--vision` on supported Macs or [the portable setup](../specs/SIRI_REAL_TIME_DESIGN.md#desktop-node-on-windows-linux-or-macos) with Tesseract and ONNX. Restart the workspace after installing components. Audio levels can be available when transcription is unavailable.

## Try a question through resolution

1. Attach a CSV containing the sample below. Ask “What is the total protein on 2026-12-15?” Inspect the two entries. The file contains 15 g for that date. Its completeness as a daily record is unknown.
2. Choose **Follow up** under the answer. Confirm or edit the objective and review date, then choose **Add to My work**. You can add success criteria, constraints, measurements, a deadline or missing evidence later. A blank cost limit allows any cost. Zero permits only free options. An information question can close after a source check. A change in an outcome needs a measured baseline, target and unit.
3. Use **Add evidence** to link a record or observation. Enter the source URL and publication date when known. The panel highlights missing dates, shared origins, duplicate text and some conflicting measurements. Compare populations, periods and methods yourself before deciding which finding applies.
4. Use **Generate alternatives** with a local model. Enter the options you want to test, including what they require, expected values, costs and trade-offs. **Check prediction** recomputes a file subtotal from separate evidence. Confirm that the test really was independent. SIRI ranks eligible options by evidence, projected distance from the target and cost. You can select an unverified option for a trial.
5. Give each action a method, responsible person, resources and due date. Review **My work** when a step is due or evidence changes. Reviews run in the open workspace and catch up on return. Optional browser notifications omit the question. A closed browser cannot collect new observations. Devices with temporary readings must explicitly retain them to participate.
6. Use **Log a result** to record changes, obstacles, supporting evidence and the next decision. A missing observation leaves the review pending. Review an improvement against the original target and inspect any prediction error. A result can show that a target was reached while the cause remains unknown.
7. Resolve, suspend or retire the question. Suspending requires a reason and a condition for resuming. Retirement stops reminders. **Save Markdown** exports the plan, evidence, lessons and history to a local file. Check for private information before sharing it.

```csv
date,food,protein (g)
2026-12-15,entry A,6
2026-12-15,entry B,9
```

For a reusable lesson, choose **Remember** on an answer or **Check a claim or remember a preference** in a plan. Choose **File total** to check a sum. Try a claimed file total of 20 g. SIRI recalculates the rows, records why it refuted the total and keeps this lesson scoped to the file and matching phrase. A checked quotation supports only the wording in the record. Open factual claims remain unresolved. Use **Review learning** to correct or forget a lesson. Reuse across chats is opt-in within one workspace. It does not grant permission to share a conversation or train a model. Existing conversations and downloaded copies survive forgetting a lesson.

## Use an external source

External research requires a signed, unlocked node, a verified device connection, both `research.read` and `inputs.send`, and current service approval for the destination. Select **Research**, check the destination, edit the displayed question to remove private details and choose **Approve and search once**. Local attachments and history are excluded. Public queries themselves may contain sensitive information. Review them before sending.

| Choice | Destination and data |
| --- | --- |
| Web | [Wiby](https://wiby.me/json/) searches the web and returns HTTPS links. DuckDuckGo HTML is a separate choice at `html.duckduckgo.com`. [Brave Search](https://api-dashboard.search.brave.com/api-reference/web/search/get) requires an operator key in `SIRI_BRAVE_KEY`. Search snippets are leads. Visit the original to check a claim. |
| Encyclopedia | [MediaWiki search](https://www.mediawiki.org/wiki/API%3ASearch/en) at `en.wikipedia.org` returns matching articles. Check their original references. |
| Website | The exact supplied public HTTPS address. The importer rejects credentials, redirects, non-public addresses and unsupported responses. |
| Studies | Europe PMC at `www.ebi.ac.uk`. Check original papers, dates and shared identifiers. |
| Journals | [Crossref](https://www.crossref.org/documentation/retrieve-metadata/rest-api/tips-for-using-the-crossref-rest-api) at `api.crossref.org`. A DOI and a title identify a publication. SIRI labels metadata without an abstract. |
| Food | [USDA FoodData Central](https://fdc.nal.usda.gov/api-guide/) at `api.nal.usda.gov`. An operator can provide `SIRI_FDC_KEY`. The default demo key has limited capacity. Check the brand, preparation, units and serving basis. A package portion alone does not tell you what quantity the nutrient values describe. |

Operators use the existing [verified network access](LOCAL_WORKSPACE_AND_NETWORK.md) process for each origin. A research request must stop if either trust decision expires. Check **Research a question** under **+** or **Research options** in a saved plan. Review the returned records before attaching them. You can also attach saved sources and work locally.

## Use several devices under one owner

You can use both laptops, your server and your phone under one SIRI ID. Each has its own key and permission. A server can run the coordinator and offer its own compute through a separate worker. You can use your devices without asking another owner to verify a private result. Community validation is separate.

| Device | One possible use |
| --- | --- |
| Phone | Ask a question, inspect results or offer small calculations while the browser is visible. |
| First laptop | Answer questions with an installed local model. |
| Second laptop | Offer another model, word counts, statistics or selected custom tasks. Withdraw before travelling. |
| Server | Coordinate the device list and queue. Optionally run a model or other installed tasks. |

### Set up the private coordinator

1. Choose a host you control. Use the same qualified ledger as your local node through `SIRI_DATABASE_URL`. Use a TLS certificate trusted by the participating devices. Replace the example origin, address and certificate paths below with yours. The command defaults to loopback until you supply a bind address.
2. Open that HTTPS origin on each browser. Under **My SIRI ID**, create or unlock the owner's profile. Under **Devices & permissions**, allow private tasks on this device. Network access requires an active [verified workspace connection](LOCAL_WORKSPACE_AND_NETWORK.md#system-sessions) for the ledger and each device's public key. Pending devices can display the details the operator needs.
3. On the owner device, open **My devices → Add device → Invite a device**. Check that the displayed grants are appropriate, with **Also allow this device to send and receive my private tasks** checked. On the other device, choose **My devices → Add device → Open an invitation**. Return the signed response and compare the displayed code with the owner before approval. Import the approval on that device. Each invitation lasts five minutes. The paired grant lasts one day. The owner can revoke it earlier. Keep each passphrase and private key on its own device.
4. After adding more devices, open **My devices → Export signed device list** on the owner device. Send that list privately to earlier devices. On each, choose **Refresh device list from file**. This checks the device's own passphrase and that the signed list extends its existing history. Revoked devices cannot use an old list after the coordinator receives the change.

```sh
.venv/bin/siri personal-node --origin https://siri.example.org:8443 \
  --host 192.168.1.20 --cert /path/to/chain.pem --key /path/to/key.pem
```

The dedicated HTTPS workspace serves the browser, ledger status and signed personal operations. Run `siri start` on the local computer for document extraction or approved external research. The public browser site and community relay cannot act as this private coordinator.

### Offer a worker and use it

In **My devices**, choose **Start private worker** for word counts and numeric summaries. To accept chat, also select the model checkbox on a browser with a supported local engine. Hiding or locking the worker stops the offer. When the browser exposes charging status, **Only while charging** withdraws this offer on unplug. Restart it explicitly when you reconnect power. On the sending browser, open the same panel and choose **Use my devices for this chat**. With **Auto** selected, each eligible question goes to one available chat worker. Try a follow-up and inspect the device fingerprint on the response. Starting a fresh chat keeps routing off there.

For a calculation, expand **Advanced → Send a specific task**, select **statistics**, enter `[131,176,293]` and choose **Send encrypted task**. Expect a sum of 600 and a mean of 200. Withdraw one laptop and refresh availability. Other workers remain eligible. A calculator can accept a second job while a separate computer works on a question.

For a laptop or server without a browser, use a separate vault for each device. The CLI owner can issue `siri device invite-private` and approve with `siri device approve`. The ordinary invitation omits private compute. On the receiving machine, use the commands below. Exchange the response, approval and signed device list as above. Configure the worker's [node session and destination trust](LOCAL_WORKSPACE_AND_NETWORK.md#system-sessions) for the exact HTTPS origin. The worker prompts for the device passphrase.

```sh
.venv/bin/siri device respond --file siri-invite.json --out response.json
.venv/bin/siri device finish --file siri-grant.json
.venv/bin/siri personal-worker --coordinator https://siri.example.org:8443 \
  --approvals siri-device-list.json --basic --chat
```

Omit `--chat` on a machine without an installed model. Omit `--approvals` if the device already holds the current list. Use `--once` to stop after one task. By default the worker ends before its 15-minute session expires. With `--continuous` it requests new signed sessions while device and destination approvals remain valid. Ctrl+C stops the worker. Do not repeat a custom task without checking its outcome if the connection was interrupted.

To offer a custom calculation, install a trusted Python package that registers a callable in the `siri.private_tasks` entry point group. Enable that name with `--task NAME`. It receives one decoded JSON value and returns a JSON value. Only the installed, explicitly selected code runs. A task cannot upload executable code. Handlers run with the worker process's privileges, so review them and use a restricted account. Stopping a worker cancels unfinished work. A completed reply stays encrypted for the requester until collection or expiry. Revoking the worker's grant blocks collection once the coordinator has the updated list. These controls cannot undo work a handler already performed.

### What travels and what stays local

- The sending device checks the signed worker offer, selects an available worker with a low assignment count and encrypts the input to that worker. A worker handles one job at a time. Different devices can run separate jobs at once. An expired offer disappears after about 30 seconds without a heartbeat. Requests expire within five minutes. Jobs are limited to about 256 KiB per encrypted message.
- The selected worker can read the question, selected evidence excerpts and up to four eligible recent exchanges. Disable chat memory to omit the history. Original attachments and unrelated chats stay on the sender. The coordinator can see signed device approvals, task type, timing, size and routing metadata. Trust the host that supplies your browser code and each participating worker. The protocol signs the offers and encrypted messages with device keys, derives session keys with P-256 ECDH and HKDF, and authenticates the encrypted data with AES-GCM.
- Withdrawal removes the offer and cancels unfinished tasks for that device. A disconnected worker can be replaced for a chat, word count or numeric summary. Custom work requires explicit review before retry. This system schedules separate jobs. It cannot combine RAM or split an individual model across the machines.
- For community work use **Devices & compute** and the contribution controls. Community assignments, rewards and independent checks stay separate. Another device belonging to the same owner cannot supply a second independent vote.
