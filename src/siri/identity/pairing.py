"""Offline file/QR enrolment. Exchange signed public documents, never a root or passphrase."""

import secrets
import time

from siri.identity.records import Data, authority, fields, require, sha, sign, verify
from siri.identity.vault import advance, grant, key, seed


def invite(profile: Data, ledger: str, *, personal: bool = False) -> Data:
    state = authority(profile["chain"])
    require(not state["pending"], "Reconcile first")
    return sign(
        key(profile["root"]),
        {
            "purpose": "siri.invite.v1",
            "owner": state["owner"],
            "head": sha(profile["chain"][-1]),
            "ledger": ledger,
            "expires": int(time.time()) + 300,
            "challenge": secrets.token_hex(32),
            "scopes": ["jobs.read", "profile.read"] + (["personal.compute"] if personal else []),
        },
    )


def respond(invitation: Data) -> tuple[str, Data]:
    body = verify(invitation, purpose="siri.invite.v1")
    require(time.time() < body["expires"] <= time.time() + 301, "Expired invitation")
    device = seed()
    return device, sign(key(device), {"purpose": "siri.pair.v1", "invitation": invitation})


def approve(profile: Data, response: Data, comparison: str) -> Data:
    body = verify(response, purpose="siri.pair.v1")
    fields(body, "purpose", "invitation")
    state = authority(profile["chain"])
    inv = verify(body["invitation"], state["root"], "siri.invite.v1")
    require(
        inv["owner"] == state["owner"]
        and inv["head"] == sha(profile["chain"][-1])
        and time.time() < inv["expires"]
        and secrets.compare_digest(comparison, sha(response)[:12])
        and not state["pending"]
        and response["public"] not in state["devices"],
        "Invalid pairing, comparison failed or challenge already used",
    )
    return advance(
        profile,
        {
            **state["devices"],
            response["public"]: grant(
                "Paired device", inv["scopes"], inv["ledger"], duration=86400
            ),
        },
    )
