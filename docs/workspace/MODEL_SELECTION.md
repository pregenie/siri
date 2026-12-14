# How SIRI chooses a local model

SIRI counts the answers that pass a check and includes the cost of failed attempts. A fast wrong answer consumes resources and earns no pass. The score estimates usefulness on this computer for a specific task. It has no monetary value.

## Use Auto

1. Start `.venv/bin/siri workspace` in the project directory. Open [the local workspace](http://127.0.0.1:8421/).
2. Open the model picker. **Compare models** runs 40 fixed prompts per eligible model. It can use noticeable battery and processing time. The comparison sends no chats, files, account data or readings to the models. The desktop request contains only `{"scope":"installed"}`. Stop a run to keep earlier results.
3. Choose **How SIRI chooses**. **Show scores for** changes the report. It leaves chat settings alone. Choose **Auto** to route each new question or choose a specific engine to override it. The response identifies the engine or the guide fallback that supplied the answer.
4. Repeat after changing models or when results expire. For a more comparable run, leave other applications idle and use the same power source. Timing includes loading when needed. Short trials, background workloads, caches and the order of testing can change the result.

Useful commands from the same directory follow.

```sh
.venv/bin/siri workspace --inspect
.venv/bin/siri workspace --benchmark
.venv/bin/siri workspace --inspect --task platform
.venv/bin/siri workspace --inspect --task reasoning --max-ram 4 --max-disk 0
.venv/bin/siri workspace --model mlx-community/Qwen2.5-1.5B-Instruct-4bit
```

Use `--task` on a workspace launch to force a scoring profile. Use `--model` to restrict the desktop to one exact installed model. The desktop checks memory and availability again for each request. If a pinned model becomes unavailable SIRI reports the problem. An installation requires a separate choice. Desktop model storage limits govern new installations.

## What counts

The [local policy](../live/engine-policy.json) lists every question, accepted answer and weight. The desktop checks 8 general questions, 10 reasoning questions, 8 evidence cases and 6 SIRI guide passages. Each evidence case runs twice with the records reversed. It scores once only if both answers match, including when the correct response is unknown. A guide check requires an exact model response. Displaying the source as a fallback scores zero. The 32 checks are a small public diagnostic. They cannot demonstrate general competence, health expertise or suitability for a specific job.

| Task | Accuracy | SIRI guide | Evidence | Speed | Memory | Energy | Storage |
|---|---:|---:|---:|---:|---:|---:|---:|
| General chat | 30 | 20 | 15 | 10 | 10 | 10 | 5 |
| SIRI guide | 10 | 50 | 15 | 10 | 5 | 5 | 5 |
| Reasoning | 45 | 5 | 25 | 5 | 5 | 10 | 5 |
| Research | 35 | 5 | 25 | 5 | 5 | 20 | 5 |
| Community work | 25 | 5 | 35 | 10 | 5 | 15 | 5 |

The score is `100 × sum(weight × metric) / sum(weight)`. Each metric ranges from zero to one.

- Accuracy counts passes out of 18 general and reasoning cases. Reasoning and research use just the 10 reasoning cases for this metric. Guide and evidence use their respective pass fractions.
- For speed and energy, divide total seconds or watt-hours by passes. The denominator counts only successful cases. Use all cases for general chat and research, guide cases for guide, reasoning cases for reasoning, and both presentations of the evidence cases for community work. A model with zero passes for this cost calculation has no usable score.
- Memory uses peak MLX allocation when all candidates report it. Mixed comparisons use each model's estimated RAM. Storage uses installed model weight size. For each resource, the lowest eligible cost divided by the candidate's cost gives its metric. Scores depend on the eligible set.
- Energy counts only when every compared model has readings of the same type. Otherwise SIRI removes that weight for everyone. On battery the energy weight doubles before normalization. `--energy-probe auto` uses readable Linux RAPL counters or macOS discharge telemetry. `--energy-probe unknown` omits energy. An explicitly selected meter can supply `csv:<path>` or a smart plug URL. Constant assumed wattage is rejected. Battery readings estimate whole-device discharge and CPU counters cover only their measured domain. Neither verifies wall energy or authorizes compensation.
- For guide questions SIRI first keeps the models with the most guide passes. Research and community profiles first keep the best evidence results. The highest remaining score wins. Ties favor smaller RAM and storage requirements, then residency, adapter availability and a stable model ID. There is no absolute pass threshold for this local recommendation. Independent job verification and release rules still apply.

## Environment and limits

**Personal desktop.** Inventory covers compatible local MLX snapshots and a local Ollama server. See [capacity limits](README.md#start-with-the-ai-on-your-computer). Without usable measurements SIRI prefers an available Qwen2.5 1.5B reference, then a low-memory option. Completed measurements take precedence over untested models. New installs are candidates to test. The operator decides whether to download. Results live under `artifacts/local/model-comparisons/` with checksums and a 30-day lifetime. The cache key includes the host, runtime or model revision, guide, adapter identity and test policy. These local files are performance hints. They cannot authenticate a remote result.

**Node and jobs.** The node's Auto workspace chat can select per question. Observation processing has its own evidence path. In `siri improve run`, `--researcher-backend auto` selects once and leaves the evaluation backend fixed. In `siri pool worker`, `--backend auto` respects the worker memory offer and fixes the model for that run. These options neither start work nor enroll the machine by themselves. Worker provisioning has a separate registry of allowed models. It reuses compatible registered installations and prioritizes evidence reliability and score. Fresh provisioning starts with the least demanding eligible tier. Explicit backend choices retain their existing behavior.

**Browser only.** A hosted tab cannot enumerate desktop installations. The browser can compare an available built-in language model and an installed offline pack with 34 fixed prompts each. It uses general or reasoning accuracy, evidence consistency and successful answers per second, rescaled to the available metrics. It reads platform answers directly from the guide. The browser stores comparison results only for the current tab. Browser tests with simulated engines demonstrate routing only.

## Example on the development Mac

On 14 December 2026 a local browser comparison used the Mac's three MLX installations, their matching guide adapters and macOS battery readings. This single run illustrates the decision.

| Model | Passed | Reasoning | Evidence | Guide | Full test seconds | Peak MLX GiB | Passes per estimated Wh |
|---|---:|---:|---:|---:|---:|---:|---:|
| Qwen2.5 1.5B | 15/32 | 2/10 | 2/8 | 6/6 | 7.26 | 1.16 | 1,563 |
| Qwen2.5 3B | 23/32 | 7/10 | 4/8 | 6/6 | 10.25 | 2.09 | 1,720 |
| Gemma 3 1B | 13/32 | 1/10 | 2/8 | 6/6 | 6.58 | 0.95 | 1,468 |

Qwen 1.5B answered the six guide cases in 2.65 seconds. Qwen 3B took 4.36 seconds. Auto chose 1.5B for guide questions and 3B for general chat and reasoning. The research and community profiles also ranked 3B first. Even the leading evidence result was only 4/8. Treat it as a prompt for further testing before relying on the output.


## Local test and preview

Run `.venv/bin/pytest tests/test_model_efficiency.py tests/test_workspace_engines.py` for policy and inventory checks. With an active local workspace, Playwright and at least one model, `SIRI_TEST_ORIGIN=http://127.0.0.1:8421/ node tests/workspace/efficiency.cjs` checks routing, answer labels, manual overrides, draft retention and small screens. Set `SIRI_COMPARE=1` to include a real comparison that refreshes local measurements. These checks run in disposable browser profiles.

The Apple silicon development preview includes three guide adapters, the workspace and core dependency wheels. It excludes model base weights, optional MLX dependencies, personal records and machine-specific performance results. The signature is for this local preview alone. Verify the archive before extraction.

```sh
.venv/bin/python scripts/workspace_bundle.py \
  artifacts/workspace/SIRI-Efficiency-Workspace-macOS-arm64.zip \
  --verify cc8cb1d1a8034e42082f6c3acfd81033e2142bf89180ed16c5fe5608d20d9a9c
```

The archive SHA-256 is `84939d6c16aafdfe201d9a0a5e2f9095576a2d81852ea6108e79fa4c0933b859`. The clean core environment installed offline. Testing the extracted wheel with this Mac's MLX runtime and cached weights exercised all three guide adapters, ordinary chat and the guide fallback on damaged adapter settings.
