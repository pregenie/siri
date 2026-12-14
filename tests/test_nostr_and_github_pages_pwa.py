"""Tests for official BIP-340 Schnorr vectors, AES-256-GCM Nostr bridge & GitHub Pages PWA."""

from __future__ import annotations

import secrets
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography.exceptions import InvalidTag
from typer.testing import CliRunner

from siri.cli import app
from siri.node.export_pwa import export_github_pages_pwa
from siri.node.nostr_transport import (
    DEFAULT_PUBLIC_NOSTR_RELAYS,
    NostrHomeNodeBridge,
    NostrKeyPair,
    bip340_pubkey_from_priv,
    bip340_sign,
    bip340_verify,
    build_encrypted_nostr_event,
    decrypt_aes256_gcm,
    encrypt_aes256_gcm,
    verify_and_decrypt_nostr_event,
)
from siri.node.pairing import PhonePairingManager


def test_official_bip340_schnorr_test_vectors() -> None:
    """Verify exact compliance with official BIP-340 test vectors 0 and 1."""
    # BIP-340 Vector 0
    sec0 = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000003")
    pub0 = bytes.fromhex("F9308A019258C31049344F85F89D5229B531C845836F99B08601F113BCE036F9")
    aux0 = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000000")
    msg0 = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000000")
    sig0 = bytes.fromhex(
        "E907831F80848D1069A5371B402410364BDF1C5F8307B0084C55F1CE2DCA8215"
        "25F66A4A85EA8B71E482A74F382D2CE5EBEEE8FDB2172F477DF4900D310536C0"
    )
    assert bip340_pubkey_from_priv(sec0) == pub0
    assert bip340_sign(msg0, sec0, aux_rand=aux0) == sig0
    assert bip340_verify(msg0, pub0, sig0) is True

    # BIP-340 Vector 1
    sec1 = bytes.fromhex("B7E151628AED2A6ABF7158809CF4F3C762E7160F38B4DA56A784D9045190CFEF")
    pub1 = bytes.fromhex("DFF1D77F2A671C5F36183726DB2341BE58FEAE1DA2DECED843240F7B502BA659")
    aux1 = bytes.fromhex("0000000000000000000000000000000000000000000000000000000000000001")
    msg1 = bytes.fromhex("243F6A8885A308D313198A2E03707344A4093822299F31D0082EFA98EC4E6C89")
    sig1 = bytes.fromhex(
        "6896BD60EEAE296DB48A229FF71DFE071BDE413E6D43F917DC8DCF8C78DE3341"
        "8906D11AC976ABCCB20B091292BFF4EA897EFCB639EA871CFA95F6DE339E4B0A"
    )
    assert bip340_pubkey_from_priv(sec1) == pub1
    assert bip340_sign(msg1, sec1, aux_rand=aux1) == sig1
    assert bip340_verify(msg1, pub1, sig1) is True
    # Tampered message fails verification
    assert bip340_verify(msg0, pub1, sig1) is False


