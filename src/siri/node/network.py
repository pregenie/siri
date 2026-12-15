"""Per-destination system sessions. No fallback to anonymous network access."""

from __future__ import annotations

import hashlib
import json
import os
import time
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import TypeVar
from urllib.parse import urlsplit

import httpx
from fastapi import HTTPException, Request
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from siri.crypto_gate import participation as gate
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, DecisionIndex


def _settings(variable: str, *, private: bool = False) -> dict[str, object]:
    """Reload on every use so an operator can expire or revoke a session immediately."""
    try:
        path = Path(os.environ[variable])
        if private and (path.stat().st_mode & 0o077 or path.is_symlink()):
            return {}
        data = json.loads(path.read_bytes())
        return data if isinstance(data, dict) else {}
    except (OSError, KeyError, ValueError):
        return {}


def _active_session(origin: str) -> dict[str, object]:
    entry = _settings("SIRI_NETWORK_SESSIONS", private=True).get(origin)
    if isinstance(entry, dict):
        expires = entry.get("expires")
        if type(expires) is int and expires > time.time():
            return entry
    return {}


def message_origin(ledger: str) -> str:
    """Only local operator configuration can select the direct delivery origin."""
    origin = _settings("SIRI_MESSAGE_ROUTES").get(ledger)
    return origin if isinstance(origin, str) else ""


def destination_headers(url: str, *, relay: bool = False) -> dict[str, str]:
    """A node login is never forwarded to an unrelated peer, redirect or relay."""
    if not secure_origin(url):
        return {}
    entry = _active_session(url.rstrip("/"))
    token = entry.get("relay" if relay else "node")
    if not isinstance(token, str) or not 32 <= len(token) <= 256:
        return {}
    return {"Authorization": "Bearer " + token} if relay else {"X-SIRI-Phone-Token": token}


def relay_login(request: Request) -> str:
    """Accept only operator-issued, expiring sessions bound to one mailbox."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer" and 32 <= len(token) <= 256:
        digest = hashlib.sha256(token.encode()).hexdigest()
        grant = _settings("SIRI_RELAY_SESSIONS").get(digest)
        if isinstance(grant, dict):
            mailbox, expires = grant.get("mailbox"), grant.get("expires")
            if (
                isinstance(mailbox, str)
                and mailbox
                and type(expires) is int
                and expires > time.time()
            ):
                if not trusted("mailbox", mailbox, digest):
                    raise HTTPException(403, "Mailbox trust needs verification.")
                return mailbox
    raise HTTPException(401, "Sign in to this relay.")


def require_mailbox(request: Request, mailbox: str) -> None:
    if request.state.mailbox != mailbox:
        raise HTTPException(403, "This session belongs to a different mailbox.")


def connection_terms(channel: str, endpoint: str, credential: str) -> dict[str, str]:
    return {"channel": channel, "endpoint": endpoint, "credential": credential}


def admit(db: Session, actor: str, terms: dict[str, str]) -> None:
    """Operator-only. Review the exact endpoint and credential fingerprint off-band."""
    channel = terms["channel"]
    if channel not in {"node", "device", "relay", "mailbox", "workspace", "service", "sender"}:
        raise ValueError("Unknown connection type")
    decision = gate.require(db, "connect", "network/" + channel, {actor: None}, terms)
    stored = db.get(Admission, decision.digest)
    if not stored:
        raise gate.Held("No admission receipt")
    gate.revalidate(db, stored)
    db.merge(DecisionIndex(terms=gate.digest(terms), admission=decision.digest))


def verify(db: Session, channel: str, endpoint: str, credential: str) -> None:
    key = gate.digest(connection_terms(channel, endpoint, credential))
    index = db.get(DecisionIndex, key)
    decision = db.get(Admission, index.admission) if index else None
    if not decision or (
        decision.intent.get("action") != "connect"
        or decision.intent.get("context") != "network/" + channel
        or decision.intent.get("terms_sha256") != key
        or len(decision.intent.get("parties", {})) != 1
    ):
        raise gate.Held("Connection needs independent verification")
    gate.revalidate(db, decision)


@lru_cache(maxsize=4)
def _factory(url: str) -> sessionmaker[Session]:
    return create_session_factory(url)


def trusted(channel: str, endpoint: str, credential: str, database_url: str = "") -> bool:
    url = database_url or os.environ.get("SIRI_NETWORK_TRUST_DB")
    if not url:
        return False
    try:
        with _factory(url)() as db:
            verify(db, channel, endpoint, credential)
        return True
    except (gate.Held, ValueError, KeyError, SQLAlchemyError):
        return False


def fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def external_session(url: str, *, relay: bool = False, token: str = "") -> dict[str, str]:
    headers = destination_headers(url, relay=relay)
    kind = "relay" if relay else "node"
    if token:
        headers = {"X-SIRI-Phone-Token": token}
    if not headers or (token and not 32 <= len(token) <= 256) or not secure_origin(url):
        raise httpx.ConnectError("A secure destination and a signed-in system are required.")
    secret = headers.get("X-SIRI-Phone-Token") or headers["Authorization"].removeprefix("Bearer ")
    if not trusted(kind, url.rstrip("/"), fingerprint(secret)):
        raise httpx.ConnectError("Destination trust is missing or expired.")
    return headers


def secure_origin(url: str) -> bool:
    parts = urlsplit(url)
    return bool(
        parts.hostname
        and parts.username is None
        and not parts.query
        and not parts.fragment
        and parts.path in ("", "/")
        and (
            parts.scheme == "https"
            or (parts.scheme == "http" and parts.hostname in {"127.0.0.1", "::1"})
        )
    )


def service_access(url: str) -> None:
    """External providers require a verified operator session. Never forward its secret."""
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    if parts.hostname in {"127.0.0.1", "::1", "localhost"} and parts.username is None:
        return
    entry = _active_session(origin)
    if secure_origin(origin) and entry:
        secret = entry.get("service")
        if (
            isinstance(secret, str)
            and len(secret) >= 32
            and trusted("service", origin, fingerprint(secret))
        ):
            return
    raise httpx.ConnectError("External service needs a verified session.")


_Client = TypeVar("_Client")


def in_process(client: _Client) -> _Client:  # noqa: UP047 - Python 3.11
    """Only in-memory dispatch can substitute for an authenticated connection."""
    from fastapi.testclient import TestClient

    from siri.node.rehearsal import LockedTestClient

    if isinstance(client, LockedTestClient) and isinstance(client.inner, TestClient):
        return client
    if isinstance(client, TestClient) or (
        isinstance(client, httpx.Client)
        and isinstance(client._transport, httpx.MockTransport)
        and not any(client._mounts.values())
    ):
        return client
    raise httpx.ConnectError("Use the verified network client for remote connections.")


def session_hooks(
    origin: str, *, relay: bool = False
) -> dict[str, list[Callable[[httpx.Request], None]]]:
    def authorize(request: httpx.Request) -> None:
        target = httpx.URL(origin)
        if (request.url.scheme, request.url.host, request.url.port) != (
            target.scheme,
            target.host,
            target.port,
        ):
            raise httpx.ConnectError("Unexpected destination.")
        request.headers.update(external_session(origin, relay=relay))

    return {"request": [authorize]}


def provider_request(request: httpx.Request) -> None:
    service_access(str(request.url))
