# Questions, evidence and personal devices

## Use the local workspace

Run `.venv/bin/siri workspace` from the checkout after installing the locked dependencies. Open the loopback address it prints. Choose **Evidence only** to see calculations and excerpts without a language model. Choose an installed local model for suggestions. The personal workspace works without an account. Guest history is unencrypted and visible to others who use that browser profile.

Use **+ → Attach files** for documents, images and recordings. Each attachment can be up to 2 MiB. Attach up to eight at once. The decoder on this computer runs in a child process. Chat stores extracted text, observations and source identifiers. Keep your originals for checking against the extracted record. Static browser installations support the original text formats. The new binary file processing requires a locally running SIRI workspace or node.

| Input | What to review |
| --- | --- |
| Text, Markdown, CSV, TSV, JSON and logs | Check line numbers, units and whether entries cover the whole period. |
| PDF, Word 97–2003 DOC, DOCX, XLS, XLSX, PPTX and HTML | Look for page, paragraph, slide, sheet and cell references where available. Tables, diagrams, protected files, embedded objects and scans may be incomplete. Spreadsheet results use the values in the file. Recalculate formulas in the original workbook when freshness matters. |
| JPEG, PNG, WebP, HEIC, GIF and TIFF | Check sampled frames, possible visible text and tentative objects. OCR and classification require a compatible local recognition engine. |
| MP4, MOV, AVI, WebM and audio recordings | Inspect time labels, visual changes, levels and speech estimates. The decoder accepts clips up to ten minutes subject to file size, processing time and codec support. It samples frames and can miss short events. Speech requires the local speech pack. |
| Live camera, video and microphone | Grant permission when prompted. Review observations before attaching. Live video samples camera frames and microphone windows for up to one minute. Closing the capture discards it. |

## Try a question through resolution

1. Attach a CSV containing the sample below. Ask “What is the total protein on 2026-12-15?” Inspect the two entries. The file contains 15 g for that date. Its completeness as a daily record is unknown.
2. Choose **Follow up** under the answer. Give the objective, success criterion, constraints, deadline, missing evidence and next investigation. An information question can close after a source check. A change in an outcome needs a measured baseline, target and unit.
3. Use **Add evidence** to link a record or observation. Enter the source URL and publication date when known. The panel highlights missing dates, shared origins, duplicate text and some conflicting measurements. Compare populations, periods and methods yourself before deciding which finding applies.
4. Use **Generate alternatives** with a local model. Enter the options you want to test, including what they require, expected values, costs and trade-offs. **Check prediction** recomputes a file subtotal from separate evidence. Confirm that the test really was independent. SIRI ranks eligible options by evidence, projected distance from the target and cost. You can select an unverified option for a trial.
5. Give each action a method, responsible person, resources and due date. Review **Follow-ups** when a step is due or evidence changes. Reviews run in the open workspace and catch up on return. Optional browser notifications omit the question. A closed browser cannot collect new observations. Devices with temporary readings must explicitly retain them to participate.
6. Use **Log a result** to record changes, obstacles, supporting evidence and the next decision. A missing observation leaves the review pending. Review an improvement against the original target and inspect any prediction error. A result can show that a target was reached while the cause remains unknown.
7. Resolve, suspend or retire the question. Suspending requires a reason and a condition for resuming. Retirement stops reminders. **Save Markdown** exports the plan, evidence, lessons and history to a local file. Check for private information before sharing it.

```csv
date,food,protein (g)
2026-12-15,entry A,6
2026-12-15,entry B,9
```

For a reusable lesson, choose **Check a claim or remember a preference**. Try a claimed file total of 20 g. SIRI recalculates the rows, records why it refuted the total and keeps this lesson scoped to the file and matching phrase. A checked quotation supports only the wording in the record. Open factual claims remain unresolved. Use **Review learning** to correct or forget a lesson. Reuse across chats is opt-in within one workspace. It does not grant permission to share a conversation or train a model. Existing conversations and downloaded copies survive forgetting a lesson.

## Use an external source

External research requires a signed, unlocked node, a verified device connection, both `research.read` and `inputs.send`, and current service approval for the destination. Each search also needs affirmative permission for the displayed query. Local attachments and history are excluded. Public queries themselves may contain sensitive information. Review them before sending.

| Choice | Destination and data |
| --- | --- |
| Web | DuckDuckGo HTML search at `html.duckduckgo.com`. Results are leads. Check the actual publication. |
| Website | The exact supplied public HTTPS address. The importer rejects credentials, redirects, non-public addresses and unsupported responses. |
| Studies | Europe PMC at `www.ebi.ac.uk`. Check original papers, dates and shared identifiers. |
| Food | USDA FoodData Central at `api.nal.usda.gov`. An operator can provide `SIRI_FDC_KEY`. The default demo key has limited capacity. Check units and serving basis. |

Operators use the existing [verified network access](LOCAL_WORKSPACE_AND_NETWORK.md) process for each origin. A research request must stop if either trust decision expires. Check **Research a question** under **+** or **Research options** in a saved plan. Review the returned records before attaching them. You can also attach saved sources and work locally.

## Use several devices under one owner

A person can work locally on each device. For a supported distributed job, one coordinator schedules work across enrolled workers. The owner ID stays the same. Each device needs a unique device ID, a capacity offer and a revocable availability setting. The scheduler rejects an attempt to transfer an existing device ID to a different owner by enrolling it again.

| Example device | Device ID | Role |
| --- | --- | --- |
| First laptop | `desk` | Local chat and an optional worker for eligible tasks |
| Second laptop | `travel` | Independently pausable worker with its own memory limit |
| Server | `host` | Coordinator and, if separately enrolled, a worker |
| Phone | `handheld` | Local sensors and browser client. A supported worker runtime is needed to offer computation. |

Enable contribution controls under **Devices & permissions** on a verified node. Open **Devices & compute** to inspect or withdraw offers. The [worker CLI](../../src/siri/cli.py) uses `--owner-id`, `--device-id`, `--hardware-class`, `--role`, `--coordinator-url` and `--offered-memory-gb`. The coordinator must authorize the session and the enrollment. A device name or a matching owner string alone grants no access. The current CLI does not supply a remote owner's signed enrollment envelope. The programmatic coordinator client accepts a signer. Keep private identity keys under the owner's control.

Different machines can run separate work units. One person's second laptop cannot independently verify that person's server result. The shared pool supports selected evaluation jobs. The four devices do not automatically combine their RAM, synchronize chat history, route private files, or split one private inference among themselves. A private household scheduler would need per-device permissions, a separate private job policy, workload routing, revocation and tests on real devices. Local work does not depend on another person's approval.
