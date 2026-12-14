"""Independent signers, temporary ledgers, and failure probes only."""

import csv
import io
import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
from pathlib import Path
from typing import Any

import pytest
from credit_cases import Town
from sqlalchemy import event

from siri.exchange.settlement import post
from siri.exchange.statements import export_csv
from siri.exchange.workspace import affordable, amount, terms_for
from siri.identity import vault
from siri.identity.records import READ, Data, Denied, sha, sign
from siri.identity.service import Commands, signed_request


class Market:
    def __init__(self, path: Path, units: str = "5"):
        self.url = f"sqlite:///{path}/test.db"
        self.c = Commands(self.url, checkout=True)
        self.t = Town(self.url)
        self.t.start()
        self.users: Data = {}
        self.sessions: Data = {}
        for member in ("marcus", "devon", "learner"):
            profile = vault.create(member, self.c.ledger)
            device = vault.key(profile["device"]).public_key_hex
            profile = vault.advance(
                profile,
                {
                    device: vault.grant(
                        member,
                        READ + ["market.list", "market.order", "market.spend", "inputs.send"],
                        self.c.ledger,
                        "24",
                    )
                },
            )
            self.users[member] = profile
            self.sessions[member] = self.c.execute(
                signed_request(profile, self.c.ledger, "unlock", {})
            )["session"]
            body = {
                "purpose": "siri.membership.v1",
                "owner": profile["chain"][-1]["body"]["owner"],
                "key": self.t.keys[member].public_key_hex,
                "member": member,
                "ledger": self.c.ledger,
            }
            self.run(
                member,
                "link",
                member=member,
                consent=sign(vault.key(profile["root"]), body),
                proof=sign(self.t.keys[member], body),
            )
        self.c.trusted = {("devon", "marcus"), ("learner", "marcus")}
        # An unposted claim reserves 2 credits plus the reviewer fee within the 100 backed.
        pending = self.t.ledger.quote(self.t.order("expected", "storage", qty=2000))
        assert pending.reward == "2"
        self.t.ledger.fund(self.t.terms(pending))
        self.post("escrow:fixture", str(100 - Fraction(pending.total)), "marcus")
        # Simulate two historical credits. These are transfers, never verified hardware readings.
        self.post("devon", "12", resource="compute")
        self.post("devon", "6", resource="storage")
        self.publish("repair-01", units)

    def publish(self, listing: str, units: str) -> None:
        self.run(
            "marcus",
            "publish",
            id=listing,
            revision=1,
            previous="",
            title="Repair",
            category="repair",
            unit="visit",
            price="15",
            increment="1",
            stock=units,
            delivery="On site",
            evidence="Signed job report",
            fallback="Refund",
            expires=int(time.time()) + 3600,
            audience="community",
        )

    def post(
        self, to: str, qty: str, source: str = "escrow:fixture", *, resource: str = "fixture"
    ) -> None:
        with self.c.factory.begin() as db:
            post(
                db,
                entry=secrets.token_hex(12),
                kind="SpendSavings",
                amount=Fraction(qty),
                source=source,
                destination=to,
                resource=resource,
                units="1",
                verifier="fixture",
                proof={"temporary": True},
            )

    def admit_devices(self) -> None:
        from siri.node.network import admit, connection_terms

        with self.c.factory.begin() as db:
            for member, profile in self.users.items():
                device = vault.key(profile["device"]).public_key_hex
                admit(db, member, connection_terms("workspace", self.c.ledger, device))

    def run(self, user: str, op: str, **args: Any) -> Data:
        return self.c.execute(
            signed_request(self.users[user], self.c.ledger, op, args, sid=self.sessions[user])
        )

    def prepare(
        self, order: str = "repair-001", buyer: str = "devon", listing: str = "repair-01"
    ) -> Data:
        with self.c.factory() as db:
            first = terms_for(db, listing, buyer, "1", "12", order, 1, "")
            last = terms_for(db, listing, buyer, "1", "15", order, 2, sha(first))
        self.run(buyer, "round", action="offer", terms=first)
        with pytest.raises(Denied):
            self.run(buyer, "round", action="accept", terms=first)
        self.run("marcus", "round", action="counter", terms=last)
        with pytest.raises(Denied):
            self.run(buyer, "round", action="accept", terms=first)
        self.run(buyer, "round", action="accept", terms=last)
        review = self.run(buyer, "review", order=order)
        assert review["maximum"] == "15" and review["remaining"] == "3"
        p = self.users[buyer]
        proof = sign(
            vault.key(p["root"]),
            {
                "purpose": "siri.debit.v1",
                "terms": last,
                "device": vault.key(p["device"]).public_key_hex,
                "head": sha(p["chain"][-1]),
                "nonce": secrets.token_hex(18),
                "expires": int(time.time()) + 90,
                "available": "18",
            },
        )
        return signed_request(
            p, self.c.ledger, "settle", {"order": order, "debit": proof}, sid=self.sessions[buyer]
        )


