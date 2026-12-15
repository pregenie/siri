"""Signed contact consent and bounded ciphertext mailboxes. No plaintext or session keys."""

from __future__ import annotations

import ipaddress
import os
import re
import time
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException, Request
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from siri.crypto_gate.participation import serialize
from siri.identity.records import Data, Denied, fields, require, sha, strict, verify
from siri.node import network
from siri.storage.database import create_session_factory
from siri.storage.models import WorkspaceItem
from siri.storage.participation import DeviceRisk

if TYPE_CHECKING:
    from siri.identity.service import Principal

GRANT = "messages.exchange"
TTL = 7 * 86400
BATCH = 12
MAIL = "dm-mail"
PUSH = "siri.message.v1"
PULL = "siri.inbox.v1"
ROOM = "dm-link"


def identifier(value: object, size: int = 64) -> None:
    require(isinstance(value, str) and re.fullmatch(f"[a-f0-9]{{{size}}}", value), "Invalid ID")


def live(value: object, seconds: int) -> None:
    now = int(time.time())
    require(type(value) is int and now < value <= now + seconds, "Expired or invalid time", "stale")


def ciphertext(packet: Data) -> None:
    fields(packet, "type", "body")
    require(
        type(packet["type"]) is int
        and packet["type"] in (0, 1)
        and isinstance(packet["body"], str)
        and re.fullmatch(r"[a-zA-Z0-9+/]{32,16384}", packet["body"]),
        "Invalid encrypted message",
    )


def contact(db: Session, p: Principal, args: Data) -> Data:
    from siri.identity.service import items, put, row

    fields(args, "invite", "reply")
    a, b = args["invite"], args["reply"]
    invite = verify(a, purpose="siri.message.invite.v1")
    reply = verify(b, purpose="siri.message.reply.v1")
    fields(invite, "purpose", "route", "ledger", "expires", "identity", "prekey")
    fields(reply, "purpose", "route", "ledger", "expires", "identity", "invite", "hello")
    require(reply["invite"] == sha(a) and reply["expires"] == invite["expires"], "Wrong invitation")
    live(invite["expires"], 86400 + 120)
    ciphertext(reply["hello"])
    require(reply["hello"]["type"] == 0, "Expected an Olm pre-key message")
    for value in (invite["identity"], invite["prekey"], reply["identity"]):
        require(
            isinstance(value, str) and re.fullmatch(r"[a-zA-Z0-9+/]{43}", value),
            "Invalid contact key",
        )
    for card in (invite, reply):
        identifier(card["route"])
        identifier(card["ledger"], 32)
    require(a["public"] != b["public"] and invite["route"] != reply["route"], "Self contact")
    if p.device == b["public"]:
        a, b = b, a
    mine, other = a["body"], b["body"]
    require(a["public"] == p.device and mine["ledger"] == p.ledger, "Wrong device")
    route = mine["route"]
    record = {
        "device": p.device,
        "peer": other["route"],
        "remote": other["ledger"],
        "contact": b["public"],
        "binding": sha(args),
    }
    existing = row(db, ROOM, route)
    if existing:
        require(
            existing.subject == p.owner and existing.data == record, "Contact closed or changed"
        )
    else:
        links = items(db, ROOM, p.owner)
        require(len(links) < 256, "Contact limit reached")
        require(
            not any(
                link.data["contact"] == b["public"] and link.data.get("blocked") for link in links
            ),
            "Device blocked",
        )
        put(db, ROOM, [route], p.owner, record)
    return {"connected": True}


def validate(document: Data, sending: bool) -> Data:
    body = verify(document, purpose=PUSH if sending else PULL)
    fields(
        body,
        "purpose",
        "source",
        "target",
        "peer",
        "expires",
        *(("id", "packet") if sending else ("ack",)),
    )
    identifier(body["source"], 32)
    identifier(body["target"], 32)
    identifier(body["peer"])
    live(body["expires"], TTL + 120 if sending else 150)
    if sending:
        identifier(body["id"], 32)
        ciphertext(body["packet"])
    else:
        require(isinstance(body["ack"], list) and len(body["ack"]) <= 64, "Invalid receipts")
        for ack in body["ack"]:
            identifier(ack)
    return body


