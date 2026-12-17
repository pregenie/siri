# Investigations in Sifris

A question can stay open after an answer. An investigation keeps the objective, rival explanations, test conditions, records, findings and reasons for changing course together. The subject is free text. The method determines what the evidence can establish.

Open **My work → Investigations → New investigation**. Or open a question in **My work**, choose **Investigate**, and start from its existing goal. The original plan and the investigation link back to each other. They have separate review schedules. The investigation stays in the originating chat.

For a quick demonstration, choose **Try a simulation**. Sifris works through a fictional demand series that rises and then reverses. Look under **How the next estimate was calculated** to compare the latest model weights. Open **Evidence and corrections** to see the predictions and errors from earlier steps.

## Choose a method

| Method | Example | What changes the finding |
|---|---|---|
| Compare explanations | Do earlier bird sightings reflect an earlier season or more observers? | Review comparable records, including gaps in reporting. A common original source counts once per position. Opposing records keep the conflict visible. |
| Test two predictions | Which motion model fits the next measured distance? | Register two distinct expectations, an error tolerance and a minimum useful difference. A measurement can fit both predictions or miss both. |
| Measure an improvement | Does a software change reduce response time? Does a simulated design retain more energy? | Compare matched cases in the same units and direction. Keep the target and minimum gain separate. An improvement can leave the target open. |
| Learn from a sequence | Can last week's forecast be improved? | Each estimate is scored on the next outcome before updating the model. Increasing the number of observations from one source does not create independent replication. |
| Check a universal claim | Does a proposed rule always hold under its stated assumptions? | Check the premises. One valid counterexample is decisive. A collection of consistent examples cannot establish a universal proof. |
| Explore a value judgment | How should access and cost be balanced? | Record the priorities behind each decision. A reversal identifies a trade-off. The result cannot establish a fact or a population preference. |
| Choose the next question to test | Does a drop in library visits reflect changed behavior or changed counting? | Register yes or no questions and the chance of Yes under each explanation. Sifris ranks the tests, updates the relative weights after an answer and recommends a remaining question. |

The editable examples also include ideas, observational biology, sociology, politics, ethics, physics and battery design. Use aggregate evidence when working with social or political data. Distinguish selection bias, measurement changes, value judgments and alternative explanations from causal claims.

### A worked example with competing explanations

1. Open **Competing theories**. Review the proposed explanations for the change in library visits.
2. Choose **Register question**. Suppose a particular audit result would occur 55% of the time under declining use and 45% under a counting change.
3. Register a second question about a change in counting equipment. For this example, give it 10% under declining use and 90% under a counting change.
4. Sifris recommends checking the second question first. A Yes would move the two relative weights from 50/50 to 10/90. These are illustrative assumptions. Enter an actual answer only with its evidence, origin and limitations.
5. Check another independent source. If the results are surprising under both explanations, look for a third explanation. Revise the test, record why, and examine new evidence.

The ranking uses expected information gain in bits. It subtracts expected uncertainty conditional on the explanation from the uncertainty of the predicted answer. Updating multiplies the previous odds by the likelihood ratio of the observed answer. The calculation assumes the two alternatives, equal starting odds, the supplied conditional probabilities and conditionally independent observations. These are relative weights within that model. A new origin label cannot establish independence. The calculation does not validate the assumptions. Reported counterexamples, source judgments and assessments of quality also require human review.

## Evidence and timing

