"""Local operator and witness commands. No network enrollment or key custody."""

import json
from pathlib import Path

import typer

from siri.config import get_settings
from siri.crypto_gate import constitution as law
from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import SignedEnvelope
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, Directive, PrincipalPin

app = typer.Typer(help="Enroll independent sources and review signed action evidence locally.")


@app.command()
def pin(actor: str, public: str, controller: str, origin: str, scope: str = "") -> None:
    """Pin a locally vetted party. Only witnesses need a verification scope."""
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        gate.pin(db, actor, public, controller, origin, scope)


@app.command()
def revoke(actor: str) -> None:
    """Withdraw local authority without deleting any previous receipt."""
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        person = db.get(PrincipalPin, actor)
        if not person:
            raise typer.BadParameter("No enrolled identity")
        person.active = False


@app.command()
def attest(
    key: Path,
    intent: Path,
    source_sha256: str,
    method: str,
    verdict: str,
    observed: int,
    terms: Path | None = None,
    lineage: list[str] | None = None,
) -> None:
    """Sign a reviewed intent with the original observation time in Unix seconds."""
    from siri.node.mesh import load_or_create_node_keypair

    if not key.is_file():
        raise typer.BadParameter("Existing witness key required")
    kp = load_or_create_node_keypair(key)
    body = json.loads(intent.read_bytes())
    if body.get("policy") != gate.POLICY:
        raise typer.BadParameter("Review the exact held intent")
    reviewed = json.loads(terms.read_bytes()) if terms else body.get("outcome")
    if not isinstance(reviewed, dict) or gate.digest(reviewed) != body.get("terms_sha256"):
        raise typer.BadParameter("Provide the exact original terms as --terms for verification")
    observation = gate.Attestation.model_validate(
        {
            "purpose": "siri.observation.v1",
            "witness": kp.key_id,
            "claim": gate.digest(body),
            "statement": gate.statement(body),
            "source_sha256": source_sha256,
            "observed": observed,
            "method": method,
            "lineage": lineage or [],
            "verdict": verdict,
        }
    )
    typer.echo(kp.sign_payload(observation.model_dump()).model_dump_json())


@app.command("import")
def import_proof(document: Path) -> None:
    """Import a signed independent observation."""
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        gate.observe(db, SignedEnvelope.model_validate_json(document.read_bytes()))


@app.command()
def outcome(actor: str, context: str, reference: str, state: str) -> None:
    """Propose or record a witnessed prior outcome, failure, dispute or remedy."""
    from pydantic import TypeAdapter

    try:
        with create_session_factory(get_settings().resolved_database_url()).begin() as db:
            gate.serialize(db)
            gate.outcome(
                db, actor, context, reference, TypeAdapter(gate.Verdict).validate_python(state)
            )
    except gate.Held as exc:
        typer.echo(
            json.dumps({"status": "HeldForEvidence", "reason": exc.reason, "intent": exc.intent})
        )
        raise typer.Exit(2) from exc


@app.command()
def history(actor: str, context: str) -> None:
    """Recompute an actor's local activity-specific history from signed events."""
    with create_session_factory(get_settings().resolved_database_url())() as db:
        from siri.crypto_gate.graduation import ceiling

        profile = gate.history(db, actor, context)
        tier, maximum = ceiling(profile)
        typer.echo(json.dumps(dict(**profile.model_dump(), tier=tier, ceiling=maximum)))


@app.command()
def receipt(claim: str) -> None:
    """Inspect an admission without exposing witness documents or private keys."""
    with create_session_factory(get_settings().resolved_database_url())() as db:
        record = db.get(Admission, claim)
        if not record:
            raise typer.BadParameter("No successful decision for claim")
        typer.echo(
            json.dumps(
                {
                    "intent": record.intent,
                    "assessed": record.assessed,
                    "observations": record.observations,
                    "profiles": record.profiles,
                }
            )
        )


@app.command("policy-info")
def policy_info(schema: bool = False) -> None:
    """Report local protocol readiness or the complete document schemas."""
    if schema:
        typer.echo(
            json.dumps(
                {"policy": law.Policy.model_json_schema(), "commands": law.ORDER.json_schema()}
            )
        )
        return
    with create_session_factory(get_settings().resolved_database_url())() as db:
        typer.echo(json.dumps(law.status(db)))


@app.command()
def prepare(document: Path) -> None:
    """Complete a proposal with the local chain, version and validity defaults. Never sign here."""
    import secrets

    data = json.loads(document.read_bytes())
    if not isinstance(data, dict):
        raise typer.BadParameter("Provide an object")
    with create_session_factory(get_settings().resolved_database_url())() as db:
        data.setdefault("issued", law.now())
        if data.get("kind") == "policy":
            old = law.head(db, "policy")
            data.setdefault("previous", law.previous(db, "policy"))
            data.setdefault("revision", old.body["revision"] + 1 if old else 1)
            data.setdefault("network", old.body["network"] if old else secrets.token_hex(32))
            data.setdefault("expires", data["issued"] + 30 * law.DAY)
            data.setdefault("revoked", old.body["revoked"] if old else [])
            data.setdefault("suspensions", old.body["suspensions"] if old else {})
            data.setdefault("reinstatements", {})
            data.setdefault("protocol", law.PROTOCOL)
            data.setdefault("constitution", law.CONSTITUTION)
            data.setdefault("build", law.build_digest())
            data.setdefault("rules", law.POLICY)
            typer.echo(law.Policy.model_validate(data).model_dump_json())
            return
        active = law.current(db)
        data.setdefault("policy", active.digest)
        data.setdefault("network", active.body["network"])
        lifetime = {"device": 3600, "confirm": 120}.get(str(data.get("kind")), 30 * law.DAY)
        data.setdefault("expires", min(active.body["expires"], data["issued"] + lifetime))
        if data.get("kind") == "device":
            data.setdefault("enrollment", law.previous(db, "enrollment", data["actor"]))
            data.setdefault("protocol", law.PROTOCOL)
            data.setdefault("build", law.build_digest())
            data.setdefault("challenge", secrets.token_hex(32))
        draft = law.ORDER.validate_python({"previous": "0" * 64, **data})
        data.setdefault("previous", law.previous(db, *law.target(draft)))
        typer.echo(law.ORDER.validate_python(data).model_dump_json())


