# Sifris personal workspace

Open **My work → Investigations** to compare explanations, check a theory, weigh priorities or learn from new outcomes. The [investigations guide](INVESTIGATIONS.md) covers the seven methods, examples, scheduling and exchanging forecasts across devices.

See [Sifris Local and Sifris Public](PUBLIC_SERVICE.md) to try hosted models on this computer, set spending limits, transfer work, review contributions and exchange approved releases.

See [Questions, evidence and personal devices](QUESTIONS_AND_DEVICES.md) for attachments, research permissions, follow-ups and working across several machines. The [implementation review](IMPLEMENTATION_REVIEW_2026-12-16.md) maps all 49 requirements to the checks and remaining limits.

Use **Messages** on a verified node for private one-to-one conversations. The microphone in Messages and Chat turns speech into an editable draft on this device. See [Private messages and dictation](MESSAGES.md) for contact approval, speech files, offline delivery and operator setup.

Open **Monitor → Sensor settings, checks and forecasts → Sensor capabilities** to choose analysis and history limits. Use **Label event** on a retained reading or **Models and storage** to manage optional browser packs. See [Sensor capabilities and human reports](SENSOR_CAPABILITIES.md) for examples, privacy, cleanup and site checks.

See [Local workspace and verified network access](LOCAL_WORKSPACE_AND_NETWORK.md) for the December 14 UI update, operator setup and current verification boundaries.

Ask “What does Sifris stand for?” in a new chat, or open **Settings → Sifris guide** to search the offline handbook. See [Teach the installed AI about Sifris](PLATFORM_GUIDE.md) for sources, private status, training, qualification and corrections.

## Start with the AI on your computer

