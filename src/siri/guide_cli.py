"""Prepare, verify and review local SIRI guidance. No network publication."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import typer

from siri.identity.records import Data, fields, require, sign, strict, verify
from siri.knowledge import Library, Topic, intent, library
from siri.node.mesh import load_or_create_node_keypair
from siri.provenance import sha256_file
from siri.specialization import competency as gate
from siri.specialization.platform import BENCH, DATA
from siri.specialization.platform import prepare as build_data

app = typer.Typer(
    no_args_is_help=True, help="Manage the offline platform guide and local chat adapters."
)
DRAFT = "siri.guide.edit.v1"
REVIEW = "siri.guide.review.v1"


def save(path: Path, data: Data) -> None:
    with path.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")


def checked(book: Library) -> None:
    for t in book.book.topics:
        for q in t.questions:
            if intent(q) or book.find(q) != t:
                raise ValueError(f"Ambiguous guide question under {t.id}")


@app.command()
def check(root: Path = Path(".")) -> None:
    """Check packaged retrieval, source headings and benchmark routing in a checkout."""
    book = library()
    checked(book)
    book.validate_sources(root)
    cases = [json.loads(line) for line in (root / BENCH).read_text(encoding="utf-8").splitlines()]
    for row in cases:
        if intent(row["prompt"]) or book.find(row["prompt"]) != book.by_id.get(row["topic"]):
            raise typer.BadParameter("Bad retrieval for " + row["id"])
    typer.echo(
        f"{book.book.version} · {len(book.by_id)} topics · {len(cases)} routes · {book.digest}"
    )


@app.command()
def prepare(output: Path = DATA) -> None:
    """Build disjoint, reproducible MLX splits from the current release."""
    checked(library())
    library().validate_sources(Path("."))
    typer.echo(json.dumps(build_data(output), indent=2))


@app.command()
def qualify(
    source: Path,
    output: Path,
    activate: bool = False,
    dataset: Path = DATA,
    previous_guide: Path | None = None,
) -> None:
    """Compare checkpoints locally. Only this evaluation can activate a new local adapter."""
    if previous_guide:
        check(Path("."))
    result = gate.qualify(source, output, dataset=dataset, previous_guide=previous_guide)
    for arm in ("baseline", "candidate"):
        typer.echo(arm + " " + json.dumps({k: v for k, v in result[arm].items() if k != "answers"}))
    if not result["passed"]:
        raise typer.Exit(code=1)
    if activate:
        gate.activate(output)
    typer.echo("Local guide qualification passed. Network authorization is separate.")


@app.command()
def disable(model: str) -> None:
    """Roll back to the ordinary model with the built-in guide still available."""
    parent = gate.ROOT / "local" / gate.key(model)
    pin = parent / "active"
    if pin.is_file():
        pin.replace(parent / "disabled")
    typer.echo("Guide adapter inactive. Ordinary chat weights are unchanged.")


@app.command()
def status() -> None:
    """Inspect packaged knowledge and local activations without generating text."""
    from siri.node.engines import capacity, mlx_inventory

    book = library()
    checked(book)
    typer.echo(
        json.dumps(
            {
                "guide": book.book.version,
                "digest": book.digest,
                "topics": len(book.by_id),
                "models": {
                    e.ref: bool(not e.issue and e.path and gate.installed(e.ref, snapshot=e.path))
                    for e in mlx_inventory(capacity())
                },
            },
            indent=2,
        )
    )


def stage(change: Data, root: Path, book: Library) -> Library:
    """Reject stale edits, invalid references and unintentional routing changes."""
    fields(change, "purpose", "parent", "source_hash", "topic", "edit")
    require(change["purpose"] == DRAFT and change["parent"] == book.digest, "Stale or invalid edit")
    topic = Topic.model_validate(change["topic"])
    require(
        type(change["edit"]) is bool and (topic.id in book.by_id) == change["edit"],
        "Check edit target",
    )
    if change["edit"]:
        require(
            set(book.by_id[topic.id].questions) <= set(topic.questions),
            "Existing questions removed",
        )
    version = book.book.version.split(".")
    version[-1] = str(int(version[-1]) + 1)
    topics = {**book.by_id, topic.id: topic}
    updated = Library(
        json.dumps(
            {"version": ".".join(version), "topics": [t.model_dump() for t in topics.values()]},
            indent=2,
            ensure_ascii=False,
        ).encode()
        + b"\n"
    )
    updated.validate_sources(root)
    require(sha256_file(root / topic.source) == change["source_hash"], "Reference changed")
    checked(updated)
    for line in (root / BENCH).read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        require(
            updated.find(row["prompt"]) == updated.by_id.get(row["topic"]),
            "Existing platform question misrouted",
        )
    return updated


@app.command("review-key")
def review_key(path: Path) -> None:
    """Create a dedicated local signing key, printing only the public identifier."""
    if path.exists():
        raise typer.BadParameter("Choose a new private key path")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Keep the key private during creation and never replace a concurrent key.
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        hidden = Path(tmp) / "key"
        kp = load_or_create_node_keypair(hidden, key_id="guide-review")
        hidden.chmod(0o600)
        path.hardlink_to(hidden)
    typer.echo(kp.public_key_hex)


def signed(path: Path, payload: Data) -> Data:
    require(path.is_file() and not path.stat().st_mode & 0o077, "Use a private review key file")
    pair = load_or_create_node_keypair(path)
    require(pair.key_id == "guide-review", "Use a dedicated review key")
    return sign(pair, payload)


@app.command()
def propose(
    gap: Path,
    key: Path,
    output: Path,
    topic_id: str,
    title: str,
    source: str = "",
    section: str = "",
    edit: bool = False,
) -> None:
    """Sign a redacted export after checking its answer and source in the checkout."""
    g = strict(gap.read_bytes())
    fields(g, "kind", "version", "proposal", "question", "source", "section")
    book = library()
    require(
        g["kind"] == "siri.guide.proposal.v1" and g["version"] == book.book.version,
        "Bad draft or version",
    )
    require(
        isinstance(g["question"], str) and 1 <= len(g["question"].strip()) <= 500, "Bad question"
    )
    original = book.by_id.get(topic_id)
    questions = original.questions if original else []
    topic = Topic(
        id=topic_id,
        title=title,
        source=source or g["source"],
        section=section or g["section"],
        answer=g["proposal"],
        questions=list(dict.fromkeys([*questions, g["question"].strip()])),
    )
    root = Path.cwd()
    require((root / topic.source).resolve().is_relative_to(root), "Invalid source")
    body = {
        "purpose": DRAFT,
        "parent": book.digest,
        "source_hash": sha256_file(root / topic.source),
        "topic": topic.model_dump(),
        "edit": edit,
    }
    stage(body, root, book)
    save(output, signed(key, body))


@app.command()
def approve(proposal: Path, key: Path, author_public: str, output: Path, reason: str) -> None:
    """Sign after independent human review against the source and the stated purpose."""
    original = strict(proposal.read_bytes())
    change = verify(original, author_public, DRAFT)
    stage(change, Path.cwd(), library())
    require(12 <= len(reason.strip()) <= 800, "Record the verification performed")
    decision = signed(key, {"purpose": REVIEW, "proposal": original, "reason": reason})
    require(decision["public"] != author_public, "Independent reviewer required")
    save(output, decision)


def reviewed(
    record: Data, author_public: str, reviewer_public: str, root: Path, book: Library
) -> Library:
    require(author_public != reviewer_public, "Independent reviewer required")
    decision = verify(record, reviewer_public, REVIEW)
    fields(decision, "purpose", "proposal", "reason")
    require(
        isinstance(decision["reason"], str) and 12 <= len(decision["reason"].strip()) <= 800,
        "Missing review evidence",
    )
    change = verify(decision["proposal"], author_public, DRAFT)
    return stage(change, root, book)


@app.command("stage-release")
def stage_release(approval: Path, author_public: str, reviewer_public: str, output: Path) -> None:
    """Write a new guide candidate for the normal release process. Never publish automatically."""
    book = reviewed(
        strict(approval.read_bytes()), author_public, reviewer_public, Path.cwd(), library()
    )
    with output.open("x", encoding="utf-8") as f:
        f.write(json.dumps(book.book.model_dump(), indent=2, ensure_ascii=False) + "\n")
    require(sha256_file(output) == book.digest, "Release digest changed")
    typer.echo(f"Staged {book.book.version} · {book.digest}")
