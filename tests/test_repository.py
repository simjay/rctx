import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from rctx import catalog, service, transactions
from rctx.model import Error, new_id
from rctx.storage import Registry, Remote, git


class RepositoryTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.url = self.root / "shared.git"
        git("init", "--bare", "--template=", str(self.url))
        self.a, self.b = (Registry(self.root / name) for name in ("a", "b"))
        for reg in (self.a, self.b):
            reg.register("team", str(self.url), write=True)
        transactions.initialize(self.a.remote("team"))
        self.ns = "team/notes"
        service.write(self.a, "create_namespace", self.ns)

    def add(self, text="initial body", reg=None, **kwargs):
        return service.write(reg or self.a, "create_memory", self.ns, body=text, **kwargs)

    def update(self, row, text, reg=None, **kwargs):
        return service.write(
            reg or self.a,
            "update_memory",
            row["address"],
            body=text,
            expected_revision=row["revision"],
            **kwargs,
        )

    def race(self, first, second):
        barrier = threading.Barrier(2)
        seen = threading.local()
        publish = Remote.publish

        def synchronized(client, commit):
            if not getattr(seen, "arrived", False):
                seen.arrived = True
                barrier.wait(timeout=10)
            return publish(client, commit)

        def outcome(fn):
            try:
                return fn()
            except Error as exc:
                return exc

        with patch.object(Remote, "publish", synchronized), ThreadPoolExecutor(2) as pool:
            return list(pool.map(outcome, [first, second]))

    def test_independent_add_and_update_races(self):
        adds = self.race(lambda: self.add("one"), lambda: self.add("two", self.b))
        rows = [out["results"][0] for out in adds]
        updates = self.race(
            lambda: self.update(rows[0], "first"), lambda: self.update(rows[1], "second", self.b)
        )
        self.assertTrue(all(out["status"] == "committed" for out in updates))
        self.assertEqual(
            {r["body"] for r in catalog.pull(self.a, self.ns)["items"]}, {"first", "second"}
        )
        self.assertEqual(service.doctor(self.b, "team", deep=True)["documents"], 2)

    def test_same_item_conflict_approval_and_intervening_write(self):
        made = self.add()
        row = made["results"][0]
        results = self.race(
            lambda: self.update(row, "one", base=made["published_snapshot"]),
            lambda: self.update(row, "two", self.b, base=made["published_snapshot"]),
        )
        conflicts = [v for v in results if isinstance(v, Error)]
        self.assertEqual(len(conflicts), 1)
        conflict = conflicts[0]
        self.assertEqual(conflict.code, "VERSION_CONFLICT")
        self.assertEqual(conflict.details["base"]["body"], "initial body")
        reg = self.a if isinstance(results[0], Error) else self.b
        tx, latest = conflict.details["transaction_id"], conflict.details["remote"]
        change = {
            "op": "update_memory",
            "expected_revision": latest["revision"],
            "body": "approved",
        }
        review = service.resolve(reg, tx, change)
        with self.assertRaisesRegex(Error, "Approval differs"):
            service.resolve(reg, tx, {**change, "body": "different"}, review["approval_sha256"])
        self.update(latest, "newer")
        with self.assertRaises(Error) as stale:
            service.resolve(reg, tx, change, review["approval_sha256"])
        self.assertEqual(stale.exception.code, "VERSION_CONFLICT")
        self.assertEqual(catalog.get(self.a, row["address"])["body"], "newer")

    def test_batch_conflict_then_approved_atomic_resolution(self):
        made = self.add()
        old = made["results"][0]
        latest = self.update(old, "team update")["results"][0]
        tx = new_id()
        request = {
            "transaction_id": tx,
            "base_snapshot": made["published_snapshot"],
            "operations": [
                {"op": "create_memory", "namespace": "notes", "body": "sidecar"},
                {
                    "op": "update_memory",
                    "namespace": "notes",
                    "item_id": old["item_id"],
                    "expected_revision": old["revision"],
                    "body": "my update",
                },
            ],
        }
        with self.assertRaises(Error):
            service.batch(self.a, "team", request)
        self.assertEqual(catalog.search(self.b, "sidecar")["hits"], [])
        change = {"op": "update_memory", "expected_revision": latest["revision"], "body": "merged"}
        approval = service.resolve(self.a, tx, change)["approval_sha256"]
        result = service.resolve(self.a, tx, change, approval)
        self.assertEqual(len(result["results"]), 2)
        self.assertEqual(catalog.get(self.b, old["address"])["body"], "merged")
        self.assertEqual(len(catalog.search(self.b, "sidecar")["hits"]), 1)
        replay = service.resolve(self.a, tx, change, approval)
        self.assertEqual(replay["published_snapshot"], result["published_snapshot"])

    def test_snapshot_and_token_aba_and_tombstone(self):
        first = self.add("orchid", title="color")
        row = first["results"][0]
        hit = catalog.search(self.b, "orchid")["hits"][0]
        other = self.update(row, "blue")["results"][0]
        restored = self.update(other, "orchid")["results"][0]
        self.assertNotEqual(restored["revision"], row["revision"])
        with self.assertRaises(Error):
            self.update(row, "stale revision")
        results = self.race(
            lambda: self.update(restored, "third"),
            lambda: service.write(
                self.b, "delete_memory", row["address"], expected_revision=restored["revision"]
            ),
        )
        self.assertEqual(sum(isinstance(v, Error) for v in results), 1)
        if not isinstance(results[0], Error):
            service.write(
                self.a,
                "delete_memory",
                row["address"],
                expected_revision=results[0]["results"][0]["revision"],
            )
        with self.assertRaises(Error) as exc:
            self.add(item_id=row["item_id"])
        self.assertEqual(exc.exception.code, "VERSION_CONFLICT")
        self.assertFalse(catalog.search(self.a, "orchid")["hits"])
        self.assertEqual(catalog.get(self.a, hit["address"], hit["snapshot"])["body"], "orchid")
        self.assertIsNone(transactions.history(self.a, row["address"])["history"][0]["revision"])

    def test_receipt_recovers_before_and_after_uncertain_push(self):
        original = Remote.publish
        for after in (False, True):
            attempts = []

            def uncertain(client, commit, attempts=attempts, after=after):
                attempts.append(commit)
                if len(attempts) > 1:
                    return original(client, commit)
                if after:
                    self.assertEqual(original(client, commit), "accepted")
                return "unknown"

            tx = new_id()
            with patch.object(Remote, "publish", uncertain):
                result = self.add(tx=tx)
            self.add("advance")
            replay = self.add(tx=tx, reg=self.b)
            self.assertEqual(replay["published_snapshot"], result["published_snapshot"])
            self.assertTrue(replay["already_committed"])
            with self.assertRaises(Error) as mismatch:
                self.add("changed payload", tx=tx)
            self.assertEqual(mismatch.exception.code, "IDEMPOTENCY_MISMATCH")

    def test_uncertain_disconnect_and_retry_after_restart(self):
        original = Remote.publish
        tx = new_id()

        def disconnect(client, commit):
            original(client, commit)
            self.url.rename(self.root / "disconnected.git")
            return "unknown"

        with patch.object(Remote, "publish", disconnect), self.assertRaises(Error) as exc:
            self.add(tx=tx)
        self.assertEqual(exc.exception.code, "OUTCOME_UNKNOWN")
        (self.root / "disconnected.git").rename(self.url)
        result = transactions.retry(Registry(self.a.home), tx)
        self.assertTrue(result["already_committed"])
        self.assertEqual(len(catalog.pull(self.b, self.ns)["items"]), 1)

    def test_same_id_and_same_namespace_races(self):
        tx = new_id()
        replay = self.race(lambda: self.add(tx=tx), lambda: self.add(tx=tx, reg=self.b))
        self.assertEqual(replay[0]["published_snapshot"], replay[1]["published_snapshot"])
        namespace = "team/other"
        results = self.race(
            lambda: service.write(self.a, "create_namespace", namespace),
            lambda: service.write(self.b, "create_namespace", namespace),
        )
        self.assertEqual(
            sum(isinstance(v, Error) and v.code == "VERSION_CONFLICT" for v in results), 1
        )

    def test_strict_read_cursor_and_rebuild_from_git(self):
        old = self.add("first")
        self.add("second")
        page = catalog.pull(self.a, self.ns, 1)
        self.add("third")
        next_page = catalog.pull(self.b, self.ns, 1, page["next_cursor"])
        self.assertEqual(next_page["snapshot"], page["snapshot"])
        self.assertIsNone(next_page["next_cursor"])
        request = {
            "strict_snapshot": old["published_snapshot"],
            "operations": [{"op": "create_memory", "namespace": "notes", "body": "stale search"}],
        }
        with self.assertRaises(Error) as exc:
            service.batch(self.b, "team", request)
        self.assertEqual(exc.exception.code, "VERSION_CONFLICT")
        shutil.rmtree(self.a.remote("team").cache)
        self.assertEqual(service.doctor(self.a, "team", True)["documents"], 3)
        self.assertEqual(
            transactions.status(self.a.remote("team"), old["transaction_id"])["published_snapshot"],
            old["published_snapshot"],
        )

    def test_corruption_repair_and_source_guard(self):
        made = self.add()
        row = made["results"][0]
        remote = self.a.remote("team")
        path = catalog.base_path("notes", row["item_id"])

        def edit(name, data):
            snap = remote.fetch()
            remote.publish(
                remote.candidate(snap.head, {path + "/" + name: remote.blob(data)}, "manual edit")
            )

        edit("index.json", b"{}")
        with self.assertRaises(Error):
            catalog.search(self.b, "body")
        transactions.reindex(self.a, "team")
        self.assertEqual(catalog.get(self.a, row["address"])["revision"], row["revision"])
        edit("memory.md", b"outside RCTX")
        with self.assertRaises(Error):
            transactions.reindex(self.a, "team")
        with self.assertRaises(Error):
            service.doctor(self.b, "team", True)

    def test_repair_race_never_publishes_outdated_terms(self):
        row = self.add()["results"][0]
        client = self.a.remote("team")
        snap = client.fetch()
        path = catalog.base_path("notes", row["item_id"])
        op = {
            "op": "reindex_memory",
            "namespace": "notes",
            "item_id": row["item_id"],
            "expected_revision": row["revision"],
            "body_oid": snap.tree[path + "/memory.md"][0],
            "meta_oid": snap.tree[path + "/meta.json"][0],
        }
        results = self.race(
            lambda: transactions.submit(self.a, "team", [op], maintenance=True),
            lambda: self.update(row, "replacement", self.b),
        )
        self.assertTrue(
            all(not isinstance(v, Error) or v.code == "VERSION_CONFLICT" for v in results)
        )
        self.assertEqual(
            catalog.search(self.a, "replacement")["hits"][0]["address"], row["address"]
        )
        service.doctor(self.a, "team", True)

    def test_fail_closed_partial_and_duplicate_scope(self):
        self.add("unique")
        self.a.register("second", str(self.url))
        with self.assertRaises(Error) as dup:
            catalog.search(self.a, "unique")
        self.assertEqual(dup.exception.code, "DUPLICATE_REMOTE")
        self.a.register("offline", str(self.root))
        with self.assertRaises(Error):
            catalog.search(self.a, "unique")
        partial = catalog.search(self.a, "unique", allow_partial=True)
        self.assertFalse(partial["complete"])
        self.assertEqual(len(partial["hits"]), 1)
        self.assertIn("offline", {e["remote"] for e in partial["errors"]})

    def test_receive_pack_race_and_policy_statuses(self):
        remote = self.a.remote("team")
        for reason in (
            "failed to update ref",
            "incorrect old value provided",
            "reference already exists",
            "pre-receive hook declined",
        ):
            output = f"!\tHEAD:refs/heads/main\t[remote rejected] ({reason})\nDone\n".encode()
            result = subprocess.CompletedProcess([], 1, stdout=output)
            with self.subTest(reason=reason), patch.object(remote, "run", return_value=result):
                if reason == "pre-receive hook declined":
                    with self.assertRaises(Error) as exc:
                        remote.publish("fixture")
                    self.assertEqual(exc.exception.code, "PUSH_REJECTED")
                else:
                    self.assertEqual(remote.publish("fixture"), "raced")

    def test_branch_rewrite_and_server_policy(self):
        tip = self.a.remote("team").fetch().head
        self.add()
        self.b.remote("team").fetch()
        git("update-ref", "refs/heads/main", tip, repo=self.url)
        with self.assertRaises(Error) as rewritten:
            self.b.remote("team").fetch()
        self.assertEqual(rewritten.exception.code, "HISTORY_CHANGED")
        git("symbolic-ref", "HEAD", "refs/heads/main", repo=self.url)
        git("config", "core.bare", "false", repo=self.url)
        git("config", "receive.denyCurrentBranch", "refuse", repo=self.url)
        fresh = Registry(self.root / "fresh")
        fresh.register("team", str(self.url), write=True)
        with self.assertRaises(Error) as denied:
            self.add(reg=fresh)
        self.assertEqual(denied.exception.code, "PUSH_REJECTED")
        git("update-ref", "-d", "refs/heads/main", repo=self.url)
        with self.assertRaises(Error):
            transactions.initialize(self.a.remote("team"))

    def test_receipts_follow_local_alias_and_global_ranking_uses_both_remotes(self):
        made = self.add("first term", title="rare")
        self.b.register("colleagues", str(self.url), write=True)
        replay = service.write(
            self.b,
            "create_memory",
            "colleagues/notes",
            body="first term",
            title="rare",
            tx=made["transaction_id"],
        )
        self.assertEqual(replay["published_snapshot"], made["published_snapshot"])
        self.assertTrue(replay["results"][0]["address"].startswith("colleagues/notes/"))
        second = self.root / "other.git"
        git("init", "--bare", "--template=", str(second))
        self.a.register("other", str(second), write=True)
        transactions.initialize(self.a.remote("other"))
        service.write(self.a, "create_namespace", "other/notes")
        service.write(self.a, "create_memory", "other/notes", body="second term", title="common")
        combined = catalog.search(self.a, "term rare")
        self.assertEqual(combined["corpus_documents"], 2)
        self.assertEqual(combined["hits"][0]["address"], made["results"][0]["address"])
        self.assertEqual(set(combined["snapshots"]), {"team", "other"})
        self.assertEqual(len(catalog.search(self.a, "term", namespace="other/notes")["hits"]), 1)

    def test_managed_symlink_and_read_only_remote(self):
        readonly = Registry(self.root / "reader")
        readonly.register("team", str(self.url))
        with self.assertRaises(Error) as exc:
            self.add(reg=readonly)
        self.assertEqual(exc.exception.code, "WRITE_DISABLED")
        remote = self.a.remote("team")
        snap = remote.fetch()
        with tempfile.TemporaryDirectory() as temporary:
            env = {"GIT_INDEX_FILE": str(Path(temporary) / "index")}
            remote.run("read-tree", snap.head, extra=env)
            blob = remote.blob(b"untrusted-target")
            remote.run(
                "update-index",
                "--add",
                "--cacheinfo",
                f"120000,{blob},namespaces/notes/link",
                extra=env,
            )
            tree = remote.run("write-tree", extra=env).stdout.decode().strip()
            commit = (
                remote.run("commit-tree", tree, "-p", snap.head, "-m", "fixture")
                .stdout.decode()
                .strip()
            )
            self.assertEqual(remote.publish(commit), "accepted")
        with self.assertRaises(Error) as exc:
            catalog.search(self.b, "anything")
        self.assertEqual(exc.exception.code, "REPOSITORY_INVALID")
