import json
import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid7

import psycopg
from psycopg import sql

from grid_metering.db import connect
from grid_metering.events import EventStore
from grid_metering.executors import FunctionExecutor, ModelExecutor, PodExecutor
from grid_metering.ids import is_valid_id, new_id


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.db = connect()
        self.addCleanup(self.db.close)
        self.schema = sql.Identifier("test_" + uuid7().hex)
        self.db.execute(sql.SQL("CREATE SCHEMA {}").format(self.schema))
        self.addCleanup(self.db.execute, sql.SQL("DROP SCHEMA {} CASCADE").format(self.schema))
        self.select_schema(self.db)
        self.db.init_schema()
        self.store = EventStore(self.db, "site", "node")

    def select_schema(self, db):
        db.execute(sql.SQL("SET search_path TO {}").format(self.schema))

    def test_ids_and_retries(self):
        ids = [new_id("event") for _ in range(20)]
        self.assertEqual(ids, sorted(set(ids)))
        self.assertTrue(all(is_valid_id(i, "event") for i in ids))
        event_id = ids[0]
        def write(customer):
            return self.store.append("example", customer_id=customer, event_id=event_id,
                                     data={"private": customer})
        self.assertEqual(write("A"), write("A"))
        with self.assertRaises(ValueError):
            write("B")
        self.assertEqual(len(self.store.list()), 1)

    def test_workload_ids_and_site(self):
        self.db.execute("INSERT INTO customers (id,name) VALUES ('a','Acme')")
        leased, released = PodExecutor(self.store).lease("a", seconds=0)
        self.assertEqual(leased["customer"], "Acme")
        self.assertNotEqual(leased["id"], released["id"])
        self.assertEqual(leased["subject_id"], released["subject_id"])
        self.assertNotIn("idempotency_key", leased)
        self.assertEqual(self.store.append("pod.leased", customer_id="a",
                         event_id=leased["id"], subject_id=leased["subject_id"],
                         data=leased["data"], metadata=leased["metadata"])["id"], leased["id"])
        for field in ("timezone", "location_name", "location_lat", "location_lon"):
            self.assertIsNotNone(leased[field])
        self.assertNotIn("request_key", leased)

    def test_append_only(self):
        self.store.append("example")
        for statement in ["UPDATE events SET type='x'", "DELETE FROM events", "TRUNCATE events"]:
            with self.subTest(statement=statement), self.assertRaises(psycopg.Error):
                self.db.execute(statement)

    def test_node_scope(self):
        for node in ("node", "other"):
            EventStore(self.db, "site", node).append("inference.completed", customer_id="a",
                metrics={"total_tokens": 1000, "wall_seconds": 2})
        self.assertEqual(len(self.store.list()), 1)

    def test_concurrent_retries(self):
        event_id = new_id("event")
        def write(_):
            db = connect()
            try:
                self.select_schema(db)
                return EventStore(db, "site", "node").append(
                    "function.completed", customer_id="a", event_id=event_id)["id"]
            finally:
                db.close()
        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(len(set(pool.map(write, range(20)))), 1)

    def test_inference_options(self):
        executor = ModelExecutor(self.store)
        for options, timeout in [({}, 300), (dict(json_output=True, timeout_seconds=1800), 1800)]:
            with (self.subTest(options=options),
                patch("subprocess.Popen"), patch("os.waitid", return_value=None),
                patch("os.kill"), patch("grid_metering.executors.reap", return_value=(0, False)),
                patch("urllib.request.urlopen") as send,
            ):
                send.return_value.__enter__.return_value.read.return_value = json.dumps({
                    "choices": [{"message": {"content": "{}"}}],
                    "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
                })
                event = executor.query("a", "hello", **options)
                self.assertEqual(event["type"], "inference.completed")
                self.assertEqual(send.call_args.kwargs["timeout"], timeout)
                body = json.loads(send.call_args.args[0].data)
                self.assertEqual(body.get("response_format"), {"type": "json_object"} if options else None)
                self.assertEqual(event["data"]["timeout_seconds"], timeout)
                self.assertEqual(event["data"]["json_output"], bool(options))

    def test_invalid_inference_timeout(self):
        for timeout in (0, -1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                ModelExecutor(self.store).query("a", "hello", timeout_seconds=timeout)
        self.assertFalse(self.store.list())

    def test_failed_work(self):
        with patch.dict(os.environ, LLAMA_SERVER="/missing-server"):
            failed = ModelExecutor(self.store).query("a", "hello")
        self.assertEqual(failed["type"], "inference.failed")
        self.assertEqual(failed["metrics"]["inference_wall_seconds"], 0)
        self.assertGreaterEqual(failed["metrics"]["startup_wall_seconds"], 0)
        self.assertAlmostEqual(sum(failed["metrics"][k] for k in ("startup_wall_seconds", "inference_wall_seconds", "shutdown_wall_seconds")), failed["metrics"]["wall_seconds"], places=5)
        executor = FunctionExecutor(self.store)
        printed = executor.run("a", "def handler(x):\n print(x)\n return 42", "hello")
        self.assertEqual(printed["data"]["output"], 42)
        self.assertIn("hello", printed["data"]["log"])
        expired = executor.run("a", "def handler(x):\n while True: pass", timeout_seconds=.1)
        self.assertEqual(expired["type"], "function.failed")
        self.assertTrue(expired["metrics"]["timed_out"])
        self.assertGreater(expired["metrics"]["cpu_seconds"], 0)
        self.assertEqual(len(self.store.list()), 6)

    def test_function_json_safety(self):
        executor = FunctionExecutor(self.store)
        event = executor.run("a", "def handler(x):\n print(chr(0))\n return [float('nan'), float('inf'), chr(0)]")
        self.assertEqual(event["type"], "function.completed")
        self.assertEqual(event["data"]["output"], [None, None, "\ufffd"])
        self.assertIn("\ufffd", event["data"]["log"])
        failed = executor.run("a", "def handler(x):\n raise RuntimeError('oops')")
        self.assertEqual(failed["type"], "function.failed")
        self.assertEqual(len(self.store.list()), 4)

    def test_parallel_reads(self):
        self.store.append("example")
        def read(_):
            db = connect()
            try:
                self.select_schema(db)
                return len(EventStore(db, "site", "node").list())
            finally:
                db.close()
        with ThreadPoolExecutor(12) as pool:
            self.assertEqual(list(pool.map(read, range(12))), [1] * 12)

    def test_start_survives_interrupted_run(self):
        with patch("grid_metering.executors.subprocess.Popen", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                FunctionExecutor(self.store).run("a", "def handler(x): return 1")
        self.assertEqual([e["type"] for e in self.store.list()], ["function.started"])

    def test_interrupted_lease(self):
        with patch("grid_metering.executors.time.sleep", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                PodExecutor(self.store).lease("a", seconds=3600)
        self.assertLess(self.store.list("pod.released")[0]["metrics"]["lease_seconds"], 1)
        self.assertEqual(len(self.store.list("pod.released")), 1)
