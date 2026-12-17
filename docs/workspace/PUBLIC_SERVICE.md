# Sifris Local and Sifris Public

[Download and install](INSTALLATION.md) · [Local setup](README.md) · [Principles](../../CHARTER.md#permanent-commitments-to-participants) · [Private devices](QUESTIONS_AND_DEVICES.md) · [Member credits](../guides/COMMUNITY_CREDITS.md)

Sifris Local runs free on equipment you control. Sifris Public lets someone with a phone or a small computer use models running elsewhere. Contributing equipment, evidence or money to the community is voluntary. A paid answer buys processing. It gives the provider no right to train on the conversation.

## Use the free online preview

When [AI We Own](https://pregenie.github.io/siri/) shows **Free preview**, choose **Use Sifris Online** and **Create an account**. Save your passphrase somewhere safe. It cannot be recovered. Type a short question and send it. Sifris runs Qwen2.5 1.5B Instruct on the host. You can edit any suggested conversation context before sending it. Check important answers independently.

The preview allows up to 20 answers per account each UTC day, subject to 500 answers across the service. It accepts up to 500 accounts and processes one request at a time. Failed answers restore capacity. The question and approved context together can use 3,200 UTF-8 bytes. Responses are limited to 256 tokens. These are initial operating limits.

Saved chats are encrypted in this browser. Under **Account and history**, open **History and portability** to make an optional encrypted backup, restore it on another device or transfer a chat to Local. The server processes submitted text in memory. It records account keys, usage, task category and receipts. Keep an independent export of important work.

Preview accounts have no spending, research, contribution, training or device-sharing privileges. The trial and operator-managed plans described below are separate. See the [deployment and recovery instructions](../../deploy/public/README.md).

## Try the metered service on this computer

From a configured checkout with the [installed models](MODEL_SELECTION.md), run the following commands. Set the distribution directory only when the staged first-party downloads have been prepared as described in [installation](INSTALLATION.md).

```sh
if [ -d artifacts/distribution/core ]; then export SIRI_PUBLIC_DOWNLOADS="$PWD/artifacts/distribution"; fi
.venv/bin/python -m siri.hosted configs/public-trial.json serve
```

1. Open [the front page](http://127.0.0.1:18724/). **Open Sifris Local** opens the free browser workspace. Under **Download Sifris Free**, choose **Already have Sifris Desktop?** to reach the separately running [desktop workspace](http://127.0.0.1:8421/).
2. Choose [Sifris Public](http://127.0.0.1:18724/public.html) and **Create an account**. Use a unique passphrase of at least 12 characters and keep it somewhere safe. This account has no passphrase recovery.
3. Set **Maximum per answer** to **3** and **Save choices**. Try “What is 7 times 8?” Review the destination and price and press **Send**. Open the model picker for the receipt, to change models, or to set the limit back to zero.
4. Try **Follow up** to track an objective and a later measurement. **Correct** and **Remember** affect personal work. **Contribute** opens a separate, blank form. Submit only the evidence you want others to review.
5. Under **History and portability**, back up an encrypted copy if wanted. Sign in in another browser and restore it. To move just one chat, use **Library → Move a conversation**, export with a new transfer passphrase and import into the other workspace.

The [trial configuration](../../configs/public-trial.json) binds to loopback and uses separate state under `artifacts/public-trial`. Every trial account starts with 1,000 simulated units. The two pinned MLX snapshots cost one and three trial units per successful answer. Missing or incompatible models disappear from the list. The server does not download them. The 3B entry is for local evaluation. Review rights separately before offering any model commercially. The trial cannot use external providers, buy credit, earn real rewards, run experiments or publish a release. Stop the process with Control-C.

## Where information goes

| Action | Processing and retention |
| --- | --- |
| Local guest | Browser or local workspace. No Public login or service balance needed. Live sensors stay on the device. |
| Public account | The browser creates a signing key, encrypts it locally and sends the encrypted key and public identity. A challenge proves possession. Each signed request covers the origin, path, query, body, session and a fresh nonce. Sessions last one hour. Public accounts do not confer authority over a private node or savings. |
| Price request | The Public host sees the question and approved context before quoting. Edit or remove suggested evidence, readings and prior turns first. With no context, pressing Send requests the price directly. Canceling a quote costs nothing. |
| Approved answer | The selected model receives the approved text and any matching published lessons. The host records the order, model, task category, charge, timing and a keyed request digest. It does not keep prompts or answers in the order ledger. A paid receipt establishes delivery by the service, not factual correctness. |
| Files and research | Browser-readable records stay local until included in a request. Server extraction of supported binary files requires upload approval. A separate research request submits the approved query through a configured, authorized service. See [formats and limits](QUESTIONS_AND_DEVICES.md). |
| History | Encrypted browser storage is separate from Local. Account backup replaces a snapshot only after confirmation and a revision check. Restore adds chats. Account deletion of the snapshot leaves device copies intact. Markdown and JSON exports are readable. Encrypted one-chat transfer imports prior material as records, without active sensors, credentials or permissions. |
| Community | Only separately entered evidence goes to reviewers. You may withdraw a pending contribution. Released artifacts can be copied by recipients. Rolling back cannot recall copies already received. A community model requires explicit selection and per-request consent. Its operator can see approved content. |

Keep the host under trusted administration. Processing requires plaintext at the selected destination. Encryption of saved history does not hide a request from the processing host. Provider retention and rights need independent review before enabling the destination.

## Configure an actual service

The static site serves the introduction, Local and a service availability page. It cannot run the account or inference APIs. The Python service serves the same introduction at `/`, Local at `/app.html`, the real account interface at `/public.html` and signed APIs under `/api/public/`. After a real host is qualified, point links on any separate static site to that exact HTTPS sign-in URL.

Use a dedicated origin, a new private state directory, one serving process and a TLS reverse proxy. Preserve the original Host, Origin and request length. Keep the process on loopback behind the proxy. Set per-client limits at the edge, exclude request bodies and credentials from logs and restrict administrative commands to the operator. The service uses SQLite transactions and an in-process quote signing key. Restarting invalidates open quotes. Back up the database, release files and governing ledger together. Test restoration separately.

The following is an illustrative configuration for an operator-run inference server on the same machine. Replace the model name, revision, license and price with independently checked values. Use a private file outside the checkout.

```json
{
  "origin": "https://siri.example.org",
  "directory": "/var/lib/siri-public",
  "trial": false,
  "max_parallel": 2,
  "models": [{
    "name": "general",
    "label": "General",
    "engine": "compatible",
    "kind": "hosted",
    "origin": "http://127.0.0.1:8080",
    "model": "exact-served-model-id",
    "revision": "operator-pinned-revision",
    "license": "replace-with-reviewed-terms",
    "price": 2,
    "output_tokens": 512
  }]
}
```

```sh
.venv/bin/python -m siri.hosted /etc/siri/public.json serve --port 8450
```

- Set `SIRI_DATABASE_URL` for the qualified release and settlement ledger. Set `SIRI_NETWORK_TRUST_DB` for network admission. Admit the account using the `workspace` channel, exact service origin and public key from **Account and privacy**. An account awaiting approval can sign in but cannot use paid inference. A Public signing key and a ledger member identity require separate verification.
- Follow [verified network setup](LOCAL_WORKSPACE_AND_NETWORK.md) for each outgoing origin. `SIRI_NETWORK_SESSIONS` names an owner-only file of expiring sessions. External services require the `service` channel and a verified credential fingerprint. Provider tokens are separate environment variables with names beginning `SIRI_PROVIDER_`, referenced by `key_env`.
- Set `files` and `research` individually after testing the decoding environment and research credentials. Keep optional services off until needed. Use a distinct sandbox for untrusted media. Provide inference capacity and monitor it independently.
- The [settings schema](../../src/siri/hosted/store.py) rejects unknown fields. `installed` uses an existing model and exact snapshot or digest. `compatible` uses the [chat completions interface](https://platform.openai.com/docs/api-reference/chat/create). `ollama` uses the [Ollama chat interface](https://docs.ollama.com/api/chat). Pin the remote model at the endpoint. A matching response model ID alone cannot attest to the weights behind an external API.
- Use `hosted` only for trusted operator infrastructure. Automatic choice ranks eligible hosted models by task score, then lower price, within the balance and cap. Optional `scores` are integers from 0 to 100 by task. Record how they were measured. `commercial`, `community`, `personal` and `experimental` all require explicit selection. Use `experimenters` to authorize specific account keys for isolated experiments. No experimental variant is enabled by default.
- For each separately provisioned personal or community endpoint set `owner` to the owner's public key. Owners can offer for one hour or withdraw from **Earn with Sifris → Devices and permissions**. Personal resources are visible only to their owner. Withdrawal blocks new assignments, including outstanding quotes. The host neither installs software on devices nor silently spreads private work across them.

## Spending and contributor rewards

Production prices use integer thousandths of a US dollar. A price of 2 means $0.002 per successful answer. No tariff is established by this example. Quotes expire after 120 seconds and cover one combination of account, content, model configuration and active releases. Confirmation checks price, approval, cap and availability again. Failure reverses the debit. A browser disconnect can happen after a successful delivery. Check receipts before retrying. There is no automatic paid retry or provider substitution.

**Card funding.** Leave `checkout_cents` at zero to disable checkout. To test, use a separate environment, an approved Stripe origin, the fixed package amount in cents, `SIRI_STRIPE_KEY` and `SIRI_STRIPE_WEBHOOK`. Register `/api/public/stripe` for `checkout.session.completed`. The service checks signature, recency, payment mode, currency, amount, session ID and internal reference and credits the account once. Returning from checkout never increases the balance. See [Stripe fulfillment guidance](https://docs.stripe.com/checkout/fulfillment). Before live activation, verify the hosted flow, reconcile provider records, establish dispute and refund handling and review actual costs. Automated handling of card refunds and chargebacks is outside this implementation.

**Community credits.** Keep prepaid usage and Sifris savings separate. Configure `treasury` and `units_per_credit` only after agreeing a conversion policy. The user makes an independently authorized savings transfer with the exact note shown under **Balance and receipts** and submits its settled entry ID. The service checks the recipient, account, origin, evidence, exact conversion and one-time use.

**Enrollment.** Under **Earn with Sifris** a member can request computing work, review work or both. The service stores the account key and choice for 30 days. The operator can see requests with `review`. Members can withdraw at any time. Requests grant no device authority or right to funds. Confirm ownership and terms independently, enroll each endpoint and link the verified member before offering paid work.

**Payment for verified work.** Map the contributor's Public key to the verified ledger member in `members`. Use a funded order with acceptance criteria agreed in advance. Successful delivery on a community model to someone else, or an accepted proposal, creates a work record. An inference record binds the SHA-256 of canonical JSON containing `order` and `answer`. A knowledge record binds the release bundle hash. Use `review` to identify the work, then `recognize WORK_ID ORDER_ID ACCEPTANCE.json` with the signed delivery and independent acceptance. The service checks the named contributor, delivery digest, ledger evidence and prior settlement. A work record alone pays nothing. No automatic cash conversion is offered.

## How learning reaches another installation

A correction can establish that a claim was false. It can also remain unresolved. Private memory, proposed evidence, reviewed findings, candidate weights and accepted releases have different authority.

| When | What runs | What changes |
| --- | --- | --- |
| Each answer | Retrieve up to four matching lessons from active releases. Label refuted claims and return source references. | No automatic training or change to the model. Matching currently uses case-insensitive phrases. |
| At startup and every minute | Queue submissions for review, expire unaccepted text after `feedback_days` (default 30), refund interrupted orders after 15 minutes, and hold models after five consecutive unsuccessful requests in the previous hour. | Review the cause before `resume MODEL_ID`. |
| Every 24 hours | Count failures by model and task over the preceding day. | Operators can prioritize recurring failures without retaining the original prompts. |
| On an authorized worker schedule | Check for new signed evidence, elapsed interval, sufficient examples, active permission and no running answers before starting a candidate experiment. | A result can be inconclusive, rejected or queued for human review. |
| On independent approval | Verify the candidate, protected test contract, evaluation, reproduction, artifact digests, consent and local decision. | The active version changes only for the accepting installation. |

All operator commands below use `.venv/bin/python -m siri.hosted CONFIG COMMAND`. Run them on the host concerned. **review** displays submitted evidence in plaintext. Restrict access to the terminal and its logs.

1. Use `review` to inspect proposals and priorities. Check sources and permission, remove personal details and record evidence for and against the claim. Require independent reproduction. Do not interpret repeated statements as corroboration.
2. Build the candidate using [Sifris's release process](../guides/FIELD_QUALIFICATION.md). Include a signed-tree member `release.json` with `track`, `version`, `license`, `redistributable`, optional `scores`, and `lessons`. Each lesson has `match`, `finding`, `source` and a boolean `refuted`. For contributed findings include the service's exact `proposal_origin` and opaque `proposals` IDs. The originating service checks they are still eligible at publication. Never put accounts, raw proposals, private chats or secrets in the package.
3. For MLX weights, put `adapter_config.json`, `adapter_manifest.json` and `adapters.safetensors` under `adapter/` in the candidate. Pin `base` to the installed snapshot revision, and `deployment` to the model ID. The catalog entry must select that track, base and model, and use the release version for `revision`. Other providers must load the matching deployment separately.
4. Pin the five distinct signers and the independent local decision maker by ID and public key in `reviewers`. The verifier and reproducer must both show improved accuracy, no worse calibration, no protected regression, zero fabrications and no failed mandatory tests. Signed identities alone cannot establish real-world independence. Retain the governing trust checks.
5. Use `publish BUNDLE.json CANDIDATE_DIR --approval DECISION.json` at the source. On another installation, download the ZIP through **Learning and releases**, run `receive PACKAGE.zip` to verify and import the evidence, then `receive PACKAGE.zip --approval LOCAL_DECISION.json` once that installation approves it. A reproduced candidate can await review without serving answers. A release already promoted by that installation's governing controller can reuse that approval.
6. To use accepted lessons locally, set `SIRI_ACCEPTED_LIBRARY` to the receiving configuration path before launching the desktop workspace. For a matching MLX model, also set `SIRI_ACCEPTED_ADAPTER_TRACK` to the approved track and pin the matching model. Incompatible weights fail closed. Use `rollback TRACK ROLLBACK.json` to return that installation to the prior baseline. Verify the restored model and sources. Other installations retain their own authority.

For a decision file, an independent reviewer signs the following payload using `Ed25519KeyPair.sign_payload` on their own system and supplies the resulting `SignedEnvelope` JSON. Replace every placeholder. Set `expires` to a future Unix time no more than 24 hours ahead. Use `rollback` in place of `promote` for a rollback. No private reviewer key belongs in the web service.

```json
{
  "purpose": "siri.public.decision.v1",
  "action": "promote",
  "origin": "https://siri.example.org",
  "track": "learning",
  "bundle": "exact-bundle-sha256",
  "reason": "Explain what was independently verified",
  "expires": 0
}
```

### Authorize candidate experiments separately

Use `training-data NEW_FILE.jsonl` to inspect the examples derived from active lessons. This export excludes pending proposals, accounts and conversations. Provision a separate authorized MLX worker with the model already installed and the parent registered in the Sifris repository. Invoke `experiment PLAN.json` periodically with the host scheduler. The web server itself schedules the audit only. An illustrative plan with expired permission follows.

```json
{
  "parent": "registered-parent-id",
  "model": "installed-model-reference",
  "protocol": "/etc/siri/reviewed-protocol.yaml",
  "minimum_examples": 12,
  "interval_hours": 24,
  "until": 0
}
```

Set `until` to the authorized cutoff in Unix seconds. The worker skips unchanged completed inputs. A training run also requires `recipe` and `recipe_sha256` for a reviewed configuration targeting that parent. Only a qualified candidate with a prepared dataset reaches this step. Keep capacity, leakage and protected tests in place. Run with separate compute limits. A stopped experiment should be investigated before clearing its lease. There is no automatic promotion.

## Acceptance checks

```sh
.venv/bin/python -m pytest tests/test_hosted.py
PYTHON=.venv/bin/python node tests/browser/public.cjs
node tests/browser/live.cjs
.venv/bin/python scripts/check_workspace.py --script journeys
.venv/bin/python scripts/check_workspace.py --script browser
```

The browser checks require Playwright with Chromium, Firefox and WebKit. The Public test uses a synthetic loopback provider. On a Mac with the matching Qwen snapshot and the existing multi-suite adapter, set `SIRI_TEST_PUBLIC_MLX=1` for the hosted Python tests to also load real weights on both paths. The signing authorities, payments and member ledger in those tests are isolated fixtures.

Before opening paid access, verify the production origin, provider contracts, account admission, privacy and retention, capacity and price limits, recovery from interrupted orders, real provider test checkout, independent review and settlement with separate owners, scheduled candidate generation, local acceptance and rollback. Keep paid access disabled until those checks are complete.
