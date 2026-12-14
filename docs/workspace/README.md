# SIRI personal workspace

Development and validation snapshot on December 13, 2026. Source base `main` at `134d737be039afa7c97f643e935d790e6036054e`. The validation runs used disposable accounts and no real transactions.

## Try the preview

The verified static export is isolated from the ledger. On the development Mac, use the following command from the repository root to restart the extracted preview. For a fresh checkout use `python3 -m http.server 8421 --bind 127.0.0.1 --directory docs`.

```sh
.venv/bin/python -m http.server 8421 --bind 127.0.0.1 --directory artifacts/workspace/preview/site
```

Open [the local preview](http://127.0.0.1:8421/) in a fresh browser profile. Use Control-C in the serving terminal to stop it. Serve only the extracted `site` directory. Its parent contains local verification material and must remain private.

1. Start with **Try the pump example**. Open the numbered source behind the change in pressure. Replay data is labeled and never submitted as a live reading.
2. Start **New chat**. In **Monitor → Add sensor → External instrument**, enter a flow measurement of 7.8 L/min with a site and instrument. Ask about the flow. Enter 8.9 and reopen the earlier source. It should still show 7.8. **Stop all** releases capture. Retention follows the selected policy.
3. Attach a text file and save an answer as a report. Guest chats are unencrypted. **My SIRI ID** opens a separate encrypted workspace. Export a recovery kit and a separate history archive before relying on local storage.
4. Ask an ordinary question in a new chat. If a verified browser model is installed, SIRI uses it automatically. Otherwise **Download & answer** offers a one-time 162 MB download of SmolLM2 135M and its runtime from Hugging Face and jsDelivr. The downloader only requests model files. Your question stays on the device. After verification the original question is answered automatically. For offline setup use **Import files instead** with all eight runtime and language files in `docs/live/assets.json`. **Evidence only** keeps the direct lookup workflow. The small model can make mistakes. A separately authorized local node can use its own model and journals the question.
5. **Marketplace** supports private service and order drafts. A draft can be compared with a refreshed listing when the issuing ledger is reachable. Reopening a draft never submits a transaction.

## Backend integration

The installed node, relay and standalone export share `docs/index.html`, `docs/live/workspace.js`, `workspace-auth.js` and `workspace.css`. The old shell remains at `/classic.html`. The local node exposes private functionality only on the loopback origin. The standalone version provides local tools. It cannot read a node wallet or perform a checkout.

| Surface | Contract |
|---|---|
| Access | `GET /api/v2/status` identifies the ledger. `POST /api/v2/command` requires a same-origin JSON request with `X-SIRI-Workspace: 1` and the device proof. The signed command binds owner, current authority head, audience, session, nonce, expiry, operation and arguments. See `src/siri/identity/service.py`. |
| Device | `src/siri/identity/records.py`, `vault.py` and `pairing.py` implement grants, encrypted kits and invitation exchange. Membership requires proof from the pinned key and owner consent. Local admin access alone cannot select a member wallet. |
| Observations | `capture`, `panel` and `coverage` use `src/siri/observations/registry.py`. Local collection and permission to submit are separate. Node question routing requires an unlocked grant and a configured local backend. A coverage report is insufficient to infer a fault or train a model. |
| Contributions | `resources`, `limits` and `withdraw-device` use the existing pool scheduler for already enrolled computers belonging to the verified owner. Offering a device cannot itself create paid work. |
| Accounts | `statement` in `src/siri/exchange/statements.py` uses ledger-specific snapshots, exact quantities, filters and export. A pending claim is excluded from the available balance. The browser and terminal use the same command service. |
| Exchange | `GET /api/v2/listings` exposes the public projection locally. Signed requests cover publishing, offers, confirmation, stock, delivery and receipts. Checkout defaults off. Only the isolated acceptance harness enables fixture purchases. |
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
.venv/bin/python scripts/check_workspace.py --mode node --script pairing
.venv/bin/python scripts/check_workspace.py --mode node --script lifecycle
.venv/bin/python tests/check_participation_market.py
SIRI_TEST_PACK="$PWD/artifacts/workspace/smollm2-135m" .venv/bin/python scripts/check_workspace.py --mode offline
SIRI_TEST_PACK="$PWD/artifacts/workspace/smollm2-135m" .venv/bin/python scripts/check_workspace.py --mode offline --script ai
```

## Verify the AI workspace package

The development ZIP, detached `.sig` and public `.pub` are under `artifacts/workspace`. The archive includes the public site, the node and CLI wheel, pinned requirements and Python 3.12 wheels for Apple silicon. A one-time Ed25519 key signed this preview. This trust anchor identifies the tested build only. Obtain a separate, independently pinned release key for distribution.

```sh
.venv/bin/python scripts/workspace_bundle.py artifacts/workspace/SIRI-AI-Workspace-macOS-arm64.zip \
  --verify e797678ca6d45cbb9dc7b9bf13520a71ca481e849e5f5e8cf034c51d280af19c
```

SHA-256 `abae53805c3ae9c3424a32161b31cd5e21a1d42e735ce8bb7c8a4be820ba0a9d`.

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