def test_aes256_gcm_and_encrypted_nostr_github_pages_zero_leakage_flow(tmp_path: Path) -> None:
    db_url = f"sqlite:///{tmp_path / 'nostr_home.db'}"
    home_nkp = NostrKeyPair()
    phone_nkp = NostrKeyPair()
    ch_key = secrets.token_hex(32)
    wrong_key = secrets.token_hex(32)

    # AES-256-GCM confidentiality & tamper rejection
    blob = encrypt_aes256_gcm({"secret": "gold"}, ch_key)
    assert "gold" not in blob
    assert decrypt_aes256_gcm(blob, ch_key) == {"secret": "gold"}
    with pytest.raises(InvalidTag):
        decrypt_aes256_gcm(blob, wrong_key)

    # 1. Host creates GitHub Pages #fragment QR URL -> ZERO secrets in query string!
    pairing = PhonePairingManager(db_url)
    ch = pairing.create_challenge(
        host_node_id="ship-node-0",
        pwa_url="https://example-org.github.io/siri",
        nostr_relays=list(DEFAULT_PUBLIC_NOSTR_RELAYS),
        nostr_pubkey_hex=home_nkp.pubkey_hex,
        channel_key_hex=ch_key,
    )
    parsed = urlparse(ch.phone_connect_url)
    assert parsed.query == ""  # Never transmitted to GitHub Pages servers!
    frag = parse_qs(parsed.fragment)
    assert frag["code"][0] == ch.challenge_code
    assert frag["key"][0] == ch_key
    assert frag["npub"][0] == home_nkp.pubkey_hex
    assert "wss://relay.damus.io" in frag["nrelays"][0]

    # 2. Phone encrypts `pair_claim` as a NIP-01 Nostr event -> relay sees ONLY ciphertext!
    bridge = NostrHomeNodeBridge(
        database_url=db_url,
        nostr_keypair=home_nkp,
        channel_key_hex=ch_key,
        host_node_id="ship-node-0",
    )
    pair_evt = build_encrypted_nostr_event(
        sender_keypair=phone_nkp,
        recipient_pubkey_hex=home_nkp.pubkey_hex,
        payload={
            "kind": "command",
            "request_id": "req-pair",
            "action": "pair_claim",
            "params": {
                "challenge_code": ch.challenge_code,
                "phone_device_id": "iphone-cruise",
                "phone_label": "Cruise Safari",
            },
        },
        channel_key_hex=ch_key,
    )
    assert ch.challenge_code not in pair_evt.content
    assert "pair_claim" not in pair_evt.content

    pair_reply_evt = bridge.handle_incoming_event(pair_evt)
    assert pair_reply_evt is not None
    # Replay of same event ID is ignored
    assert bridge.handle_incoming_event(pair_evt) is None

    pair_reply = verify_and_decrypt_nostr_event(pair_reply_evt, channel_key_hex=ch_key)
    assert pair_reply is not None and pair_reply["ok"] is True
    phone_token = pair_reply["result"]["token"]
    assert phone_token.startswith("siri_ph_")
    from network_fixtures import verify_fixture

    from siri.node.network import fingerprint

    verify_fixture(db_url, "device", ch.pairing_id, fingerprint(phone_token))

    # 3. Phone sends encrypted opt_in and pool_submit over Nostr
    opt_evt = build_encrypted_nostr_event(
        sender_keypair=phone_nkp,
        recipient_pubkey_hex=home_nkp.pubkey_hex,
        payload={
            "kind": "command",
            "request_id": "req-opt",
            "action": "opt_in",
            "phone_token": phone_token,
            "params": {
                "owner_id": "philip",
                "node_id": "ship-node-0",
                "max_ram_gb": 8.0,
                "max_disk_gb": 10.0,
            },
        },
        channel_key_hex=ch_key,
    )
    opt_rep = bridge.handle_incoming_event(opt_evt)
    assert opt_rep is not None
    opt_dec = verify_and_decrypt_nostr_event(opt_rep, channel_key_hex=ch_key)
    assert opt_dec is not None and opt_dec["ok"] is True
    assert opt_dec["result"]["state"] == "Ready"

    # 4. Revoke phone -> encrypted withdraw command is REJECTED!
    assert pairing.revoke_phone(phone_device_id="iphone-cruise") == 1
    wd_evt = build_encrypted_nostr_event(
        sender_keypair=phone_nkp,
        recipient_pubkey_hex=home_nkp.pubkey_hex,
        payload={
            "kind": "command",
            "request_id": "req-wd",
            "action": "withdraw",
            "phone_token": phone_token,
            "params": {"node_id": "ship-node-0"},
        },
        channel_key_hex=ch_key,
    )
    wd_rep = bridge.handle_incoming_event(wd_evt)
    assert wd_rep is not None
    wd_dec = verify_and_decrypt_nostr_event(wd_rep, channel_key_hex=ch_key)
    assert wd_dec is not None and wd_dec["ok"] is False


def test_github_pages_pwa_export_and_cli(tmp_path: Path) -> None:
    out_dir = tmp_path / "gh_docs"
    res = export_github_pages_pwa(out_dir)
    for fname in ("index.html", "manifest.json", "sw.js", "favicon.png", "logo.jpeg", ".nojekyll"):
        assert fname in res.files_written
        assert (out_dir / fname).exists()
    html = (out_dir / "classic.html").read_text(encoding="utf-8")
    assert 'src="./logo.jpeg"' in html
    assert "sendViaNostr" not in html
    assert "new WebSocket" not in html
    assert "classicRequest" in html

    runner = CliRunner()
    cli_dir = tmp_path / "cli_docs"
    r = runner.invoke(app, ["node", "export-pwa", "--out-dir", str(cli_dir)])
    assert r.exit_code == 0, r.stdout
    assert (cli_dir / "index.html").exists()
