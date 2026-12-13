# SIRI field qualification

The public replay package remains reproducible. Its v1 signed release uses a text label for the protected dataset. It can be rerun with its archived four-suite inputs, but the controller retains the baseline. A separate v2 proposal preserves the original signatures and requests a new decision. Never overwrite the published bundle.

## Qualify the archived adapter

Each command signs **one** stage. Run the applicable step under the indicated actor's control, pass the resulting file to the next participant and check the signer and artifact identities against the expected participants. The CLI creates a new signing key for each step. Distinct key IDs alone cannot establish independence.

1. The proposer starts from the original signed bundle. The local qualification directory already contains a proposal from this checkout.

```bash
siri release panel-stage artifacts/bundles/rel-siri-qwen25-15b-multi-suite-v1.bundle.json proposal.json "$PROPOSER_ID"
siri release verify-bundle proposal.json
```

2. An independent test author freezes the four suites and prompt hashes, 156 cases, seed 42, item-weighted accuracy, equal-suite mean Brier and slowest suite median latency.

```bash
siri release panel-stage proposal.json tests.json "$TEST_AUTHOR_ID"
```

3. The implementer supplies the unmodified published adapter. An independent evaluator then runs both MLX arms from the same baseline with the same scoring method. Each machine needs the checkout, adapter and MLX model. Use the local adapter path on each machine.

```bash
ADAPTER=artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora
siri release panel-stage tests.json candidate.json "$IMPLEMENTER_ID" --adapter-dir "$ADAPTER"
siri release panel-stage candidate.json evaluated.json "$EVALUATOR_ID" --adapter-dir "$ADAPTER"
```

4. The authorized source node can serve the adapter with `siri start --publish-artifact "$ADAPTER"`. The separately controlled reproducer verifies the evaluated bundle and runs the reproduction against that peer.

```bash
siri release verify-bundle evaluated.json
siri release reproduce-bundle evaluated.json --reproducer-id "$REPRODUCER_ID" \
  --peer-url "$PEER_URL" --out-bundle reproduced.json --import --auto-evolve
```

Check the controller's final state, replay and previous baseline. A signed reproduction can still be inconclusive or fail criteria. Record actual ownership, the next cycle's starting checkpoint, fresh evaluation data and rollback evidence separately. The public 156 cases measure reproduction. Use untouched cases for new research claims.

## Record a sensor trial

Use a dedicated, local, single-writer JSONL journal for each study. The journal contains raw measurements. Keep it under the owner's permissions and retention rules. The commands make no physical interventions or model installations.

```bash
siri observe calibrate pairs.json view.json
siri observe panel-freeze train.csv sensors.json trial.jsonl
siri observe panel-commit trial.jsonl episode.json
siri observe panel-reveal trial.jsonl reference.json
siri observe panel-report trial.jsonl
```

- The training file follows the `episode-replay` CSV contract. Use the same preprocessing for training and inference. The ordered channel names must match. Supply the L/min mean for a one-channel flow study, for example. Use the frozen 17-channel phase features for `hydraulic_17_v1`.
- The sensor manifest includes the system, instance, site, authorization record, ordered channels, permitted clock errors, sampling rates, enrolled target-to-group mapping, missing-data policy and decision threshold. The default is strict. With `quarantine`, declared missing or unusable episodes receive abstentions. Structural conflicts still stop processing. Coverage counts every enrolled target.
- Calibration is optional. Supply paired synchronization events from independently verified, known-state measurements with distinct sensor and reference roots, reference instrument and certificate, validity period and residual tolerances. Embed the resulting view as the channel's `calibration` before freezing. Apply it only to a verified operating state. Raw blocks remain in the decision record. Missing endpoints cannot be reconstructed by shifting a clock.
- The episode file contains the target, session, sample interval, information cutoff and original `SignalBlock` records. Supply the incumbent probability before reveal for paired comparison. Forecast commitments must precede the target. Use timezone-aware times.
- The reference file identifies a different source, instrument and contributor, measurement within the target interval, reveal time, unit and uncertainty. For corrections provide a new ID, `supersedes_reference_id` and `correction_reason`. Only active scores guide the outcome loop.
- Reports are observation-only. A selector needs three independent training groups, separately from final evaluation support. A report with missing mandatory cases cannot promote.