def test_signed_exchange_and_recovery(tmp_path: Path) -> None:
    m = Market(tmp_path)
    before = m.run("devon", "statement")
    assert (before["available"], before["pending"], before["personal_escrow"]) == ("18", "2", "0")
    assert m.t.ledger.audit_conservation().total_escrow_balances_exact == "82"
    req = m.prepare()
    proof = req["proof"]["body"]["args"]["debit"]
    from copy import deepcopy

    for key in (
        "seller",
        "ledger",
        "delivery",
        "version",
        "fallback",
        "quantity",
        "total",
        "fee",
        "mode",
        "nonce",
    ):
        changed = deepcopy(proof)
        t = changed["body"]["terms"]
        (t["listing"] if key in t["listing"] else changed["body"] if key == "nonce" else t)[key] = (
            "changed"
        )
        with pytest.raises(Denied):
            m.run("devon", "settle", order="repair-001", debit=changed)
    m.c.checkout = False
    with pytest.raises(Denied):
        m.c.execute(req)
    m.c.checkout = True
    engine = m.c.factory.kw["bind"]
    # Include signed observations, owner approvals and the review journal in the crash sweep.
    for n in range(1, 101):
        writes: list[str] = []

        def crash(
            connection: Any,
            cursor: Any,
            sql: str,
            *args: Any,
            writes: list[str] = writes,
            n: int = n,
        ) -> None:
            if sql.startswith(("INSERT", "UPDATE", "DELETE")):
                writes.append(sql)
                if len(writes) == n:
                    raise RuntimeError("crash")

        event.listen(engine, "after_cursor_execute", crash)
        try:
            receipt = m.c.execute(req)
            break
        except RuntimeError as exc:
            assert str(exc) == "crash"
        finally:
            event.remove(engine, "after_cursor_execute", crash)
        assert m.run("devon", "statement")["available"] == "18"
        assert m.run("marcus", "market")["listings"][0]["left"] == "5"
    else:
        pytest.fail("Did not reach an uninterrupted checkout")
    assert len(writes) >= 6
    assert Commands(m.url).execute(req) == receipt
    assert receipt["remaining"] == "3" and receipt["stock"]["left"] == "4"
    assert m.run("marcus", "statement")["available"] == "15"
    assert m.run("devon", "statement")["pending"] == "2"
    assert m.t.ledger.audit_conservation().total_escrow_balances_exact == "82"
    assert m.run("devon", "statement")["available"] == "3"
    assert m.t.ledger.audit_conservation().strict_conservation_holds
    m.run("devon", "delivery", order="repair-001", event="disputed", reference="Missing")
    m.run("marcus", "delivery", order="repair-001", event="refunded", reference="Approved")
    assert m.run("marcus", "receipt", order="repair-001")["receipt"] == receipt
    assert m.run("devon", "statement")["available"] == "18"
    assert m.t.ledger.audit_conservation().strict_conservation_holds


