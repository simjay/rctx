"""Exercise optimistic writes and time BM25 ranking on synthetic indexes."""

import argparse
import json
import math
import platform
import random
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from rctx import catalog, service, transactions
from rctx.model import Error, new_id
from rctx.storage import Registry, git


def contention(root, rounds, seed):
    remote = root / "remote.git"
    git("init", "--bare", "--template=", str(remote))
    clients = [Registry(root / str(i)) for i in range(4)]
    for client in clients:
        client.register("team", str(remote), write=True)
    transactions.initialize(clients[0].remote("team"))
    service.write(clients[0], "create_namespace", "team/counts")
    addresses = [
        service.write(clients[0], "create_memory", "team/counts", body="0")["results"][0]["address"]
        for _ in clients
    ]
    barrier = Barrier(len(clients))

    def worker(i):
        rng = random.Random(seed + i)
        published = []
        barrier.wait(timeout=30)
        for _ in range(rounds):
            address = rng.choice(addresses)
            current = catalog.get(clients[i], address)
            tx = new_id()
            for attempt in range(3):
                try:
                    if attempt:
                        transactions.retry(clients[i], tx)
                    else:
                        service.write(
                            clients[i],
                            "update_memory",
                            address,
                            tx=tx,
                            body=str(int(current["body"]) + 1),
                            expected_revision=current["revision"],
                        )
                except Error as exc:
                    if exc.code == "VERSION_CONFLICT":
                        break
                    if exc.code in {"RETRY_EXHAUSTED", "OUTCOME_UNKNOWN"} and attempt < 2:
                        continue
                    raise
                published.append((address, tx))
                break
        return published

    with ThreadPoolExecutor(len(clients)) as pool:
        acknowledged = [entry for batch in pool.map(worker, range(len(clients))) for entry in batch]
    if not acknowledged:
        raise AssertionError("All concurrent updates failed")
    for address in addresses:
        expected = sum(target == address for target, _ in acknowledged)
        if int(catalog.get(clients[0], address)["body"]) != expected:
            raise AssertionError(f"Lost update at {address}")
    head = clients[0].remote("team").fetch()
    for _, tx in acknowledged:
        if catalog.receipt_path(tx) not in head.tree:
            raise AssertionError(f"Missing receipt for {tx}")
    service.doctor(clients[0], "team", deep=True)
    return {"attempted": len(clients) * rounds, "committed": len(acknowledged), "seed": seed}


def ranking(size, seed):
    rng = random.Random(seed)
    corpus = []
    for i in range(size):
        terms = {"context": 1, f"topic{rng.randrange(128)}": rng.randint(1, 12)}
        corpus.append(
            (
                {"repository_id": "fixture", "address": f"demo/notes/{i}"},
                {"terms": terms, "document_length": sum(terms.values())},
            )
        )
    samples = []
    for _ in range(50):
        start = time.perf_counter()
        catalog.rank(corpus, ["context", "topic17"])
        samples.append((time.perf_counter() - start) * 1000)
    samples.sort()
    return {
        "documents": size,
        "samples": len(samples),
        "ranking_p95_ms": round(samples[math.ceil(0.95 * len(samples)) - 1], 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--rounds", type=int, default=32)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "contention": contention(Path(tmp), args.rounds, args.seed),
            "bm25": [ranking(size, args.seed) for size in (1000, 10000)],
        }
    print(json.dumps(result, indent=2))