The [workflow tests](../../tests/test_panel_workflows.py) include runnable one-channel and calibration examples. Generate input schemas locally with the following command.

```bash
python - <<'PY'
from siri.observations.calibration import CalibrationEvidence
from siri.observations.panel import EpisodeManifest, SensorManifest
from siri.observations.claims import ReferenceVersion
import json
for record in (CalibrationEvidence, SensorManifest, EpisodeManifest, ReferenceVersion):
    print(json.dumps(record.model_json_schema(), indent=2))
PY
```

### Historical and forecasting checks

```bash
siri observe episode-replay train.csv test.csv --manifest channels.json --out results --quarantine
siri observe forward-replay episodes.csv windows.json channels.json 60
python scripts/check_hydraulic_calibration.py hydraulic.zip calibration-drill.json
```

`channels.json` is an ordered list of feature names. `windows.json` is a list with one record per CSV episode containing `episode_id`, `group_id`, `start`, `cutoff`, `target_end` and `label_available`. The final argument is the gap in seconds. Only groups whose labels were available strictly before the gap are eligible for training. The initial history is excluded from the scored count and the report retains the full count.

The hydraulic drill uses synthetic calibration anchors and a known clock displacement with complete samples. It cannot establish field reliability or recover lost samples.

## Measure physical outcomes

For a field trial, supply actual timestamps with timezone offsets, calibrated instrument IDs and evidence references. Commit before starting a 30-second volume collection. The independent measurer records the start and end of collection and uncertainty. The CLI stamps both commitment and reveal at entry. Certificate IDs are operator assertions and require independent confirmation.

```bash
siri observe commit-pump-prediction --field --trial-id "$TRIAL" --site-id "$SITE" \
  --meets-threshold --confidence "$CONFIDENCE" --sensor-db "$DB_SPL" --sensor-kpa "$KPA" \
  --sampled-at "$SAMPLED" --available-at "$AVAILABLE" --sensor-contributor "$SENSOR_OWNER" \
  --mic-id "$MIC" --mic-certificate "$MIC_CERT" --gauge-id "$GAUGE" --gauge-certificate "$GAUGE_CERT"
siri observe reveal-pump-outcome --trial-id "$TRIAL" --measured-litres "$VOLUME" \
  --uncertainty-litres "$UNCERTAINTY" --measurer-id "$MEASURER" --reference-id "$METER" \
  --reference-certificate "$METER_CERT" --collection-started-at "$START" --measured-at "$END"
```

Use `--below-threshold` for a negative prediction. Omission of `--field` produces a rehearsal. Keep the volume task separate from tests of internal leakage, correlated drift and multiple simultaneous faults.

## Run a measured network pilot

Start the coordinator under the owners' participation policies. Each enrolled worker needs an explicit inference backend, unique device ID and real owner ID. Record physical devices and ownership separately.

```bash
siri pool worker --coordinator-url "$COORDINATOR" --owner-id "$OWNER" --device-id "$DEVICE" --backend mlx
siri pool wan-pilot --coordinator-url "$COORDINATOR" --stages one,two --wait-between-stages --wall-meter-id "$METER"
```

Record cumulative wall Wh at the start and end of each stage for the same measurement boundary. Alternatively supply a JSON map of stage labels to measured Wh with `--stage-energy-file`. A single `--energy-wh` value is accepted only for a single stage. Confirm the observed worker counts, backend, signed stage readings and Wh per verified case. Unknown energy stays unknown.

## Compare search policies

```bash
siri research compare-search train.csv untouched.csv channels.json --archive artifacts/search_trials --budget 5 --seed 42
python scripts/compare_local_search.py new-local-results
python scripts/rehearse_local_wan.py --claims 6 --adapter artifacts/adapters/siri-qwen25-15b-multi-suite-mlx-lora
```

The first command compares a fixed grid and seeded sampling on the same regularization range. It uses exchangeable development groups. Each attempted configuration costs one fit per group even if a fit fails. Both arms pay for refit and verification. A failed search retains the common baseline. Reuse the same archive to prevent re-opening spent episodes. Fit credits bound work, while measured seconds are reported separately.

The second command collects local timing tasks. The third starts a temporary loopback coordinator and two local inference processes. Both are single-machine research exercises.
