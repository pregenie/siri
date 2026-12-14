"""Blockchain-free HTTP peer-to-peer synchronization for SIRI's signed commitments & receipts."""

from __future__ import annotations

from typing import Any, Protocol

import httpx
from pydantic import BaseModel

from siri.exchange.signed_commitments import (
    CommitmentAuditReport,
    SignedCommitmentStore,
    SignedExchangeRecord,
)
from siri.node.network import in_process, session_hooks


class SyncHttpClient(Protocol):
    """Minimal synchronous HTTP client interface satisfied by httpx.Client and TestClient."""

    def get(self, url: str, *args: Any, **kwargs: Any) -> Any: ...
    def post(self, url: str, *args: Any, **kwargs: Any) -> Any: ...
    def close(self) -> None: ...


class PeerSyncResult(BaseModel):
    """Conclusive result of pulling and independently verifying signed records from a peer node."""

    peer_url: str
    records_fetched: int
    new_records_merged: int
    local_audit: CommitmentAuditReport
    synced_cleanly: bool


def pull_and_sync_from_peer(
    *,
    local_store: SignedCommitmentStore,
    peer_url: str,
    participant_id: str | None = None,
    http_client: SyncHttpClient | None = None,
    timeout_s: float = 10.0,
) -> PeerSyncResult:
    """Fetch signed commitment/receipt records from peer_url/api/p2p/records and merge locally."""
    base = peer_url.rstrip("/")
    url = f"{base}/api/p2p/records"
    params = {"participant_id": participant_id} if participant_id else None
    owned = http_client is None
    client: SyncHttpClient = (
        in_process(http_client)
        if http_client is not None
        else httpx.Client(trust_env=False, event_hooks=session_hooks(base), timeout=timeout_s)
    )
    try:
        resp = client.get(url, params=params)
        resp.raise_for_status()
        payload: dict[str, Any] = resp.json()
    finally:
        if owned:
            client.close()

    raw_records = payload.get("records", [])
    records = [SignedExchangeRecord.model_validate(r) for r in raw_records]
    audit = local_store.sync_records(records)
    return PeerSyncResult(
        peer_url=base,
        records_fetched=len(records),
        new_records_merged=audit.new_records_merged,
        local_audit=audit,
        synced_cleanly=audit.all_verified,
    )


def push_records_to_peer(
    *,
    local_store: SignedCommitmentStore,
    peer_url: str,
    participant_id: str | None = None,
    http_client: SyncHttpClient | None = None,
    timeout_s: float = 10.0,
) -> dict[str, Any]:
    """Push verified local signed records to peer_url/api/p2p/sync for CRDT merge."""
    base = peer_url.rstrip("/")
    url = f"{base}/api/p2p/sync"
    records = [
        r.model_dump(mode="json") for r in local_store.export_records(participant_id=participant_id)
    ]
    owned = http_client is None
    client: SyncHttpClient = (
        in_process(http_client)
        if http_client is not None
        else httpx.Client(trust_env=False, event_hooks=session_hooks(base), timeout=timeout_s)
    )
    try:
        resp = client.post(url, json={"records": records})
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data
    finally:
        if owned:
            client.close()
