"""CLI for individual workloads and usage queries."""
import argparse
import json
import os
import sys
from pathlib import Path

from .db import connect
from .events import EventStore
from .executors import FunctionExecutor, ModelExecutor, PodExecutor
from .ids import new_id
from .models import MODELS

SITE_ID = "site_01900000-0000-7000-8000-000000000001"
NODE_ID = "node_01900000-0000-7000-8000-000000000001"


def open_store():
    db = connect()
    store = EventStore(db, os.getenv("SITE_ID", SITE_ID), os.getenv("NODE_ID", NODE_ID))
    return db, store


def ensure_customer(db, name: str) -> str:
    with db.conn.transaction():
        db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (name,))
        rows = db.query("SELECT id FROM customers WHERE name=%s ORDER BY id LIMIT 1", (name,))
        if rows:
            return rows[0]["id"]
        cid = new_id("customer")
        db.execute("INSERT INTO customers (id,name) VALUES (%s,%s)", (cid, name))
    return cid


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="grid-metering")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="initialize the local ledger")
    i = sub.add_parser("inference", help="run one model query")
    i.add_argument("prompt")
    i.add_argument("--max-tokens", type=int, default=48)
    i.add_argument("--model", choices=MODELS)
    i.add_argument("--context-size", type=int, default=4096)
    i.add_argument("--temperature", type=float, default=0.0)
    i.add_argument("--seed", type=int)
    f = sub.add_parser("function", help="run one trusted Python handler")
    f.add_argument("file", type=Path)
    f.add_argument("--input", type=json.loads, default=None)
    f.add_argument("--timeout", type=float, default=120)
    pod = sub.add_parser("pod", help="simulate one pod lease")
    pod.add_argument("--seconds", type=float, default=3)
    pod.add_argument("--image", default="python:3.14-slim")
    for command in (i, f, pod):
        command.add_argument("--customer", required=True, help="customer name")
    sub.add_parser("events", help="list recent events as JSON")
    args = p.parse_args(argv)

    if args.cmd == "init":
        db = connect()
        try:
            db.init_schema()
        finally:
            db.close()
        return 0

    db, store = open_store()
    try:
        if args.cmd in ("inference", "function", "pod"):
            customer = ensure_customer(db, args.customer)
            if args.cmd == "inference":
                ev = ModelExecutor(store).query(customer, args.prompt, max_tokens=args.max_tokens,
                    model=args.model, context_size=args.context_size,
                    temperature=args.temperature, seed=args.seed)
                print(json.dumps(ev, indent=2, ensure_ascii=False))
                return int(ev["type"] == "inference.failed")
            if args.cmd == "function":
                ev = FunctionExecutor(store).run(customer, args.file.read_text(),
                    args.input, timeout_seconds=args.timeout)
                print(json.dumps(ev, indent=2, ensure_ascii=False))
                return int(ev["type"] == "function.failed")
            events = PodExecutor(store).lease(customer, seconds=args.seconds, image=args.image)
            print(json.dumps(events, indent=2, ensure_ascii=False))
            return 0
        if args.cmd == "events":
            print(json.dumps(store.list(limit=50), indent=2, ensure_ascii=False))
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
