"""Pipe a local producer into SIRI. Run python -m siri.live.feed --help."""

from __future__ import annotations

import argparse
import math
import os
import sys
import time
from collections.abc import Iterator
from datetime import timedelta
from uuid import uuid4

import httpx
from pydantic import TypeAdapter

from siri.live.schema import (
    BlockRef,
    LiveInput,
    MediaPacket,
    Name,
    Note,
    Receipt,
    Sensor,
    decode_media,
    decode_observation,
)
from siri.observations.streams import SignalBlock, StreamIngestionStore
from siri.provenance import utc_now


def from_block(block: SignalBlock) -> Sensor:
    """Lossless one-scalar adapter. Never choose a channel or average a raw waveform silently."""
    if len(block.values) != 1 or len(block.values[0]) != 1:
        raise ValueError("Supply one scalar per block or provide an explicit feature adapter.")
    if any(t.tzinfo is None for t in (block.sample_start, block.sample_end, block.available_at)):
        raise ValueError("Explicit time zones required.")
    if not math.isfinite(block.timing_error_s) or not math.isfinite(block.sample_rate_hz):
        raise ValueError("Invalid sensor timing.")
    if block.available_at + timedelta(seconds=block.timing_error_s) > utc_now():
        raise ValueError("Block is not yet available.")
    digest = block.compute_digest()
    if block.content_digest and block.content_digest != digest:
        raise ValueError("Block digest mismatch.")
    StreamIngestionStore().ingest(block)
    value = block.values[0][0]
    degraded = (
        not block.quality_flags
        or any(q != "ok" for q in block.quality_flags)
        or block.valid_mask == [False]
        or block.timing_error_s > 0
    )
    return Sensor(
        kind="sensor",
        source=block.stream_id,
        session=block.boot_id,
        sequence=block.sequence,
        at=block.sample_end,
        value=value,
        unit=block.unit,
        quality="missing" if value is None else "degraded" if degraded else "ok",
        block_ref=BlockRef(record_id=block.record_id, digest=digest),
    )


def inputs(args: argparse.Namespace) -> Iterator[LiveInput | MediaPacket]:
    session = args.session or uuid4().hex
    if args.format == "load":
        for i in range(args.count):
            if i:
                time.sleep(1)
            yield Sensor(
                kind="sensor",
                source=args.source or "load-1m",
                session=session,
                sequence=args.start + i,
                value=os.getloadavg()[0],
                unit="1",
                at=utc_now(),
            )
        return
    for i, line in enumerate(sys.stdin, start=args.start):
        if args.format == "jsonl":
            yield decode_observation.validate_json(line)
        elif args.format == "media":
            yield decode_media.validate_json(line)
        elif args.format == "block":
            yield from_block(SignalBlock.model_validate_json(line))
        elif args.format == "text":
            yield Note(
                kind="text",
                source=args.source or "operator",
                session=session,
                sequence=i,
                text=line.rstrip("\r\n"),
            )
        else:
            value = None if line.strip() == "null" else float(line)
            yield Sensor(
                kind="sensor",
                source=args.source,
                session=session,
                sequence=i,
                value=value,
                unit=args.unit,
                quality="missing" if value is None else "ok",
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("room", help="Local observation room")
    parser.add_argument("--port", type=int, default=8420)
    parser.add_argument(
        "--format",
        choices=["text", "value", "jsonl", "block", "load", "media"],
        default="jsonl",
        help="One input per line, or sample this host's one-minute load average.",
    )
    parser.add_argument("--source")
    parser.add_argument("--unit")
    parser.add_argument("--session", help="Stable producer boot ID for retries")
    parser.add_argument(
        "--start", type=int, default=0, help="Initial sequence for generated inputs"
    )
    parser.add_argument(
        "--count", type=int, default=10, help="Number of load samples (one per second)"
    )
    args = parser.parse_args()
    if args.format == "value" and not (args.source and args.unit):
        parser.error("Values require --source and --unit.")
    try:
        room = TypeAdapter(Name).validate_python(args.room)
        from siri.node.network import session_hooks

        origin = f"http://127.0.0.1:{args.port}"
        with httpx.Client(trust_env=False, timeout=10, event_hooks=session_hooks(origin)) as client:
            for item in inputs(args):
                endpoint = "media" if args.format == "media" else "events"
                response = client.post(
                    f"http://127.0.0.1:{args.port}/api/live/{room}/{endpoint}",
                    json=item.model_dump(mode="json"),
                )
                response.raise_for_status()
                receipt = Receipt.model_validate_json(response.content)
                print(receipt.model_dump_json(), flush=True)
                if receipt.status.startswith("quarantined"):
                    parser.exit(1, "Stream quarantined. Check session, sequence and source.\n")
    except (ValueError, OverflowError, httpx.HTTPError) as exc:
        parser.exit(1, f"Live feed stopped ({type(exc).__name__}). Check input and local node.\n")


if __name__ == "__main__":
    main()
