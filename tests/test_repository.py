"""Run the same transaction and adapter invariants against both real stores."""

import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from unittest.mock import patch

from rctx import catalog, service, snapshots, transactions
from rctx.git_store import git
from rctx.model import Error, new_id, stored
from rctx.search import search
from rctx.storage import Registry


class AdapterContract:
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        location = self.root / "shared"
        if self.kind == "git":
            git("init", "--bare", "--template=", str(location))
        self.reg = Registry(self.root / "a")
        self.b = Registry(self.root / "b")
        for reg in (self.reg, self.b):
            reg.register("team", self.kind, location, write=True)
        self.new = service.mutate(self.reg, "notes", {"op": "new"})
        self.cid = self.new["context_id"]
        self.store = self.reg.store("team")

    def write(self, op, reg=None, **kwargs):
        return service.mutate(
            reg or self.reg, "notes", op, confirmed=op["op"] == "delete", **kwargs
        )

    def test_same_slot_has_one_winner_and_independent_context(self):
        other = service.mutate(self.reg, "other", {"op": "new"})
        old = self.store.head(self.cid)
        barrier = Barrier(5)

        def compete(i):
            state = snapshots.snapshot(self.store, self.cid, old)
            state["parent"] = old.ref
            state["description"] = str(i)
            barrier.wait()
            return self.store.publish(self.cid, old, stored(state), {})

        with ThreadPoolExecutor(5) as pool:
            self.assertEqual(sum(pool.map(compete, range(5))), 1)
        self.assertEqual(self.store.head(other["context_id"]).ref, other["published_snapshot"])
        self.assertEqual(snapshots.snapshot(self.store, self.cid, old)["description"], "")

    def test_atomic_batch_conflict_resolution_and_intervening_edit(self):
        a, b = service.batch(
            self.reg,
            "notes",
            {"operations": [{"op": "create", "body": "A"}, {"op": "create", "body": "B"}]},
        )["results"]

        def update(row, body):
            return {
                "op": "update",
                "item_id": row["item_id"],
                "expected_revision": row["revision"],
                "body": body,
            }

        newer = self.write(update(a, "A2"))["results"][0]
        tx = new_id()
        req = {"operations": [update(a, "proposal"), update(b, "B2")], "transaction_id": tx}
        with self.assertRaises(Error) as err:
            service.batch(self.b, "notes", req)
        self.assertEqual(err.exception.details["base"]["body"], "A")
        self.assertEqual(err.exception.details["latest"]["body"], "A2")
        self.assertEqual(catalog.pull(self.b, b["address"])["body"], "B")
        fix = {"op": "update", "expected_revision": newer["revision"], "body": "reviewed"}
        preview = service.resolve(self.b, tx, fix)
        with self.assertRaisesRegex(Error, "Approval differs"):
            service.resolve(self.b, tx, {**fix, "body": "changed"}, preview["approval_sha256"])
        newest = self.write(update(newer, "A3"))["results"][0]
        with self.assertRaises(Error) as race:
            service.resolve(self.b, tx, fix, preview["approval_sha256"])
        self.assertEqual(race.exception.details["latest"]["body"], "A3")
        successor = race.exception.details["transaction_id"]
        fix["expected_revision"] = newest["revision"]
        approval = service.resolve(self.b, successor, fix)["approval_sha256"]
        service.resolve(self.b, successor, fix, approval)
        self.assertEqual(catalog.pull(self.b, b["address"])["body"], "B2")

    def test_disconnect_before_and_after_publication(self):
        for accepted in (True, False):
            tx = new_id()
            op = {"op": "append", "body": str(accepted)}
            original = self.store.publish

            def disconnect(*args, accepted=accepted, original=original):
                if accepted:
                    original(*args)
                raise Error("OUTCOME_UNKNOWN", "connection dropped")

            with (
                patch.object(self.reg, "store", return_value=self.store),
                patch.object(self.store, "publish", side_effect=disconnect),
                patch.dict("os.environ", RCTX_RETRY_LIMIT="1"),
            ):
                if accepted:
                    self.assertTrue(self.write(op, tx=tx)["already_committed"])
                else:
                    with self.assertRaises(Error) as lost:
                        self.write(op, tx=tx)
                    self.assertEqual(lost.exception.code, "OUTCOME_UNKNOWN")
            replay = transactions.retry(Registry(self.reg.home), tx)
            self.assertEqual(
                replay["published_snapshot"],
                transactions.status(self.b, "team", tx)["published_snapshot"],
            )
            self.assertTrue(self.write(op, self.b, tx=tx)["already_committed"])
            with self.assertRaises(Error) as mismatch:
                self.write({**op, "body": "different"}, self.b, tx=tx)
            self.assertEqual(mismatch.exception.code, "IDEMPOTENCY_MISMATCH")
        self.assertEqual(catalog.pull(self.b, "notes")["items"][0]["body"], "True\nFalse")

    def test_delete_reuse_rename_and_stale_writer(self):
        row = self.write({"op": "append", "body": "keep history"})["results"][0]
        pending = new_id()
        with (
            patch.object(self.reg, "store", return_value=self.store),
            patch.object(self.store, "publish", return_value=False),
            patch.dict("os.environ", RCTX_RETRY_LIMIT="1"),
            self.assertRaises(Error),
        ):
            self.write({"op": "append", "body": "stale"}, tx=pending)
        service.mutate(self.b, "notes", {"op": "rename", "name": "renamed"})
        revision = catalog.pull(self.b, "renamed")["revision"]
        service.mutate(
            self.b, "renamed", {"op": "forget", "expected_revision": revision}, confirmed=True
        )
        self.assertEqual(
            catalog.pull(self.b, "renamed", at=revision)["items"][0]["revision"], row["revision"]
        )
        for name in ("notes", "renamed"):
            service.mutate(self.b, name, {"op": "new"})
        with self.assertRaises(Error) as stale:
            transactions.retry(self.reg, pending)
        self.assertEqual(stale.exception.code, "VERSION_CONFLICT")
        self.assertEqual(catalog.pull(self.b, "notes")["items"], [])

    def test_atomic_compatible_retry_and_pinned_cursor(self):
        barrier = Barrier(2)
        original = self.store.publish

        def race(*args):
            if args[1].ref == self.new["published_snapshot"]:
                barrier.wait(timeout=20)
            return original(*args)

        with (
            patch.object(self.reg, "store", return_value=self.store),
            patch.object(self.store, "publish", side_effect=race),
            ThreadPoolExecutor(2) as pool,
        ):
            rows = list(
                pool.map(
                    lambda v: self.write({"op": "create", "body": v})["results"][0], ["A", "B"]
                )
            )
        first = catalog.pull(self.reg, "notes", limit=1)
        self.write({"op": "append", "body": "C"})
        second = catalog.pull(self.reg, "notes", cursor=first["next_cursor"])
        self.assertEqual(second["snapshot"], first["snapshot"])
        self.assertEqual({first["items"][0]["body"], second["items"][0]["body"]}, {"A", "B"})
        self.assertEqual(
            {r["address"] for r in rows},
            {first["items"][0]["address"], second["items"][0]["address"]},
        )
        with self.assertRaises(Error):
            service.batch(
                self.reg,
                "notes",
                {"operations": [{"op": "create", "context": "other", "body": "x"}]},
            )

    def test_metadata_search_preserves_markdown_and_checks_policy(self):
        service.mutate(self.reg, "grocery-shopping", {"op": "new"})
        self.assertEqual(
            search(self.reg, "grocerry")["hits"][0]["address"], "team/grocery-shopping"
        )
        text = "# title\r\n\r\n  kumquat  \r\n"
        row = self.write({"op": "create", "body": text, "title": "weekly_menu", "tags": ["food"]})[
            "results"
        ][0]
        with patch("rctx.catalog.read_body", side_effect=AssertionError("search read a body")):
            self.assertEqual(search(self.reg, "kumquat")["hits"], [])
            self.assertEqual(search(self.reg, "weekly menu")["hits"][0]["address"], row["address"])
        self.assertEqual(catalog.pull(self.b, row["address"])["body"], text)
        self.b.register("reader", self.kind, self.root / "shared", write=False, search=False)
        with self.assertRaises(Error) as denied:
            service.mutate(self.b, "reader/notes", {"op": "append", "body": "x"})
        self.assertEqual(denied.exception.code, "WRITE_DISABLED")

    def test_process_exit_before_and_after_publish(self):
        child = """
import os, sys
from unittest.mock import patch
from rctx import service
from rctx.storage import Registry
reg = Registry(sys.argv[1])
backend = reg.store("team")
publish = backend.publish
def interrupt(*args):
    if sys.argv[3]=="after":
        publish(*args)
    os._exit(73)
with patch.object(reg,"store",return_value=backend), patch.object(backend,"publish",side_effect=interrupt):
    service.mutate(reg,"notes",{"op":"append","body":sys.argv[3]},tx=sys.argv[2])
"""
        for when in ("before", "after"):
            tx = new_id()
            exit_status = subprocess.run(
                [sys.executable, "-c", child, str(self.reg.home), tx, when], check=False, timeout=45
            )
            self.assertEqual(exit_status.returncode, 73)
            result = transactions.retry(self.reg, tx)
            self.assertEqual(result["already_committed"], when == "after")
        self.assertEqual(catalog.pull(self.reg, "notes")["items"][0]["body"], "before\nafter")

    def test_default_append_fences_replacement(self):
        first = self.write({"op": "append", "body": "base"})["results"][0]
        pending = new_id()
        with (
            patch.object(self.reg, "store", return_value=self.store),
            patch.object(self.store, "publish", return_value=False),
            patch.dict("os.environ", RCTX_RETRY_LIMIT="1"),
            self.assertRaises(Error),
        ):
            self.write({"op": "append", "body": "later"}, tx=pending)
        self.write(
            {"op": "update", "expected_revision": first["revision"], "body": "replacement"}, self.b
        )
        with self.assertRaises(Error) as conflict:
            transactions.retry(self.reg, pending)
        self.assertEqual(conflict.exception.details["base"]["body"], "base")
        self.assertEqual(conflict.exception.details["latest"]["body"], "replacement")

    def test_name_race_and_metadata_tie(self):
        with ThreadPoolExecutor(2) as pool:

            def create(reg):
                try:
                    return service.mutate(reg, "same", {"op": "new"})["status"]
                except Error as exc:
                    return exc.code

            self.assertCountEqual(
                list(pool.map(create, [self.reg, self.b])), ["committed", "VERSION_CONFLICT"]
            )
        for _ in range(2):
            self.write({"op": "create", "body": "text", "title": "duplicated"})
        hits = search(self.reg, "duplicated")["hits"]
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits, sorted(hits, key=lambda r: r["address"]))
        with self.assertRaises(Error):
            service.mutate(self.reg, "samee", {"op": "append", "body": "typo"})

    def test_exact_shorthand_and_ambiguous_store_name(self):
        result = self.write({"op": "append", "body": "original"})["results"][0]
        self.assertEqual(catalog.pull(self.reg, "notes/" + result["item_id"])["body"], "original")
        service.mutate(self.reg, "team", {"op": "new"})
        with self.assertRaises(Error) as ambiguous:
            catalog.pull(self.reg, "team/" + result["item_id"])
        self.assertEqual(ambiguous.exception.code, "AMBIGUOUS_TARGET")

    def test_deleted_item_conflict_and_immutable_history(self):
        result = self.write({"op": "append", "body": "first"})
        row = result["results"][0]
        delete = {"op": "delete", "item_id": row["item_id"], "expected_revision": row["revision"]}
        self.write(delete)
        with self.assertRaises(Error) as err:
            self.write({**delete, "op": "update", "body": "lost"})
        self.assertIsNone(err.exception.details["latest"])
        self.assertEqual(err.exception.details["base"]["body"], "first")
        self.assertEqual(
            catalog.pull(self.b, row["address"], at=result["published_snapshot"])["body"], "first"
        )


class LocalTest(AdapterContract, unittest.TestCase):
    kind = "local"


class GitTest(AdapterContract, unittest.TestCase):
    kind = "git"

    def test_ref_rewind_detected(self):
        original = self.store.head(self.cid)
        self.write({"op": "append", "body": "published"})
        self.store.head(self.cid)
        git("update-ref", "refs/heads/rctx/" + self.cid, original.token, repo=self.root / "shared")
        with self.assertRaises(Error) as changed:
            self.store.head(self.cid)
        self.assertEqual(changed.exception.code, "HISTORY_CHANGED")
