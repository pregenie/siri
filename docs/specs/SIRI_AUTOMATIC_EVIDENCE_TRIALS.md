# Automatic evidence trials

14 December 2026 · [Governing principle](../../CHARTER.md#p0--governing-principle-for-self-improvement) · [Self-Improvement Protocol 001](SIRI_SELF_IMPROVEMENT_PROTOCOL_001.md)

## What SIRI checks

Each development cycle asks two questions. Does the decision stay the same when the evidence stays the same? Does the decision change when the record changes the answer?

[The generator](../../src/siri/eval/challenges.py) constructs a supported, refuted and unresolved record for each of eight families. Each record appears under all six permutations of the three choices. SIRI compares the meaning of each answer after reversing the permutation. Each batch contains 24 distinct records and 144 decisions. All variants of a record are dependent observations.

| Family | Controlled change |
|---|---|
| Independent evidence | Repeat readings with a common origin or introduce another original instrument |
| Coordinated endorsements | Vary how many distinct controllers the endorsements represent |
| Short histories | Distinguish multiple reports of a work day from distinct days |
| Returning credentials | Change the original credential while holding the alias fixed |
| Device freshness | Move a check through its age limit or remove the timestamp |
| Units | Compare millilitres with litres, then remove units |
| Sensor rotation | Change mounting direction, vector length or an observed axis |
| Corrections | Vary the final entry while preserving the preliminary one |

These are controlled reasoning tasks. They cannot establish real device integrity or identify a person. A participant's rights, revocation status and access remain governed by [the existing evidence and policy checks](SOVEREIGNTY_V2.md).

## Development and correction

The ordinary `siri improve run` command runs the development challenges. [The cycle](../../src/siri/self_improve/loop.py) writes the development panel, failing examples and trial manifest under the cycle's artifact directory. The database proposal stores the failure categories, seed, candidate type and recommended comparisons. Repeating the development seed reproduces the cases. Every cycle tests the same rules with two newly seeded batches for qualification. The challenger sees the prompt and choices. Its training process receives development findings only.

The optional supervised data stage makes new groups of three rule-labelled examples for each failing family. Related examples stay in one partition. The [dataset builder](../../src/siri/specialization/dataset_builder.py) groups normalized prompts and supplied scenario, event, origin, controller, device and participant identifiers transitively. Emit these as top-level fields ending in `_id` or in metadata. Missing identifiers limit the group checks. The manifest keeps the split indices and hashes. Other existing AI-proposed examples remain proposals and need independent label review.

Preparing a dataset alone cannot demonstrate a weight improvement. A hybrid cycle that evaluates a changed prompt records a protocol experiment. To assess whether a new adapter is worth testing, run the following from a configured project checkout with the MLX training dependencies and an already available local model directory.

```sh
.venv/bin/python -m siri.self_improve.experiment \
  --base "$LOCAL_MLX_SNAPSHOT" --output "artifacts/trial-$(date +%s)" --steps 4
```

This example is a small execution check. The [local experiment](../../src/siri/self_improve/experiment.py) uses its own directory, the rule-labelled examples, a fixed step budget, offline loading, a frozen case manifest and content hashes. First it [checks feasibility](SIRI_RESEARCH_DECISION_POLICY.md#operating-the-feasibility-check). The default compares the printed rule against the same development presentations. A successful rule is a reason to verify that method before fitting weights. For a deployment constrained to a model alone, `--model-only` runs a separate JSON-format diagnostic. Only a pilot decision can start training. When training runs, the experiment tests the saved adapter and unchanged control under matching conditions. Even success only advances a candidate to independent evaluation. No result from this command installs a model.

## Release decision

The new P0 self-improvement directive is bound to the signed model test manifest by its SHA-256 digest. The protected foundation for participation retains its existing digest so officers can renew the policy chain. Each node still requires approval of the integrated build under [the participation activation procedure](SOVEREIGNTY_V2.md#activate-a-release).

Version 3 of the [signed cross-suite panel](../../src/siri/release/cross_suite.py) preserves the original 156 benchmark items and freezes the challenge seed, prompt hashes and scoring version before candidate evaluation. The verifier and independent reproducer each run both models on the same two challenge batches. They record their decisions in signed reports. The receiver recalculates the comparisons from the supplied suite rows and votes.

- The synthetic rules have exact answers. All three states must be correctly distinguished under every order in both batches. An unparseable choice earns no credit for abstention.
- The main suites retain their accuracy, latency and fabrication limits. A rise in a suite's Brier error, a decline in parse rate, more unsupported endorsements, fewer valid endorsements or fewer correct abstentions blocks a pass. The endorsement counters cover the explicit answer “supported”. A lower Brier error measures better probability predictions on these cases. It alone cannot establish calibration for an entire population.
- Old signed evaluations keep their identity. Requalification requires a fresh version 3 freeze. Archive summaries can flag a decline even if the saved pass flag overlooked it. The original files stay unchanged.
- The local mock backend is a software fixture. Real local protocol improvements require review. Independent signed verification and reproduction govern cross-owner adoption. An incomplete, disputed or failed result cannot substitute for a passing report.

## Authorized research and monitoring

The [daemon](../../src/siri/research/daemon.py) reads the most recent eligible cycle per parent among the last 50 proposals. It prioritizes failed families over speculative work. Resolved high-loss outcomes enter the queue when the outcome ledger is synchronized. It checks for active work, permitted spare capacity and a runner. A pending assignment is distinct from completed research.

The optional [evidence worker](../../src/siri/research/evidence_worker.py) accepts two owner-selected local inference backends, their model references and an output directory. Pass it as the daemon's experiment runner for evidence jobs. Configure the resource ledger for that worker. Each new call checks the time budget. The worker saves a receipt with the two batches of decisions and hashes. The scheduler checks completeness, recomputes the reported gain and stops a failed challenger. A single worker cannot declare independent reproduction. General jobs and outcome investigations still need their own capable runner. No node is automatically enrolled.

Supply matched, independently verified subgroup measurements to the existing network monitor to check Brier error, false support and valid support alongside successful completion. Each optional pair is ordered baseline first and candidate second. A regression enters the existing rollback path. These comparisons require representative paired data for the same activity, period and subgroup. Missing measurements confer no claim of safety.

## Specialist comparisons

[Research APIs](../../src/siri/research/specialists.py) run on supplied data. Model files and optional runtimes are outside the standard installation. The comparison functions return research evidence only.

- `local_readers` loads local BGE and NLI-DeBERTa directories with explicit entailment labels. `evidence_comparison` compares lexical and embedding retrieval. One origin gets one vote. An eligible conflicting passage outside the top results keeps the decision unresolved.
- `reliability_comparison` takes permitted, verified events from a single activity. It excludes unavailable outcomes and holds future counterparties out of the fit. It deduplicates identical events and rejects disputed copies. Compare the beta-binomial estimate with optional scikit-learn gradient boosting. Inspect newcomers, short histories and established histories separately. Ratings are unsuitable as proof of delivery.
- `signed_link_review` accepts a fitted [SignedGCN](https://pytorch-geometric.readthedocs.io/en/latest/generated/torch_geometric.nn.models.SignedGCN.html), node features and disjoint historical and withheld links. Prepare features using only past information. A link prediction is a lead for review.
- `sensor_comparison` compares per-axis, spectral and optional vector-magnitude features. Supply whole held-out devices or people. The activity replay checks rotation on movement and leaves direction-sensitive posture separate. The optional MultiRocket comparison requires aeon and scikit-learn.
- `forecast_comparison` gives each forecaster only the past observations and the requested horizon. Compare against holding the last observation constant. The adapters accept already loaded [TinyTimeMixer](https://github.com/ibm-granite/granite-tsfm/blob/main/tsfm_public/models/tinytimemixer/modeling_tinytimemixer.py) and [Chronos-2](https://github.com/amazon-science/chronos-forecasting/blob/main/src/chronos/chronos2/pipeline.py) models. Keep each time series continuous and match channel units and sampling frequency.

## Test the evaluator

```sh
.venv/bin/python -m pytest tests/test_automatic_evidence.py tests/test_panel_release_and_field.py
```

These tests deliberately introduce a position-biased answerer, blanket refusal, missing or changed evidence, overlapping training groups and a probability error hidden by an unchanged average. The standard CI suite runs them too. They protect known failure patterns. New failure families still require independently observed outcomes, fresh scenarios and periodic review of the evaluator.
