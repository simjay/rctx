import unittest

from rctx.git_store import remote_url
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
from rctx.search import rank
from rctx.transactions import validate


class ContractsTest(unittest.TestCase):
    def test_serialization_and_analyzer(self):
        self.assertEqual(stored({"é": 2, "a": 1}), '{"a":1,"é":2}\n'.encode())
        self.assertEqual(digest({"b": 2, "a": 1}), digest({"a": 1, "b": 2}))
        self.assertEqual(
            tokens("Ｐｙｔｈｏｎ Straße fast_api C++"), ["python", "strasse", "fast", "api", "c"]
        )
        self.assertEqual(body_text("a\r\nb\rc"), "a\r\nb\rc")
        for bad in (b'{"x":0,"x":1}', b'{"x":NaN}', b"\xff"):
            with self.assertRaises(Error):
                decode(bad)
        with self.assertRaises(Error):
            canonical(float("nan"))

    def test_fuzzy_metadata(self):
        row = {"name": "Grocery_Shopping", "description": "weekly provisions", "tags": ["food"]}
        scores = [
            rank(tokens(q), row)
            for q in ("grocery shopping", "grocery", "grocer", "grocerry", "quartz")
        ]
        self.assertEqual(scores, sorted(scores, reverse=True))
        self.assertGreater(scores[-2], 0)
        self.assertEqual(scores[-1], 0)
        self.assertGreater(rank(["food"], row), 0)

    def test_bad_inputs_and_duplicate_mutations(self):
        op = {
            "op": "update",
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
                validate(ops)
        for url in (
            "ext::command",
            "https://token@example.com/repo",
            "https://example.com/r?token=a",
        ):
            with self.assertRaises(Error):
                remote_url(url)