@app.command("fingerprint")
def fingerprint(document: Path) -> None:
    """Calculate the canonical digest for offline comparison or a claim-bound review."""
    typer.echo(law.digest(json.loads(document.read_bytes())))


@app.command("sign")
def sign_directive(key: Path, document: Path) -> None:
    """Sign an already reviewed authorization using an existing local key file."""
    from siri.node.mesh import load_or_create_node_keypair

    if not key.is_file():
        raise typer.BadParameter("Existing signing key required")
    data = json.loads(document.read_bytes())
    if data.get("kind") == "policy":
        law.Policy.model_validate(data)
    else:
        law.ORDER.validate_python(data)
    typer.echo(load_or_create_node_keypair(key).sign_payload(data).model_dump_json())


@app.command("apply-auth")
def apply_authorizations(signatures: list[Path], anchor: str = "") -> None:
    """Verify the supplied envelopes before changing any state on this node."""
    approvals = [SignedEnvelope.model_validate_json(p.read_bytes()) for p in signatures]
    data = approvals[0].payload
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        ref = (
            law.install(db, data, approvals, anchor=anchor)
            if data.get("kind") == "policy"
            else law.apply(db, data, approvals)
        )
    typer.echo(ref)


@app.command("export-policy")
def export_policy(after: int = 0) -> None:
    """Export the signed policy chain for other nodes. Keep the roster within the network."""
    with create_session_factory(get_settings().resolved_database_url())() as db:
        entry = law.head(db, "policy")
        chain = []
        while entry and entry.body["revision"] > after:
            chain.append(entry.signatures)
            entry = db.get(Directive, entry.previous)
        typer.echo(json.dumps(chain[::-1]))


@app.command("sync-policy")
def sync_policy(bundle: Path, anchor: str = "") -> None:
    """Validate a signed chain from the current revision through a supported live release."""
    chain = [
        [SignedEnvelope.model_validate(env) for env in group]
        for group in json.loads(bundle.read_bytes())
    ]
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        ref = law.synchronize(db, chain, anchor=anchor)
    typer.echo(ref)


@app.command("review")
def review(ref: str) -> None:
    """Inspect a signed directive, including the evidence reference and prior decision."""
    with create_session_factory(get_settings().resolved_database_url())() as db:
        event = db.get(Directive, ref) or law.head(db, "case", ref)
        if not event:
            raise typer.BadParameter("Unknown authorization or case")
        typer.echo(
            json.dumps(
                {
                    "digest": event.digest,
                    "body": event.body,
                    "recorded": event.recorded,
                    "approvals": [e["public_key_hex"] for e in event.signatures],
                }
            )
        )


@app.command("exclude")
def exclude(
    actor: str, case_id: str, violation: str, notes: str = "", category: str = "participant"
) -> None:
    """Submit a local exclusion for independent evidence, investigation and journal entry."""
    from pydantic import TypeAdapter

    from siri.crypto_gate.exclusion import ActorCategory, ProvenExclusionRegistry, ViolationKind

    registry = ProvenExclusionRegistry(get_settings().resolved_database_url())
    try:
        result = registry.record_proven_exclusion(
            exclusion_id=case_id,
            actor_id=actor,
            violation_kind=TypeAdapter(ViolationKind).validate_python(violation),
            actor_category=TypeAdapter(ActorCategory).validate_python(category),
            corroborating_observations=None,
            notes=notes,
        )
    except law.Held as exc:
        typer.echo(
            json.dumps({"status": "HeldForEvidence", "reason": exc.reason, "intent": exc.intent})
        )
        raise typer.Exit(2) from exc
    typer.echo(result.model_dump_json())


@app.command("connection")
def connection(actor: str, channel: str, endpoint: str, credential: str) -> None:
    """Review a destination and credential fingerprint, then admit on independent proof."""
    from siri.node.network import admit, connection_terms

    if len(credential) != 64 or any(c not in "0123456789abcdef" for c in credential):
        raise typer.BadParameter("Use a lowercase SHA-256 or device public key, never a token.")
    terms = connection_terms(channel, endpoint, credential)
    with create_session_factory(get_settings().resolved_database_url()).begin() as db:
        gate.serialize(db)
        try:
            admit(db, actor, terms)
        except law.Held as exc:
            if exc.intent:
                typer.echo(json.dumps(exc.intent))
            typer.echo(exc.reason, err=True)
            raise typer.Exit(1) from exc
    typer.echo("Connection admitted. Revalidation is required on each use.")