@pytest.mark.parametrize("independent", [True, False])
def test_races(tmp_path: Path, independent: bool) -> None:
    m = Market(tmp_path, "1" if independent else "5")
    if independent:
        m.post("learner", "18")
    else:
        m.publish("repair-02", "5")
    a = m.prepare()
    b = m.prepare(
        "repair-002",
        "learner" if independent else "devon",
        "repair-01" if independent else "repair-02",
    )

    def attempt(req: Data) -> str:
        try:
            return str(m.c.execute(req)["remaining"])
        except Denied as e:
            return e.code

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(attempt, [a, b])) == [
            "3",
            "conflict" if independent else "insufficient",
        ]
    if not independent:
        assert m.run("devon", "statement")["available"] == "3"
        assert sorted(i["left"] for i in m.run("marcus", "market")["listings"]) == ["4", "5"]
    assert m.run("marcus", "statement")["available"] == "15"
    assert m.t.ledger.audit_conservation().strict_conservation_holds


def test_paging_and_canonical_units(tmp_path: Path) -> None:
    m = Market(tmp_path)
    for _ in range(23):
        m.post("devon", "1/3")
    snap = m.run("devon", "statement")
    m.post("devon", "1")
    args = {"snapshot": snap["snapshot"], "offset": snap["next"], "format": "json"}
    end = m.run("devon", "statement", **args)
    assert len(snap["lines"]) == 20 and len(end["lines"]) == 5
    assert end["lines"][-1]["balance"] == snap["available"]
    lines = snap["lines"] + end["lines"]
    assert len({x["id"] for x in lines}) == len(lines)
    assert sum(Fraction(x["delta"]) for x in lines) == Fraction(snap["closing"]) - Fraction(
        snap["opening"]
    )
    exported = m.run("devon", "statement", snapshot=snap["snapshot"], offset=0, format="csv")
    assert [r["id"] for r in csv.DictReader(io.StringIO(exported["csv"]))] == [
        x["id"] for x in lines
    ]
    with pytest.raises(Denied):
        m.run("marcus", "statement", **args)
    malformed: list[Any] = ["00", "1.0", "4/2", "-1", "0", "2/0", "1e1", "1/1", "5 ", True]
    for x in malformed:
        with pytest.raises(Denied):
            amount(x)
    assert affordable("18", "1/2", "100", "1") == "36"
    assert affordable("18", "1/3", "100", "1") == "54"
    assert affordable("18", "1/3", "3/4", "1/2") == "1/2"


def test_csv_neutralizes_spreadsheet_commands() -> None:
    text = ["=1+1", " +1", "  -2+3", "@SUM(A1)", "\tdata", "\rstart", "\nmore", 'x,"y']
    row = dict(
        zip(
            ["at", "id", "kind", "resource", "units", "delta", "balance", "receipt"],
            text,
            strict=True,
        )
    )
    header, cells = csv.reader(io.StringIO(export_csv([row])))
    assert header == list(row)
    assert cells == ["'" + x for x in text[:-1]] + [text[-1]]


def test_private_guide_earnings_exclude_transfers(tmp_path: Path) -> None:
    market = Market(tmp_path)
    result = market.run("devon", "guide-status", view="statement")
    assert result["monthly"] == "0" and result["available"] == "18"
    assert "lines" not in result and "member" not in result
    with pytest.raises(Denied):
        market.run("learner", "guide-status", view="statement", member="devon")


def test_private_guide_counts_accepted_knowledge_once_per_utc_month(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import timedelta

    from siri.provenance import utc_now

    market = Market(tmp_path)
    town = market.t
    market.post("marcus", "18")
    q = town.ledger.quote(town.order())
    town.ledger.fund(town.terms(q))
    assert market.run("devon", "guide-status", view="statement")["monthly"] == "0"
    receipt = town.accept(q, town.delivery(q))
    assert town.ledger.accept("one", receipt) == town.ledger.accept("one", receipt) == "paid"
    result = market.run("devon", "guide-status", view="statement")
    assert result["monthly"] == result["earned"] == q.reward
    assert Fraction(result["available"]) == 18 + Fraction(q.reward)
    assert result["cost"] is None
    assert market.run("learner", "guide-status", view="statement")["monthly"] == "0"
    future = utc_now() + timedelta(days=32)
    monkeypatch.setattr("siri.identity.local_status.utc_now", lambda: future)
    after = market.run("devon", "guide-status", view="statement")
    assert after["monthly"] == "0" and after["earned"] == q.reward
