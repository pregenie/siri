# Teach the installed AI about SIRI

## Ask a question

Open the [personal workspace](http://127.0.0.1:8421/) after starting `.venv/bin/siri workspace`. A fresh chat can answer “What does SIRI stand for?” with no document, credentials or additional model download. Choose **Sources** to see the reference and heading. Use **Settings → SIRI guide** or `/guide` to search the 58 topics. The browser can read its cached copy after the first successful load. It cannot inspect Mac model folders from a public website.

| Try asking | How SIRI answers |
|---|---|
| What does this platform do? | Charter and purpose |
| Can I earn credits by helping others? | Community outcome requirements and evidence |
| Do I earn credits for teaching someone? | How to verify a new practical skill |
| What model are you running? | Current engine and available capacity on the local desktop |
| How much have I earned this month? | Authorized ledger, current UTC month and separate available balance |
| What research is my computer participating in? | Leased or running assignments for enrolled devices with unexpired leases |
| Is any of my information leaving this computer? | Description of the selected settings. This does not measure network traffic. |
| How can I train SIRI about the platform? | Guide and local adapter status and the steps to make a change |

## How the answer is chosen

The versioned [guide](../live/platform.json) contains short explanations, example questions and source headings. The [routing rules](../live/guide-rules.json) and a local word index select a passage. This supports English and a bounded range of phrasings. A question can still be misunderstood. Explicitly unrecognized SIRI topics get an uncertainty message. Use the guide search if a question falls through to general chat. Apple’s voice assistant has a separate meaning.

Desktop chat passes the question and passage to the selected local engine. SIRI uses a qualified MLX adapter only for a matching model and snapshot revision. It checks the activation, weights, settings, guide and routing hashes. When the model returns the complete passage verbatim the interface can label it **Checked against guide**. If generation fails or differs, the interface shows the original entry. That check establishes agreement with the guide. It cannot establish that a policy is correct or still current. A standalone browser can show the guide directly. Ordinary questions keep the regular model. Evidence mode and conversations with attached sources retain the evidence workflow.

The reference is a local excerpt with its path and heading. The full source checkout is available to maintainers. Changing the guide or routing rules disables older adapter approvals, even if the base model has the same name. Rebuild the browser cache version along with the assets on each release. Keep existing answers tied to their original source snapshot.

## Private questions

`siri workspace` is a personal desktop process. It has no authority over accounts. An enrolled local node and an unlocked device grant are required for account records. The signed `guide-status` operation accepts one view, with no free-text query or caller-selected owner. It returns only the requested summary. Account results appear temporarily and chat history stores a refresh prompt. As with other chats, the question itself is saved. Guest history is unencrypted.

| View | Evidence and limits |
|---|---|
| statement | `accounts.read` and a verified member link. Only settled `VerifiedWorkEarnings` count toward this month's figure. The available balance, cumulative earnings and known costs have separate labels. Missing cost evidence stays unknown. |
| resources | `resources.offer` for the signed owner. Counts, offered memory and concurrency describe a configuration. Paid usage needs a receipt. |
| jobs | `resources.offer` and `jobs.read` for that owner. A lease does not prove execution or payment. |

Ledger values never enter the model prompt. A chat response cannot enable a contribution, accept an order, move credits or publish a correction.

## Build and evaluate a model

From a checkout with a configured virtual environment, run the following checks. Only model training and evaluation require the optional MLX runtime and a complete, compatible cached model. The local training command disables Hugging Face downloads and checks for existing weights, free memory and matching resume metadata. Inference memory estimates do not guarantee that training will fit.

```sh
.venv/bin/siri workspace --inspect
.venv/bin/siri knowledge status
.venv/bin/siri knowledge check
.venv/bin/siri knowledge prepare
```

If the default dataset directory contains a different guide release, the generator preserves it. Use `.venv/bin/siri knowledge prepare --output artifacts/datasets/platform_v1_0_1`, update `dataset_dir` in a copy of the recipe and give `knowledge qualify` the matching `--dataset` path.

One example for a fresh output directory follows. For a subsequent run, copy the YAML and set a fresh `output_dir` and qualification directory. Never use a previous trained directory as the new target. The continued Qwen configuration requires its specific local parent adapter. On a clean machine use the base configuration and evaluate it independently.

```sh
.venv/bin/siri specialize train --config configs/training/platform_gemma1.yaml --execute
.venv/bin/siri knowledge qualify artifacts/adapters/siri-platform-v1-gemma1 \
  artifacts/platform/gemma1-check --activate
.venv/bin/siri knowledge status
```

Available recipes are `platform_gemma1.yaml`, `platform_qwen15.yaml`, `platform_qwen15_continued.yaml` and `platform_qwen3.yaml` under [configs/training](../../configs/training/). Qualification compares the installed baseline and candidate, chooses the checkpoint by validation loss and writes `qualification.json` with the outputs and hashes. Without `--activate` the check leaves the current selection untouched. To return to the ordinary model and the built-in guide, use `.venv/bin/siri knowledge disable mlx-community/gemma-3-1b-it-4bit` or the corresponding exact model identifier. To restore an adapter, requalify into a fresh directory.

The active files live under `artifacts/platform/local` relative to the launch directory. Start from the same directory after restarting. The application wheel and static site include the guide. To include an optional adapter in the [signed offline preview](README.md#verify-the-ai-workspace-package), append `--guide-adapter EXACT_MODEL_ID` to the preview build for each approved model. Export includes inference settings, adapter tensors, the activation digest and aggregate qualification. Local keys, machine details, prompt transcripts, training paths, base weights and the MLX runtime stay out of the preview. Verify the archive against a separately trusted key before extracting. An archive signature alone cannot authorize a network rollout.

## What the tests measure

Guide 1.0.0 contains 232 seed questions across 58 topics. Ten deterministic phrasings per seed give 2,080 training examples on 52 topics and 240 validation examples on six separate topics. These variations are synthetic. There has been no independent human review of thousands of distinct examples. No personal conversations, accounts or device histories enter the training set. The trainer rejects normalized prompt overlap between training and validation.

The validation loss is completion-only on one plain and one passage-based question per validation topic. The [24 additional prompts](../../benchmarks/platform_v1/held_out.jsonl) are excluded from training. Their topics can recur and the prompts are used during development. Unaided and passage-based scores check for specified words or patterns. Exact agreement compares all generated text with the selected entry before fallback. None of these scores establish broad factual accuracy. The local gate requires all routes, lower validation loss, no regression in either pattern score, at least 90% passage-based matches and at least 80% exact agreement. Repeated development checks need a new, independently authored evaluation before a public quality claim.

## Propose a correction

1. Select **Correct**. Remove private details and write the proposed correction. Confirm local storage. From **SIRI guide → My corrections** in that chat, remove it or explicitly export a readable JSON file. The user supplies the redaction. Review the question and proposed answer before sharing either one.
2. The author checks the reference in the checkout. Each author or independent reviewer creates their own private file with `siri knowledge review-key PATH` and exchanges only public identifiers through a verified channel. Keep keys outside the checkout.
3. The author runs `siri knowledge propose GAP AUTHOR_KEY PROPOSAL TOPIC_ID TITLE`. Add `--edit` for an existing topic. Use `--source` and `--section` for a new reference. The signature binds the parent guide, source digest and full topic.
4. A different reviewer checks the claim, intended benefit and evidence, then runs `siri knowledge approve PROPOSAL REVIEWER_KEY AUTHOR_PUBLIC APPROVAL REASON`. Separate keys are necessary. The operator must still establish genuine independence.
5. The maintainer runs `siri knowledge stage-release APPROVAL AUTHOR_PUBLIC REVIEWER_PUBLIC OUTPUT`. It checks both signatures, source and parent, preserves prior questions, checks routes and stages a new version in a fresh file. Review the change, run the tests, rebuild the guide and qualify any replacement adapters before release. This command cannot publish, pay, train or alter a live installation.

Use `siri knowledge COMMAND --help` for argument order. Run `.venv/bin/python scripts/check_workspace.py --script guide` with Playwright configured to exercise search, answers, privacy, narrow displays, correction export and removal in disposable browser profiles.


## Guide 1.0.1 and automatic model choice

The guide now explains [task-specific model selection](MODEL_SELECTION.md). A change to just the answer text outside validation topics can be checked against the existing adapters. Use `knowledge qualify` with `--previous-guide PATH` pointing to the exact original guide and `--dataset PATH` pointing to its original splits. Use a fresh output directory. The check verifies the original hashes, the newer version, unchanged routing examples and validation passages, the original qualification checks and exact reproduction of every revised passage. A new training dataset is required for routing or validation topic changes.

On December 14 all three installed adapters passed requalification against the revised selection passage. Qwen2.5 1.5B and 3B each reproduced 24 of 24 held-out passages exactly with the supplied text. Gemma 3 1B reproduced 22. Local reports are under `artifacts/platform/guide-1.0.1/` alongside `previous.json`. The original training data and reports remain intact. No additional training was required.

## Local evaluation on December 13, 2026

The three tested MLX models each selected the checkpoint at 100 optimizer steps. The first Qwen 1.5B candidate dropped from 11 to 7 unaided matches and was rejected. The table shows the later Qwen 1.5B run continued from the existing local multi-suite adapter. Its parent predates the split cleanup. The new split cannot retroactively validate historical scores or exclude all prior exposure. Gemma and Qwen 3B started from their cached base weights.

| Baseline → selected adapter | Unaided pattern matches / 24 | With guide, pattern matches / 24 | Exact matches / 24 | Validation loss |
|---|---|---|---|---|
| Qwen2.5 1.5B | 11 → 13 | 21 → 24 | 0 → 24 | 2.68910 → 2.07285 |
| Gemma 3 1B | 4 → 10 | 20 → 24 | 3 → 22 | 4.50389 → 2.42839 |
| Qwen2.5 3B | 10 → 12 | 24 → 24 | 22 → 24 | 2.92846 → 2.13180 |

The smaller Qwen had one more unaided match than 3B. Both matched every passage in this set. The capacity picker at the time preferred 3B on this Mac. These results are too narrow to rank the models for general questions. This exercise tested knowledge of the platform. The separate multi-suite research benchmark and independent release process have their own acceptance criteria.

The local reports are `artifacts/platform/test-qwen15-continued-rev/qualification.json`, `artifacts/platform/test-gemma1-rev/qualification.json` and `artifacts/platform/test-qwen3-a/qualification.json`. The direct download of Qwen 3B used model snapshot `4f83f8f146fdf28b512a06562b671d7af4fab457` and verified the 1,736,293,090-byte weights against SHA-256 `f212cf6fb9923281a09c135e05d43a052ee5ef7121f5b1dc0b0fb2de80f97cfd`.

The local development ZIP for Apple silicon is `artifacts/workspace/SIRI-Guide-Workspace-3-model-macOS-arm64.zip` with a detached `.sig`. Its SHA-256 is `1023ab1065ad2161dd8ed776645ed6fa35383c530c435698e0e0bcc535e5b0b6`. Verify against the one-use preview key from this record.

```sh
.venv/bin/python scripts/workspace_bundle.py \
  artifacts/workspace/SIRI-Guide-Workspace-3-model-macOS-arm64.zip \
  --verify 1d46647c19119e29441cdd7913bdd7a1d92d3d29be20ab780e2f4409097bc69f
```

The core wheel installed from the local dependency set without network access. A second run loaded the package with the Mac's MLX runtime and cached models. Each extracted adapter matched five additional guide passages, returned to ordinary chat and fell back to the guide when its extracted settings were altered. The tests used disposable copies. No reviewer keys or model base weights are distributed.
