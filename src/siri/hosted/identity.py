"""Hosted login proves key possession without sending the passphrase or private key."""

from __future__ import annotations

import json
import re

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from fastapi import HTTPException, Request
from pydantic import Field
from starlette.concurrency import run_in_threadpool

from siri.node.network import trusted

from .store import (
    HEX,
    PREVIEW_ACCOUNTS,
    Data,
    Store,
    Strict,
    canonical,
    check,
    digest,
    now,
    post,
    uid,
)


class Name(Strict):
    name: str = Field(pattern=r"^[a-z0-9][a-z0-9._-]{2,47}$")


class Login(Name):
    nonce: str = Field(pattern=HEX)
    owner: str = Field(pattern=HEX)
    signature: str = Field(pattern=r"^[a-f0-9]{128}$")
    box: dict[str, str] | None = None


def verify(owner: str, signature: str, body: Data) -> None:
    try:
        Ed25519PublicKey.from_public_bytes(bytes.fromhex(owner)).verify(
            bytes.fromhex(signature), canonical(body)
        )
    except (InvalidSignature, ValueError) as exc:
        raise HTTPException(401, "Invalid device proof") from exc


def challenge(store: Store, name: str) -> Data:
    nonce = uid()
    with store.db() as db:
        db.execute("DELETE FROM challenges WHERE expiry<=?", (now(),))
        db.execute("DELETE FROM sessions WHERE expiry<=?", (now(),))
        db.execute("INSERT INTO challenges VALUES(?,?,?)", (nonce, name, now() + 120))
        row = db.execute("SELECT box FROM accounts WHERE name=?", (name,)).fetchone()
        return {
            "nonce": nonce,
            "box": json.loads(row[0]) if row else None,
            "trial": store.cfg.trial,
        }


def login(store: Store, proof: Login) -> Data:
    with store.db() as db:
        check(
            db.execute(
                "DELETE FROM challenges WHERE nonce=? AND name=? AND expiry>?",
                (proof.nonce, proof.name, now()),
            ).rowcount,
            "Request another challenge",
            401,
        )
    verify(
        proof.owner,
        proof.signature,
        {
            "purpose": "siri.public.login.v1",
            "origin": store.cfg.origin,
            "nonce": proof.nonce,
            "name": proof.name,
            "box": proof.box,
        },
    )
    token = uid()
    with store.db() as db:
        row = db.execute("SELECT owner FROM accounts WHERE name=?", (proof.name,)).fetchone()
        if proof.box is not None:
            if store.cfg.preview:
                check(
                    db.execute("SELECT count(*) FROM accounts").fetchone()[0] < PREVIEW_ACCOUNTS,
                    "The preview is full. Existing accounts can still sign in.",
                    429,
                )
            check(
                not row
                and not db.execute(
                    "SELECT 1 FROM accounts WHERE owner=?", (proof.owner,)
                ).fetchone(),
                "Account already exists",
                409,
            )
            check(
                len(canonical(proof.box)) < 3000
                and proof.box.get("kind") == "public-key"
                and bool(re.fullmatch("[0-9a-f]{64,1024}", proof.box.get("ciphertext", ""))),
                "Expected a sealed signing key",
            )
            db.execute(
                "INSERT INTO accounts(owner,name,box,created) VALUES(?,?,?,?)",
                (proof.owner, proof.name, json.dumps(proof.box), now()),
            )
            if store.cfg.trial:
                post(db, proof.owner, 1000, "Local trial only", "trial:" + proof.owner)
        else:
            check(row and row[0] == proof.owner, "Sign-in failed", 401)
        db.execute(
            "INSERT INTO sessions VALUES(?,?,?)",
            (digest(token.encode()), proof.owner, now() + 3600),
        )
    return {"token": token}


def admitted(store: Store, owner: str) -> bool:
    if store.cfg.preview:
        return False
    return store.cfg.trial or trusted("workspace", store.cfg.origin, owner)


async def signed(request: Request) -> str:
    store: Store = request.app.state.store
    token = request.headers.get("authorization", "").removeprefix("Bearer ")
    check(re.fullmatch(HEX, token), "Sign in to Sifris Public", 401)
    sid = digest(token.encode())
    nonce = request.headers.get("x-nonce", "")
    check(re.fullmatch(HEX, nonce), "Invalid nonce")
    body = await request.body()
    with store.db() as db:
        row = db.execute(
            "SELECT owner,expiry FROM sessions WHERE id=? AND expiry>?", (sid, now())
        ).fetchone()
        check(row, "Session expired. Sign in again.", 401)
        owner: str = row[0]
        verify(
            owner,
            request.headers.get("x-proof", ""),
            {
                "purpose": "siri.public.request.v1",
                "origin": store.cfg.origin,
                "path": request.url.path,
                "query": request.url.query,
                "session": sid,
                "nonce": nonce,
                "body": digest(body),
            },
        )
        check(
            db.execute(
                "INSERT OR IGNORE INTO challenges VALUES(?,?,?)", ("used:" + nonce, owner, row[1])
            ).rowcount,
            "Request already received",
            409,
        )
    request.state.sid = sid
    return owner


async def authorized(request: Request) -> str:
    owner = await signed(request)
    check(
        await run_in_threadpool(admitted, request.app.state.store, owner),
        "Your public account is awaiting independent approval.",
        403,
    )
    return owner


async def chat_user(request: Request) -> str:
    if request.app.state.store.cfg.preview:
        return await signed(request)
    return await authorized(request)
