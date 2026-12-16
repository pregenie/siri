"""Run the hosted service and manage release distribution outside the web process."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn

from . import library, scheduler
from .service import create_app
from .store import Settings, Store, check, now


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("config", type=Path)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int)
    serve.add_argument("--bind", default="127.0.0.1")
    publish = commands.add_parser("publish")
    publish.add_argument("bundle", type=Path)
    publish.add_argument("artifact", type=Path)
    publish.add_argument("--approval", type=Path)
    rollback = commands.add_parser("rollback")
    rollback.add_argument("track")
    rollback.add_argument("decision", type=Path)
    receive = commands.add_parser("receive")
    receive.add_argument("package", type=Path)
    receive.add_argument("--approval", type=Path)
    commands.add_parser("experiment").add_argument("plan", type=Path)
    award = commands.add_parser("recognize")
    award.add_argument("work")
    award.add_argument("order")
    award.add_argument("acceptance", type=Path)
    commands.add_parser("review")
    commands.add_parser("audit")
    commands.add_parser("training-data").add_argument("output", type=Path)
    commands.add_parser("resume").add_argument("model")
    args = parser.parse_args()
    cfg = Settings.model_validate_json(args.config.read_bytes())
    if args.command == "serve":
        check(not cfg.trial or args.bind == "127.0.0.1", "Trial must be private")
        uvicorn.run(
            create_app(cfg),
            host=args.bind,
            port=args.port or urlsplit(cfg.origin).port or 8450,
            proxy_headers=False,
            access_log=False,
        )
        return
    store = Store(cfg)
    if args.command == "publish":
        print(
            library.publish(
                store, args.bundle, args.artifact, approval=args.approval
            ).model_dump_json()
        )
    elif args.command == "receive":
        print(library.receive(store, args.package, args.approval))
    elif args.command == "recognize":
        from .billing import recognize

        print(recognize(store, args.work, args.order, args.acceptance))
    elif args.command == "rollback":
        print(library.rollback(store, args.track, args.decision))
    elif args.command == "training-data":
        print(scheduler.training_examples(store, args.output))
    elif args.command == "experiment":
        from .worker import Plan, run_once

        print(run_once(store, Plan.model_validate_json(args.plan.read_bytes())))
    elif args.command == "audit":
        scheduler.audit(store)
    elif args.command == "resume":
        with store.db() as db:
            db.execute("UPDATE flags SET held=0,reason=? WHERE model=?", (str(now()), args.model))
    else:
        with store.db() as db:
            for table in ("interests", "proposals", "jobs", "flags", "work"):
                print(json.dumps([dict(r) for r in db.execute("SELECT * FROM " + table)]))


if __name__ == "__main__":
    main()