On macOS, double-click [Open_SIRI.command](../../scripts/Open_SIRI.command) in a configured checkout. It reuses the current environment and opens [local Sifris](http://127.0.0.1:8421/). Keep its terminal open during use. On any supported desktop, run these commands from the project root. Use `siri` directly if you have activated your environment.

```sh
.venv/bin/siri workspace --inspect
.venv/bin/siri workspace
```

For a fresh checkout, `uv sync --locked` installs the core environment. On Apple silicon use `uv sync --locked --extra train-mlx` for MLX support. An existing Sifris environment with `mlx-lm` needs no reinstall. Start Ollama if you want to use its local models. Stop the workspace with Control-C. A previous static preview on the same port must be stopped first. Reload once if an older offline copy opens. Chat histories stay with the browser profile and origin that created them.

**How Sifris chooses.** The local workspace checks the MLX community cache in the Hugging Face hub and the configured loopback Ollama service. It checks supported chat architectures, tokenizer metadata, tensor file lengths and matching Sifris adapter metadata for MLX. For Ollama it checks installed tags and local completion support. These checks establish compatibility. They cannot authenticate the source. Only use trusted local models. No model weights load until a question needs them.

Sifris checks capacity first. Open the model picker and choose **Compare models** to run fixed questions locally. Auto selects a model for the task using measured accuracy, Sifris knowledge, evidence reliability and resource efficiency. Without results it uses Qwen 1.5B when available and otherwise the lowest estimated memory. See [model selection](MODEL_SELECTION.md) for the scoring details. Choose a specific model in the picker, or pin its exact ID with `--model` when launching. Unavailable pinned models fail closed.

The planner uses the smaller of 75% of physical memory and available memory minus a reserve of 8% of physical memory or 1 GiB, whichever reserve is larger. A new install needs 25% storage headroom beyond its estimated size and leaves 2 GiB free on the model volume. `--max-ram` caps estimated engine memory and `--max-disk` caps space for new models, both in GiB. Setting `--max-disk 0` still allows reuse. These checks apply when selecting a model. They do not enforce an operating system quota. CPU core count, Apple silicon and available NVIDIA memory influence optional Qwen2.5 suggestions between 0.5B and 14B.

**Optional upgrades.** The personal workspace displays local inventory and capacity. Import a verified browser pack from local files or install approved weights on the host. The CLI command `siri workspace --install TAG` requires a verified system session for the registry. The signed-out desktop page cannot request a download.

**Browser-only use.** The public page cannot read desktop model folders. **Use AI installed on this computer** opens the local workspace in a separate tab from the model picker, with no question or account data in the link. Browser chat can reuse an already available browser AI or a verified offline pack. When neither is present it offers an optional compact pack and checks reported browser memory and storage before installation. Browsers can withhold those estimates. For a purely static preview use `python3 -m http.server 8422 --bind 127.0.0.1 --directory docs`.

## Try the workspace

Start in Chat. Type a question or describe a result you want to create or improve. The shortcuts are optional. **Settings** contains the command line, the guide, learning controls, credits and the marketplace. On phones, open the sidebar for **My devices** and **Settings**. The layers icon opens **My work** even when the sidebar is closed.

Choose **Sensors** beside your message or open **Monitor → Add sensor** for [device checks, permissions and live previews](LOCAL_WORKSPACE_AND_NETWORK.md#what-your-device-can-use). A sensor check uses one reading without adding it to your history.

1. Start with **Settings → Try the pump example**. Open the numbered source behind the change in pressure. Replay data is labeled and never submitted as a live reading.
2. Start **New chat**. In **Monitor → Add sensor → External instrument**, enter a flow measurement of 7.8 L/min with a site and instrument. Ask about the flow. Enter 8.9 and reopen the earlier source. It should still show 7.8. **Stop all** releases capture. Retention follows the selected policy.
3. Use the paperclip to attach a text file. Choose **Sources** to inspect the original excerpts and **Verify** to check supported subtotals. Choose **Save** to keep a report in **Library** or download Markdown directly. Guest chats are unencrypted. **My Sifris ID** opens a separate encrypted workspace. Export a recovery kit and a separate history archive before relying on local storage.
4. Ask a question in a new chat. A fresh desktop request contains the model ID and question. Follow-ups can include up to four matching local exchanges and 4,000 characters of selected evidence. Use **Monitor → Analyze** for a local summary. Choose **Ask about readings** to review a snapshot before including it in an analysis. Use **Chat memory** to disable history or start fresh. A verified node receives only an explicitly sent question.
5. **Settings → Marketplace** supports private service and order drafts. A draft can be compared with a refreshed listing when the issuing ledger is reachable. Reopening a draft never submits a transaction.
6. Choose **Follow up → Add to My work** to return to a question. Edit the suggested review date if needed. Select **Remember** to review a lesson without scheduling any work. Select **Correct** to propose a change for review.
7. Use **Investigate** or **Research** to check an outside source. A verified local node with the required permissions offers a one-time approval. Guests can attach saved sources.

See the [desktop and phone walkthrough](WORKSPACE_USABILITY.md) for a short first-use test.

## Backend integration

The [public site](https://pregenie.github.io/siri/) starts at `docs/index.html`. Its [browser workspace](https://pregenie.github.io/siri/app.html) stays on the same origin to keep existing browser history and model storage available. Browser and desktop workspaces retain separate histories. The public page never probes the computer or reads chats. Its local link opens the running desktop service on request. Installed browser shortcuts open the workspace directly.

The installed node, relay and standalone export share `docs/app.html`, `docs/live/workspace.js`, `workspace-auth.js` and `workspace.css`. The old shell remains at `/classic.html`. The signed workspace API is loopback-only. Paired device access requires independent verification and the right scopes. The standalone version provides local tools. It cannot read a node wallet or perform a checkout.

| Surface | Contract |
|---|---|
| Local hardware | The desktop alone serves `GET /api/desktop/sensors` with the workspace header. It returns passive category hints. Browser checks still apply. |
| Local AI | Only `siri workspace` serves `GET /api/desktop/engines`, `GET /api/desktop/guide`, `POST /api/desktop/compare`, `POST /api/desktop/answer` and `POST /api/desktop/install`. The server binds to 127.0.0.1 and checks host, origin and forwarding headers. Writes require JSON and `X-SIRI-Workspace: 1`. There is no relay, enrollment or checkout in this process. |
| Access | `GET /api/v2/status` identifies the ledger. `POST /api/v2/command` requires a same-origin JSON request with `X-SIRI-Workspace: 1` and the device proof. The signed command binds owner, current authority head, audience, session, nonce, expiry, operation and arguments. Resource access also requires current independent connection evidence. See `src/siri/node/network.py` and `src/siri/identity/service.py`. |
| Device | `src/siri/identity/records.py`, `vault.py` and `pairing.py` implement grants, encrypted kits and invitation exchange. Membership requires proof from the pinned key and owner consent. Local admin access alone cannot select a member wallet. |
| Observations | `capture`, `panel` and `coverage` use `src/siri/observations/registry.py`. Local collection and permission to submit are separate. Node question routing requires an unlocked grant and a configured local backend. A coverage report is insufficient to infer a fault or train a model. |
| Contributions | `resources`, `limits` and `withdraw-device` use the existing pool scheduler for already enrolled computers belonging to the verified owner. Offering a device cannot itself create paid work. |
| Accounts | `statement` in `src/siri/exchange/statements.py` uses ledger-specific snapshots, exact quantities, filters and export. A pending claim is excluded from the available balance. The browser and terminal use the same command service. |
| Exchange | Discovery requires the signed `market` command and current verification. Signed requests cover publishing, offers, confirmation, stock, delivery and receipts. Checkout defaults off. Only the isolated acceptance harness enables fixture purchases. |
| Discovery | `siri market origin-init --out PATH` creates a private operator key file. `SIRI_INVENTORY_KEY` names that file. `SIRI_CATALOG_TRUST` names a JSON object mapping ledger IDs to independently verified inventory public keys. Export and import signed files through the UI or `siri market sync --file PATH`. |
| Terminal | Run `siri identity --help`, `siri device --help`, `siri sensors --help`, `siri credits --help`, `siri market --help` or `siri shell --help`. Browser CLI view is scoped to the chat. It cannot execute OS commands. |

The compatibility change matters to existing clients. Unscoped legacy account, catalog, negotiation, recovery and exchange calls are denied by default. Compatibility tests use explicit in-process fixtures. Review integrations before rollout. No existing member is silently claimed or issued a new signing key.

## Validation

[Original 32 scenarios](../../tests/workspace/acceptance.json) are unchanged. Local means the reported behavior was checked in isolation. Partial means some required evidence is still outstanding. Field means a physical demonstration is required. These labels describe evidence on this Mac. They do not certify a production release.

| Report | Local | Partial | Field |
|---|---|---|---|
| [M0 · Baseline and recovery](M0.md) | 2 | 0 | 0 |
| [M1 · Independent identity](M1.md) | 5 | 3 | 0 |
| [M2 · Inputs and statements](M2.md) | 3 | 4 | 1 |
| [M3 · Local exchange](M3.md) | 8 | 1 | 0 |
| [M4 · Federated discovery](M4.md) | 1 | 2 | 0 |
| [M5 · Optional services](M5.md) | 0 | 2 | 0 |
| Total | 19 | 12 | 1 |

The capacity update passed 297 Python tests. The desktop smoke test used the installed Sifris Qwen2.5-1.5B model on an Apple silicon Mac in Chromium, Firefox and WebKit. Gemma 3 1B was checked separately. A simulated Ollama registry exercised confirmation, cancellation, a disk limit, installation, draft resumption and reuse without a new download. Native browser AI availability and low storage were simulated. The larger recommended model was not installed or benchmarked.

The chat update on top of `7b12922` passed 279 Python tests. Ruff, mypy across 253 source and test files, Node syntax checks, lockfile verification and Git whitespace checks passed. Clean install used the built wheel and 33 pinned dependency wheels without network access. Browser tests used Playwright 1.64.1 on macOS 15.6.1 arm64. The installed wheel passed the node and static routes on Chrome, Firefox and WebKit. All three completed real local SmolLM2 generation with the static proxy stopped. This establishes execution only. Model quality is ungraded.

Added checks cover 320–1440 CSS pixel layouts, enlarged text, focus return after Escape, draft recovery, guest and owner separation, frozen references, shell-only browser caching, offline inventory comparison, payment response loss, two purchases against one balance, offline unlink and a changed archive or wrong verification key. The plan test catches missing reports and accidental modifications to the supplied cases. Unit results and acceptance cases are counted separately.

Keep the logs, private database copies and local screenshots under ignored `artifacts/workspace`. See `final-tests.log`, `final-browsers.log`, `upgrade-double.json` and `screens/`. Never publish this entire directory.

## Repeat the checks

Use a disposable development environment with the development and OIDC extras, Node.js, Playwright 1.64.1, installed Chrome and matching Firefox and WebKit builds. The browser harness starts temporary loopback servers and deletes its test profiles. Install Playwright in a separate directory and set `NODE_PATH` to its `node_modules`.

```sh
uv lock --check
.venv/bin/ruff check
.venv/bin/mypy src tests
.venv/bin/python -m pytest --tb=short
.venv/bin/python scripts/check_workspace.py
.venv/bin/siri knowledge check
.venv/bin/python scripts/check_workspace.py --script guide
.venv/bin/python scripts/check_workspace.py --mode node --script pairing
.venv/bin/python scripts/check_workspace.py --mode node --script lifecycle
node tests/workspace/analysis.cjs
.venv/bin/python scripts/check_workspace.py --script local
.venv/bin/python scripts/check_workspace.py --script journeys
.venv/bin/python scripts/check_workspace.py --mode node --script followup
PYTHONPATH=.:tests .venv/bin/python tests/check_participation_market.py
SIRI_TEST_PACK="$PWD/artifacts/workspace/smollm2-135m" .venv/bin/python scripts/check_workspace.py --mode offline
SIRI_TEST_PACK="$PWD/artifacts/workspace/smollm2-135m" .venv/bin/python scripts/check_workspace.py --mode offline --script ai
```

With a running personal workspace and a compatible installed chat model, run `SIRI_TEST_ORIGIN=http://127.0.0.1:8421/ node tests/workspace/desktop.cjs`. This uses disposable browser profiles, makes a real inference request and cancels the optional upgrade review.

## Verify the AI workspace package

The original desktop preview below predates the Sifris guide. Its development ZIP, detached `.sig` and public `.pub` are under `artifacts/workspace`. The archive includes the public site, the node and CLI wheel, pinned requirements and Python 3.12 wheels for Apple silicon. Weights and the optional MLX runtime are separate. A one-time Ed25519 key signed this preview. This trust anchor identifies the tested build only. Obtain a separate, independently pinned release key for distribution.

```sh
.venv/bin/python scripts/workspace_bundle.py artifacts/workspace/SIRI-Local-Workspace-macOS-arm64.zip \
  --verify 8fd7dadb16854c78b93f12fe679b763314906e783e81075b68adba0a01d573f0
```

SHA-256 `de90ca999a8cc248fe3dd8e59f451392e4ea3595be99e87b1100a692203403fe`.

To build your own local copy, use a fresh directory, a Python 3.12 environment with pip and a prepared build cache. Dependency collection is a build step that may use the network. The actual install and packaging steps run offline.

```sh
out=$(mktemp -d)
uv export --locked --no-dev --no-emit-project --no-header -o "$out/dependencies.txt"
python3.12 -m pip download --require-hashes --only-binary=:all: -r "$out/dependencies.txt" -d "$out/deps"
uv build --offline --wheel --out-dir "$out/wheel"
uv venv --offline --python 3.12 "$out/clean"
uv pip install --python "$out/clean/bin/python" --offline --no-cache --no-index --find-links "$out/deps" "$out"/wheel/*.whl
"$out/clean/bin/python" scripts/workspace_bundle.py "$out/preview.zip" --build "$out/deps"
```

## Remaining acceptance work

Exercise Android Chrome, iPhone and iPad Safari, desktop Safari, terminal Linux and a resource-limited device. Record known-pulse timing, measured rates, dropped samples and uncertainty with an independent calibrated reference. Verify physical sensor removal, low bandwidth, independent operators, owner-selected peer routing and removal of a catalog relay. Test the complete measurement-to-model workflow, signed paid-job evidence, optional authentication against a controlled provider and real owner recovery. Perform independent security, economic and accessibility reviews.

For the usability gate recruit ten first-time participants across phone, tablet and desktop. Alternate layouts. Record unassisted completion, time, wrong turns and understanding of data sharing and payment. Require at least eight participants per ordinary task to identify a source, configure a correctly sited input, stop it while keeping history, explain the data path and distinguish a draft from an agreement. Unintended sharing, false capture or mistaken commitment blocks rollout.
