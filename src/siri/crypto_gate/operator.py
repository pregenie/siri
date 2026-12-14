"""Local operator and witness commands. No network enrollment or key custody."""

import json
from pathlib import Path

import typer

from siri.config import get_settings
from siri.crypto_gate import participation as gate
from siri.crypto_gate.primitives import SignedEnvelope
from siri.storage.database import create_session_factory
from siri.storage.participation import Admission, PrincipalPin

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
            "source_sha256": source_sha256,
            "observed": observed,
            "method": method,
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
        typer.echo(gate.history(db, actor, context).model_dump_json())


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