def queue(db: Session, document: Data, sending: bool) -> Data:
    """Return only one direction of one approved contact. Retire content on durable receipt."""
    from siri.identity.service import items, put, row

    body = document["body"]
    route, peer = document["public"], body["peer"]
    target = body["target"] if sending else body["source"]
    recipient, sender = (peer, route) if sending else (route, peer)
    box = sha({"ledger": target, "recipient": recipient, "sender": sender})
    now = int(time.time())
    db.execute(
        delete(WorkspaceItem).where(
            WorkspaceItem.kind == MAIL, WorkspaceItem.data["until"].as_integer() <= now
        )
    )
    if sending:
        key = [box, body["id"]]
        digest = sha(document)
        existing = row(db, MAIL, *key)
        if existing:
            require(existing.data["digest"] == digest, "Message ID conflict", "conflict")
        else:
            total = db.scalar(
                select(func.count()).select_from(WorkspaceItem).where(WorkspaceItem.kind == MAIL)
            )
            require(total is not None and total < 20000, "Queue full", "unreachable")
            outstanding = db.scalar(
                select(func.count())
                .select_from(WorkspaceItem)
                .where(
                    WorkspaceItem.kind == MAIL,
                    WorkspaceItem.data["sender"].as_string() == body["source"],
                )
            )
            require(
                outstanding is not None and outstanding < 1024, "Sender queue full", "unreachable"
            )
            records = items(db, MAIL, box)
            require(sum("doc" in r.data for r in records) < 128, "Inbox full", "unreachable")
            put(
                db,
                MAIL,
                key,
                box,
                {
                    "digest": digest,
                    "sender": body["source"],
                    "until": body["expires"],
                    "doc": document,
                },
            )
        return {"queued": digest}
    messages: list[Data] = []
    for item in items(db, MAIL, box):
        if "doc" not in item.data:
            continue
        if item.data["digest"] in body["ack"]:
            item.data = {k: item.data[k] for k in ("digest", "until")}
        elif len(messages) < BATCH:
            messages.append(item.data["doc"])
    return {"messages": messages}


def receive(db: Session, ledger: str, document: Data) -> Data:
    from siri.identity.service import row

    body = validate(document, True)
    link = row(db, ROOM, body["peer"])
    require(
        link
        and not link.data.get("blocked")
        and body["target"] == ledger
        and link.data["peer"] == document["public"]
        and link.data["remote"] == body["source"],
        "Contact unavailable",
    )
    assert link
    head = row(db, "head", link.subject)
    require(head and not head.data.get("frozen"), "Contact unavailable")
    assert head
    event = row(db, "authority", link.subject, str(head.data["length"] - 1))
    require(event and not event.data["body"]["pending"], "Contact unavailable")
    assert event
    device = link.data["device"]
    grant = event.data["body"]["devices"].get(device)
    require(
        grant
        and grant["expires"] > time.time()
        and GRANT in grant["scopes"]
        and grant["audience"] == ledger,
        "Contact unavailable",
    )
    risk = db.get(DeviceRisk, device)
    require(not risk or not risk.suspended, "Contact unavailable")
    try:
        network.verify(db, "workspace", ledger, device)
    except PermissionError as exc:
        raise Denied("Contact unavailable") from exc
    return queue(db, document, True)


def dispatch(db: Session, p: Principal, op: str, args: Data) -> Data:
    from siri.identity.service import items, row

    p.scope(GRANT)
    if op == "message-connect":
        return contact(db, p, args)
    fields(args, "route" if op == "message-block" else "document")
    route = args["route"] if op == "message-block" else args["document"]["public"]
    identifier(route)
    link = row(db, ROOM, route)
    require(link and link.subject == p.owner and link.data["device"] == p.device, "Unknown contact")
    assert link
    if op == "message-block":
        for other in items(db, ROOM, p.owner):
            if other.data["contact"] == link.data["contact"]:
                other.data = {**other.data, "blocked": True}
        return {"blocked": True}
    require(not link.data.get("blocked"), "Contact blocked")
    sending = op == "message-send"
    doc = args["document"]
    body = validate(doc, sending)
    require(
        body["source"] == p.ledger
        and body["target"] == link.data["remote"]
        and body["peer"] == link.data["peer"],
        "Wrong contact",
    )
    local = body["target"] == p.ledger
    if sending and local:
        return {**receive(db, p.ledger, doc), "via": "local"}
    result = {} if sending else queue(db, doc, False)
    if not local:
        result["_forward"] = True
    return result


