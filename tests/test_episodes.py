from pathlib import Path

import numpy as np
import pytest

from siri.eval.activity_replay import activity_episodes
from siri.eval.episode_csv import run_episode_csv
from siri.eval.hydraulic import run_hydraulic_replay
from siri.observations.episodes import EpisodeBatch, EpisodeClassifier
from siri.observations.hydraulic import CHANNELS, summarize_cycle


def test_generic_schema_mask_and_batch_independence() -> None:
    for features in (1, 2, 6):
        x = np.random.default_rng(37).normal(size=(40, 4, features))
        mask = np.ones((40, 4), dtype=bool)
        mask[:, 3] = False
        names = tuple(f"x-{i}" for i in range(features))
        batch = EpisodeBatch(x, mask, names)
        y = (x[:, 0, 0] > 0).astype(np.int64)
        model = EpisodeClassifier.fit(batch, y, required_features=names)
        scores = model.predict(batch)
        order = np.random.default_rng(174).permutation(40)
        assert np.array_equal(scores[order], model.predict(batch.take(order)))
        for i in order:
            assert model.predict(batch.take(np.array([i])))[0] == scores[i]
        x[:, 3] = 54321
        assert np.array_equal(model.predict(batch), scores)
        with pytest.raises(ValueError, match="Feature names"):
            model.predict(EpisodeBatch(x, mask, tuple(n + "-new" for n in names)))
        with pytest.raises(ValueError, match="binary label"):
            EpisodeClassifier.fit(batch, y + 1, required_features=names)
        mask[3] = False
        with pytest.raises(ValueError, match="No comparable"):
            model.predict(batch)


def test_sensors_preserve_cycle_integrity_and_reject_invalid_data(tmp_path: Path) -> None:
    raw = np.ones((2, 60, len(CHANNELS)))
    raw[:, :, 0] = 160.0
    raw[:, :10, 0] = 190
    raw[0, 20:30, 0] = 190
    before = raw.copy()
    batch, weights = summarize_cycle(raw, CHANNELS)
    assert np.array_equal(raw, before)
    assert batch.feature_names == CHANNELS
    assert np.allclose(weights[0], [0, 0.25, 0, 0.25, 0.25, 0.25])
    assert np.allclose(weights[1], [0, 0.2, 0.2, 0.2, 0.2, 0.2])
    with pytest.raises(ValueError, match="17-channel"):
        summarize_cycle(raw[:, :, :-1], CHANNELS[:-1])
    with pytest.raises(ValueError, match="17-channel"):
        summarize_cycle(raw, CHANNELS[::-1])
    raw[1, 1, 16] = np.nan
    with pytest.raises(ValueError, match="finite"):
        summarize_cycle(raw, CHANNELS)
    bad = tmp_path / "invalid.zip"
    bad.write_bytes(b"wrong archive")
    with pytest.raises(ValueError, match="Digest mismatch"):
        run_hydraulic_replay(bad, tmp_path)


def test_motion_preserves_every_axis() -> None:
    a = np.random.default_rng(31).normal(size=(8, 128, 9))
    assert activity_episodes(a).values.shape == (8, 4, 27)
    with pytest.raises(ValueError, match="nine"):
        activity_episodes(a[:, :, :8])


def test_constant_sensor_is_kept_with_zero_influence() -> None:
    values = np.array([[[0.0, 7.0]], [[1.0, 7.0]], [[3.0, 7.0]], [[4.0, 7.0]]])
    before = values.copy()
    names = ("a", "constant")
    mask = np.ones((4, 1), dtype=bool)
    batch = EpisodeBatch(values, mask, names)
    model = EpisodeClassifier.fit(batch, np.array([0, 0, 1, 1]), required_features=names)
    assert model.weights[2] == 0 and model.center[1] == 7
    assert model.feature_names == names and np.array_equal(values, before)
    assert np.array_equal(
        model.predict(batch),
        model.predict(EpisodeBatch(values + np.array([0.0, 100.0]), mask, names)),
    )
    with pytest.raises(ValueError, match="Feature names"):
        model.predict(EpisodeBatch(values[:, :, :1], mask, ("a",)))


def test_csv_replay_is_order_invariant_and_rejects_overlap(tmp_path: Path) -> None:
    train, test = tmp_path / "train.csv", tmp_path / "test.csv"
    hdr = "episode_id,group_id,segment_id,label,supported,power_W\n"
    train.write_text(hdr + "a,h1,x,0,1,0\nb,h1,x,1,1,10\nb,h1,y,1,0,0\n")
    rows = ["c,h2,x,1,1,9\n", "d,h2,x,0,1,1\n", "c,h2,y,1,1,8\n"]
    test.write_text(hdr + "".join(rows))
    manifest = tmp_path / "channels.json"
    manifest.write_text('["power_W", "unreported"]')
    with pytest.raises(ValueError, match="manifest"):
        run_episode_csv(train, test, tmp_path / "rejected", manifest)
    manifest.write_text('["power_W"]')
    result = run_episode_csv(train, test, tmp_path / "a", manifest)
    assert result["errors"] == 0 and result["evaluation_episodes"] == 2
    test.write_text(hdr + "".join(reversed(rows)))
    again = run_episode_csv(train, test, tmp_path / "b", manifest)
    # Reordering changes the original file digest, never the learned scores.
    assert again.pop("sha256") != result.pop("sha256")
    assert again == result
    assert (tmp_path / "a/episodes.csv").read_bytes() == (tmp_path / "b/episodes.csv").read_bytes()
    test.write_text(hdr + rows[0].replace("h2", "h1"))
    with pytest.raises(ValueError, match="cannot share"):
        run_episode_csv(train, test, tmp_path / "x", manifest)
    test.write_text(hdr + rows[0] * 2)
    with pytest.raises(ValueError, match="Duplicate"):
        run_episode_csv(train, test, tmp_path / "x", manifest)


def test_select_representation_on_independent_training_groups() -> None:
    from siri.observations.episodes import select_representation

    labels = np.array([0, 1] * 10)
    groups = np.repeat([1, 2, 3, 4, 5], 4)
    mask = np.ones((len(labels), 1), dtype=bool)
    useful = EpisodeBatch(labels.astype(float)[:, None, None] * 2 - 1, mask, ("position",))
    flat = EpisodeBatch(np.zeros((len(labels), 1, 1)), mask, ("position",))
    r = select_representation(
        {"a": flat, "b": useful}, labels, groups, required_features=("position",)
    )
    assert r.selected == "b"
    assert r.candidate_for_replication() is r.classifier
    small = select_representation(
        {"b": useful}, labels, groups % 2, required_features=("position",)
    )
    assert small.status == "insufficient_group_diversity"
    with pytest.raises(ValueError, match="multiple groups"):
        small.candidate_for_replication()
    assert r.mean_group_brier["b"] < r.mean_group_brier["a"]
    with pytest.raises(ValueError, match="two training groups"):
        select_representation({"a": flat}, labels, groups * 0, required_features=("position",))
    with pytest.raises(ValueError, match="manifest"):
        select_representation(
            {"all_missing_one": flat}, labels, groups, required_features=("position", "temperature")
        )
