"""Independent loopback servers on separate temporary databases, never production peers."""

from __future__ import annotations

import multiprocessing
import os
import socket
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from test_workspace_exchange import Market

from siri.identity import vault
from siri.identity.records import Data, sign
from siri.identity.service import signed_request


def serve(url: str, sock: socket.socket, config: dict[str, str], stop: Any) -> None:
    import threading

    from siri.node.server import create_node_app

    for key in ("SIRI_CATALOG_TRUST", "SIRI_INVENTORY_KEY"):
        os.environ.pop(key, None)
    os.environ.update(config)
    server = uvicorn.Server(
        uvicorn.Config(create_node_app(database_url=url), log_level="warning", access_log=False)
    )

    def shutdown() -> None:
        stop.wait()
        server.should_exit = True

    threading.Thread(target=shutdown, daemon=True).start()
    server.run(sockets=[sock])


@contextmanager
def node(m: Market, **options: str) -> Iterator[httpx.Client]:
    ctx = multiprocessing.get_context("spawn")
    stop = ctx.Event()
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        proc = ctx.Process(target=serve, args=(m.url, s, options, stop))
        proc.start()
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}/api/v2/", trust_env=False) as c:
                for _ in range(200):
                    try:
                        status = c.get("status")
                        assert status.json() == {"ledger": m.c.ledger, "checkout": False}
                        break
                    except httpx.ConnectError:
                        assert proc.is_alive()
                        time.sleep(0.05)
                else:
                    raise TimeoutError("Local fixture node did not start")
                yield c
        finally:
            stop.set()
            proc.join(8)
            if proc.is_alive():
                proc.terminate()
                proc.join()
            assert proc.exitcode == 0


def call(client: httpx.Client, m: Market, member: str, op: str, **args: Any) -> Data:
    request = signed_request(m.users[member], m.c.ledger, op, args, sid=m.sessions[member])
    r = client.post("command", json=request, headers={"X-SIRI-Workspace": "1"})
    assert r.status_code == 200, r.text
    return dict(r.json())


def test_two_process_partition_and_reconnect(tmp_path: Path) -> None:
    seller = Market(tmp_path / "seller")
    town = Market(tmp_path / "peer")
    seller.admit_devices()
    town.admit_devices()
    secret = vault.seed()
    origin = tmp_path / "origin"
    trust = tmp_path / "pins"
    vault.write(origin, {"inventory_seed": secret})
    vault.write(trust, {seller.c.ledger: vault.key(secret).public_key_hex})
    assert town.c.ledger != seller.c.ledger

    def bundle(c: httpx.Client) -> Data:
        req = {"id": "repair-01", "audience": town.c.ledger}
        preview = call(c, seller, "marcus", "feed-preview", **req)
        signature = sign(vault.key(seller.users["marcus"]["device"]), preview["body"])
        return call(c, seller, "marcus", "feed-export", **req, signature=signature)

    with node(town, SIRI_CATALOG_TRUST=str(trust)) as peer:
        with node(seller, SIRI_INVENTORY_KEY=str(origin)) as c:
            delta = bundle(c)
            assert not any(
                word in str(delta)
                for word in (
                    "session",
                    "owner",
                    "marcus",
                    "delivery",
                    "reference",
                    "receipt",
                    "balance",
                )
            )
            assert call(peer, town, "devon", "sync", **delta)["accepted"] == 1
            assert peer.get("listings").status_code == 401
            assert c.get("listings").status_code == 401
        # Issuer has stopped. A matching local listing ID never makes a remote order local.
        found = call(peer, town, "devon", "market")
        assert found["remote"][0]["discovery_only"] and len(found["listings"]) == 1
        assert call(peer, town, "devon", "statement")["available"] == "18"
        with node(seller, SIRI_INVENTORY_KEY=str(origin)) as restarted:
            current = call(restarted, seller, "marcus", "market")["listings"][0]
            call(restarted, seller, "marcus", "withdraw", id="repair-01", digest=current["digest"])
            tombstone = bundle(restarted)
            assert call(peer, town, "devon", "sync", **tombstone)["accepted"] == 1
            assert call(peer, town, "devon", "sync", **delta)["ignored"] == 1
            assert call(peer, town, "devon", "market")["remote"] == []
        assert call(peer, town, "devon", "statement")["available"] == "18"