def post(origin: str, path: str, doc: Data, *, relay: bool) -> Data:
    """Operator-pinned literal IP only. The contact file can never supply a URL."""
    try:
        host = urlsplit(origin).hostname
        if not host or "%" in host or not network.secure_origin(origin):
            raise ValueError
        ipaddress.ip_address(host)
        with (
            httpx.Client(
                trust_env=False,
                timeout=4,
                follow_redirects=False,
                event_hooks=network.session_hooks(origin, relay=relay),
            ) as client,
            client.stream("POST", origin.rstrip("/") + path, json=doc) as response,
        ):
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes(chunk_size=16384):
                data.extend(chunk)
                if len(data) > 262144:
                    raise ValueError
            return strict(bytes(data), 262144)
    except (httpx.HTTPError, ValueError, OSError, RecursionError) as exc:
        raise Denied("Message route unavailable", "unreachable") from exc


def forward(doc: Data, result: Data) -> Data:
    """Perform network I/O only after the signed operation commits and releases the DB lock."""
    relay = os.environ.get("SIRI_MESSAGE_RELAY", "")
    body = doc["body"]
    if body["purpose"] == PUSH:
        direct = network.message_origin(body["target"])
        for origin, path, via in (
            (direct, "/api/messages/deliver", "direct"),
            (relay, "/relay/messages/send", "relay"),
        ):
            if origin:
                try:
                    response = post(origin, path, doc, relay=via == "relay")
                    if response.get("queued") == sha(doc):
                        return {"queued": sha(doc), "via": via}
                except Denied:
                    continue
        raise Denied("No verified route available. Kept in your outbox.", "unreachable")
    if relay:
        try:
            remote = post(relay, "/relay/messages/poll", doc, relay=True)
            batch = remote["messages"]
            require(isinstance(batch, list) and len(batch) <= BATCH, "Invalid relay batch")
            for item in batch:
                b = validate(item, True)
                require(
                    item["public"] == body["peer"]
                    and b["peer"] == doc["public"]
                    and b["source"] == body["target"]
                    and b["target"] == body["source"],
                    "Unexpected relay packet",
                )
            result["messages"].extend(batch)
        except (ValueError, KeyError, TypeError, AttributeError):
            result["relayOffline"] = True
    return result


async def packet(request: Request) -> Data:
    length = request.headers.get("content-length", "")
    if (
        not length.isdecimal()
        or len(length) > 5
        or int(length) > 20000
        or "transfer-encoding" in request.headers
        or request.headers.get("content-type") != "application/json"
    ):
        raise HTTPException(400, "Invalid message")
    return strict(await request.body(), 20000)


def install_inbox(app: FastAPI, database_url: str, ledger: str) -> None:
    factory = create_session_factory(database_url)

    def accept(doc: Data) -> Data:
        with factory.begin() as db:
            serialize(db)
            return receive(db, ledger, doc)

    @app.post("/api/messages/deliver")
    async def deliver(request: Request) -> Data:
        try:
            return await run_in_threadpool(accept, await packet(request))
        except (PermissionError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise HTTPException(403, "Contact unavailable") from None


def install_relay(app: FastAPI) -> None:
    url = os.environ.get("SIRI_MESSAGE_RELAY_DB")
    if not url:
        return
    factory = create_session_factory(url)

    def exchange(doc: Data, mailbox: str, sending: bool) -> Data:
        body = validate(doc, sending)
        require(mailbox == body["source"], "Wrong mailbox")
        with factory.begin() as db:
            serialize(db)
            return queue(db, doc, sending)

    @app.post("/relay/messages/{action}")
    async def transport(action: str, request: Request) -> Data:
        try:
            require(action in ("send", "poll"), "Invalid operation")
            return await run_in_threadpool(
                exchange, await packet(request), request.state.mailbox, action == "send"
            )
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError):
            raise HTTPException(403, "Message unavailable") from None