- **Add evidence** records a unique case, the underlying origin, a source reference and the outcome. Use the same origin for copies. A matching attachment fingerprint cannot count as a different origin in the same test. Choose **Uncertain** to exclude a case. **Protection failed** pauses the investigation.
- **Find in attached sources** searches the active chat's extracted text, including attachments you explicitly choose before sending. **Watch saved sources** is optional for qualitative methods. It checks a literal phrase in saved files in this chat. Draft attachments are excluded from monitoring. Up to 20 matching records are shown at once. Review or set aside each lead. A text match alone provides no support.
- **Search the web** opens the existing permission-controlled search. It requires an enabled service and the necessary authorization. The investigation never sends an automatic query. Assess the original publication, date, method and independence of returned evidence. Save or select the relevant passage.
- **Schedule and limits** defaults to a daily check and 100 cases. Set a different interval in minutes, an optional deadline and a case limit up to 1,000. The browser checks while open and on return. It coalesces missed reviews. Background browser timers can be delayed. **Record review** saves a conclusion or an outstanding question. A timer alone supplies no evidence.
- **Connect input** is available for observations under the prediction and sequence methods. Choose a matching unit and explicitly approve copying a retained reading. While connected, a separate reading interval replaces the ordinary review interval. It defaults to one minute and must fit within the input's remaining lifetime. The latest new reading within that window is used. A gap, expired or changed input, unavailable reading or loss of retention permission pauses the test. Location, replay and erase-on-stop inputs are excluded. A copied observation remains in this chat after disconnect.
- **Revise test** preserves the old plan, its findings and the protected condition. New results are assessed separately. Keep simulations, historical replays and new observations in separate versions. **Withdraw this record** preserves a correction and its reason. For sequences this excludes dependent later forecasts. Pausing disconnects automatic readings. New evidence can reopen a resolved question. Retirement is permanent.
- **Save Markdown** exports the report. **Save record** exports the detailed JSON record. Both contain private evidence in readable form. The ordinary guest workspace is unencrypted. Removing the chat removes its investigations from this workspace. Track copies you export separately.

## Learn on more than one device

Use **Run a sequence** on a historical replay or simulation. Paste one complete numeric series in chronological order, without a header. The first three values initialize the predictors. Later steps compare a recent mean, a least-squares trend and the last value, using at most eight past measurements. The blend weights favor low absolute error on up to twelve previous tests, with a reference error added as a prior for sparse estimates. The reference repeats the last value. Lower mean absolute error is better. Look for drift and repeat on independent data before relying on a gain.

After the starting values, select **Combine predictions → Save task file**. Agree on the measurement, time cutoff, horizon and permitted data outside the file. On another device choose **My work → Investigations → Answer a forecast task**. Use only earlier permitted observations. The worker fits the same local predictors and returns a numerical forecast and training count. The task identifies the study, version, revision, step, evidence kind, deadline and unit. Neither file needs the original series, question or conversation. Estimates and metadata can still be sensitive.

Review the source before accepting a response. At most eight distinct site labels can contribute to one step. Predictions expire when the step advances or the plan changes. The coordinator calculates errors locally after the outcome arrives. The exchange uses files with self-reported origins. It provides no identity attestation, automatic network dispatch, community verification, settlement, or release of a general AI model.

## Continuing with a local file

A local operator can run an independent copy while a browser is closed. Use Node.js and a trusted **Save record** export from an active investigation without a connected input, a source watch or pending estimates. Keep the original browser study separate. The runner writes to a new directory and never imports changes into the browser.

```sh
node scripts/investigation.cjs Investigation.json observations.jsonl review-01 --watch
```

Omit `--watch` for a single pass. Continuous mode runs at the investigation's review interval while the process is running. Each complete line must be an observation with the exported study ID, current test version and exact evidence kind. For example, a source review could contain the following line.

```json
{"type":"observe","study":"replace-with-exported-id","version":1,"channel":"Source review","key":"report-1","origin":"original survey","source":"Survey table 2","detail":"The sample changed between waves.","quality":"Usable","verdict":"Favors alternative"}
```

For a prediction or series replace `verdict` with `value` and `unit`. Matched comparisons also need `baseline`. Ranked questions require the currently recommended `probe` number and `answer` of `Yes` or `No`. Supply reviewed judgments only. The file cannot request a state change, execute a command or grant device access.

Each complete run writes `Investigation.md` and `Investigation.json`. End every observation with a newline. A partial final line waits. A changed prefix, incompatible record or duplicate case stops processing. To resume use the latest JSON checkpoint, the same append-only input and a new output directory. The cursor and SHA-256 digest protect against accidental changes to earlier bytes. They do not authenticate a source. Input is limited to 16 MiB and each line to 16 KiB.

## Boundaries

The workspace compares evidence, updates bounded statistical models and proposes the next check. It cannot independently establish factual truth, verify source independence, prove a causal relationship or qualify an apparatus. No part of this workflow issues equipment commands. Real-world results and claims about other populations require separate validation. General model training, shared releases, automatic routing across households and site-specific control remain separate from these local investigations.
