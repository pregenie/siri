"""Label provenance, restart, privacy and bounded storage on the real journal."""

from pathlib import Path

import pytest

from siri.live.journal import Journal
from siri.live.schema import EventLabel, Question, Sensor
from siri.node.rehearsal import paired_client
from siri.node.server import create_node_app

API = "/api/live/rig"
READING = Sensor(source="p1", sequence=1, session="boot", kind="sensor", value=42, unit="kPa")
REPORT = EventLabel(
    source="operator",
    session="boot",
    sequence=1,
    kind="label",
    target=1,
    label="pump stopped",
    certainty="Observed",
)


def test_review_does_not_mutate_observation_or_enter_prompt(tmp_path: Path) -> None:
    journal = Journal(tmp_path / "labels.db")
    journal.accept("rig", READING)
    journal.accept("rig", READING.model_copy(update={"sequence": 2, "value": 99}))
    receipt, _ = journal.accept("rig", REPORT)
    assert receipt.cursor == 3
    assert journal.accept("rig", REPORT)[0].status == "duplicate_idempotent"
    with pytest.raises(ValueError, match="this room"):
        journal.accept("other", REPORT)
    with pytest.raises(ValueError, match="this room"):
        journal.accept("rig", REPORT.model_copy(update={"sequence": 2, "target": 3}))
    stale = REPORT.model_copy(update={"sequence": 2, "certainty": "Retracted"})
    with pytest.raises(ValueError, match="changed"):
        journal.accept("rig", stale)
    journal.accept("rig", stale.model_copy(update={"replaces": 3}))
    journal.close()
    journal = Journal(tmp_path / "labels.db")
    state = journal.snapshot("rig")
    assert state["sensors"][0]["input"]["value"] == 99
    assert state["timeline"][0]["input"]["value"] == 42
    assert [r["input"]["certainty"] for r in state["labels"]] == ["Observed", "Retracted"]
    assert (
        state["labels"][0]["view"]["target_digest"] == state["labels"][1]["view"]["target_digest"]
    )
    _, evidence = journal.accept(
        "rig",
        Question(
            source="user",
            sequence=1,
            session="boot",
            kind="question",
            text="What changed?",
        ),
    )
    assert [e["input"]["kind"] for e in evidence] == ["sensor"]
    journal.close()


def test_api_storage_pressure_preserves_history(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_node_app(database_url=f"sqlite:///{tmp_path / 'test.db'}")
    with paired_client(app) as c:
        url = API + "/events"
        assert c.post(url, json=READING.model_dump()).is_success
        assert c.post(url, json=REPORT.model_dump()).is_success
        before = c.get(API + "/state").json()
        assert len(before["labels"]) == 1
        assert before["storage"]["limit"] == 512 * 1024**2
        monkeypatch.setattr("siri.live.journal.shutil.disk_usage", lambda path: LowDisk())
        assert c.post(url, json=REPORT.model_dump()).json()["status"] == "duplicate_idempotent"
        assert c.post(url, json={**READING.model_dump(), "sequence": 2}).status_code == 507
        after = c.get(API + "/state").json()
        assert after["storage"]["paused"]
        assert after["timeline"] == before["timeline"]


class LowDisk:
    free = 1


def test_database_limit_and_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from siri.live.journal import StorageFull
    from siri.live.schema import Note

    monkeypatch.setenv("SIRI_LIVE_MAX_MIB", "1")
    path = tmp_path / "bounded.db"
    journal = Journal(path)
    with pytest.raises(StorageFull):
        for sequence in range(1024):
            journal.accept(
                "rig",
                Note(kind="text", text="a" * 2048, session="b", source="test", sequence=sequence),
            )
    before = journal.snapshot("rig")
    journal.close()
    assert path.stat().st_size <= 1024**2
    again = Journal(path)
    assert again.snapshot("rig")["timeline"] == before["timeline"]
    again.close()


def test_owner_pack_inventory_is_only_a_plan(tmp_path: Path) -> None:
    from siri.identity import vault
    from siri.identity.capability_plan import pack
    from siri.identity.records import READ, Denied, authority
    from siri.identity.service import Commands, signed_request
    from siri.pool.schema import StandingPolicy
    from siri.pool.state_machine import PoolScheduler

    url = f"sqlite:///{tmp_path / 'placement.db'}"
    commands = Commands(url)
    profile = vault.create("Owner", commands.ledger)
    owner = authority(profile["chain"])["owner"]
    key = vault.key(profile["device"]).public_key_hex
    pool = PoolScheduler(url)
    ref, size = pack("speech")
    policy = StandingPolicy(
        site_id="oak",
        allowed_data_classes=["site_private"],
        allowed_workload_classes=["siri.live.speech"],
        cached_model_refs=[ref],
    )
    policies: list[tuple[str, dict[str, object]]] = [
        ("known", {}),
        ("foreign", {}),
        ("offline", {}),
        ("other", {"site_id": "b"}),
        ("stale", {"cached_model_refs": ["other"]}),
        ("public", {"allowed_data_classes": ["public"]}),
        ("no_work", {"allowed_workload_classes": []}),
        ("small", {"disk_quota_gb": 0.001}),
    ]
    for device, changes in policies:
        pool.enroll_device(
            device_id=device,
            owner_id="someone" if device == "foreign" else owner,
            hardware_class="laptop",
            available=device != "offline",
            policy=policy.model_copy(update=changes),
        )
    sid = commands.execute(signed_request(profile, commands.ledger, "unlock", {}))["session"]
    args = {"task": "speech", "site": "oak"}
    with pytest.raises(Denied):
        commands.execute(signed_request(profile, commands.ledger, "capability-plan", args, sid=sid))
    grant = vault.grant("Owner", READ + ["resources.offer"], commands.ledger)
    profile = vault.advance(profile, {key: grant})
    sid = commands.execute(signed_request(profile, commands.ledger, "unlock", {}))["session"]
    result = commands.execute(
        signed_request(profile, commands.ledger, "capability-plan", args, sid=sid)
    )
    assert result["bytes"] == size and result["ref"] == ref
    assert [x["device"] for x in result["candidates"]] == ["known"]
    for bad in [{"site": ""}, {"task": "unknown"}, {"readings": "private"}]:
        with pytest.raises(Denied):
            commands.execute(
                signed_request(
                    profile, commands.ledger, "capability-plan", {**args, **bad}, sid=sid
                )
            )


def test_microphone_label_links_to_derived_audio_only(tmp_path: Path) -> None:
    import base64

    app = create_node_app(database_url=f"sqlite:///{tmp_path / 'audio.db'}")
    with paired_client(app) as c:
        audio = {
            "kind": "audio",
            "source": "mic",
            "session": "test",
            "sequence": 1,
            "sample_rate": 16000,
            "pcm16": base64.b64encode(bytes(32000)).decode(),
        }
        assert c.post(API + "/media", json=audio).is_success
        assert c.post(API + "/events", json=REPORT.model_dump()).is_success
        state = c.get(API + "/state").json()
        assert state["labels"][0]["view"]["about_source"] == "mic"
        assert state["labels"][0]["input"]["target"] == state["media"][0]["cursor"]
        assert "pcm16" not in state["media"][0]["input"]
        assert "pcm16" not in state["labels"][0]["view"]
