import math
import unittest

from rctx.catalog import rank
from rctx.model import (
    Error,
    body_text,
    canonical,
    decode,
    digest,
    new_id,
    stored,
    tokens,
)
from rctx.storage import remote_url
from rctx.transactions import validate_ops


class ContractsTest(unittest.TestCase):
    def test_serialization_and_analyzer(self):
        self.assertEqual(stored({"é": 2, "a": 1}), '{"a":1,"é":2}\n'.encode())
        self.assertEqual(digest({"b": 2, "a": 1}), digest({"a": 1, "b": 2}))
        self.assertEqual(
            tokens("Ｐｙｔｈｏｎ Straße fast_api C++"), ["python", "strasse", "fast", "api", "c"]
        )
        self.assertEqual(body_text("a\r\nb\rc"), "a\nb\nc")
        for bad in (b'{"x":0,"x":1}', b'{"x":NaN}', b"\xff"):
            with self.assertRaises(Error):
                decode(bad)
        with self.assertRaises(Error):
            canonical(float("nan"))

    def test_bm25_uses_all_eligible_documents(self):
        def doc(i, f, length):
            return (
                {"address": f"team/ns/{i}", "repository_id": "one"},
                {"terms": {"python": f} if f else {}, "document_length": length},
            )

        hits = rank([doc("a", 2, 4), doc("b", 1, 6), doc("c", 0, 2)], ["python"])
        self.assertEqual(len(hits), 2)
        self.assertAlmostEqual(hits[0]["score"], math.log(1.6) * 4.4 / 3.2)
        self.assertAlmostEqual(hits[1]["score"], math.log(1.6) * 2.2 / 2.65)

    def test_bad_inputs_and_duplicate_mutations(self):
        op = {
            "op": "update_memory",
            "namespace": "notes",
            "item_id": new_id(),
            "expected_revision": new_id(),
            "body": "new",
        }
        for ops in (
            [op, op],
            [{**op, "namespace": "../etc"}],
            [{**op, "unknown": 1}],
            [{**op, "body": "é" * 33000}],
            [{**op, "expected_revision": None}],
        ):
            with self.assertRaises(Error):
                validate_ops(ops)
        for url in (
            "ext::command",
            "https://token@example.com/repo",
            "https://example.com/r?token=a",
        ):
            with self.assertRaises(Error):
                remote_url(url)
