"""Measure real store reads and publication on hot and independent contexts."""

import argparse
import json
import math
import platform
import resource
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from rctx import catalog, service, snapshots
from rctx.git_store import git
from rctx.model import Error, new_id, stored, tokens
from rctx.search import rank, search
from rctx.storage import Registry, checksum


def quantiles(values):
    values = sorted(values)
    return {
        f"p{p}_ms": round(1000 * values[math.ceil(len(values) * p / 100) - 1], 2)
        for p in (50, 95, 99)
    }


def timed(fn):
    start = time.perf_counter()
    result = fn()
    return time.perf_counter() - start, result


def usage():
    return sum(
        sum(resource.getrusage(kind)[:2])
        for kind in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)
    )


def client(root, kind, name):
    location = root / "shared"
    if kind == "git" and not location.exists():
        git("init", "--bare", "--template=", str(location))
    reg = Registry(root / name)
    reg.register("bench", kind, location, write=True)
    return reg


def contention(root, kind, n, distributed, parallel_limit):
    regs = [client(root, kind, str(i)) for i in range(n)]
    contexts = [f"notes-{i}" if distributed else "notes" for i in range(n)]
    for name in sorted(set(contexts)):
        service.mutate(regs[0], name, {"op": "new"})
    active = min(n, parallel_limit)
    barrier = Barrier(active)

    def worker(i):
        if i < active:
            barrier.wait(timeout=60)
        start = time.perf_counter()
        try:
            receipt = service.mutate(regs[i], contexts[i], {"op": "create", "body": str(i)})
            return time.perf_counter() - start, receipt["attempts"], True
        except Error as exc:
            if exc.code != "RETRY_EXHAUSTED":
                raise
            return time.perf_counter() - start, exc.details["attempts"], False

    cpu = usage()
    start = time.perf_counter()
    with ThreadPoolExecutor(active) as pool:
        runs = list(pool.map(worker, range(n)))
    elapsed = time.perf_counter() - start
    cpu = usage() - cpu
    success = sum(ok for _, _, ok in runs)
    assert sum(row["item_count"] for row in catalog.list_contexts(regs[0])["contexts"]) == success
    return {
        "workers": n,
        "max_active": active,
        "scope": "distributed" if distributed else "hot",
        "committed": success,
        "exhausted": n - success,
        "retried": sum(a > 1 for _, a, _ in runs),
        "commits_per_second": round(success / elapsed, 2),
        "cpu_seconds": round(cpu, 2),
        **quantiles([t for t, _, _ in runs]),
    }


def retrieval(root, kind, size):
    writer = client(root, kind, "writer")
    made = service.mutate(writer, "operations", {"op": "new"})
    store = writer.store("bench")
    cid = made["context_id"]
    head = store.head(cid)
    manifest = snapshots.snapshot(store, cid, head)
    objects = {}
    topics = ["grocery shopping", "release engineering", "service incidents", "hiring decisions"]
    for i in range(size):
        topic = topics[i % len(topics)]
        data = f"# {topic}\n\nNotes for working group {i % 37}.\n".encode()
        ref = checksum(data)
        objects[ref] = data
        manifest["items"][new_id()] = {
            "title": f"{topic} {i}",
            "content": ref,
            "revision": new_id(),
            "tags": [f"group-{i % 37}"],
        }
    manifest["parent"] = head.ref
    manifest["receipt"] = {**manifest["receipt"], "transaction_id": new_id()}
    data = stored(manifest)
    assert store.publish(cid, head, data, objects)
    setup, reader = timed(lambda: client(root, kind, "reader"))

    def query():
        return search(reader, "grocerry")

    def cache_bytes():
        return sum(p.stat().st_size for p in reader.home.rglob("*") if p.is_file())

    before = cache_bytes()
    cold, hits = timed(query)
    cold_growth = cache_bytes() - before
    before = cache_bytes()
    row = hits["hits"][0]
    warm = [timed(query)[0] for _ in range(5)]
    warm_growth = cache_bytes() - before
    lookup, _ = timed(lambda: store.head(cid))
    refresh, _ = timed(lambda: list(catalog.contexts(reader)))
    body, _ = timed(lambda: catalog.pull(reader, row["address"], at=row["snapshot"]))
    rewrite, _ = timed(
        lambda: service.mutate(
            writer,
            row["address"],
            {"op": "update", "body": "Updated review notes", "expected_revision": row["revision"]},
        )
    )
    q = tokens("grocerry")
    match, _ = timed(
        lambda: [
            rank(q, {"name": item["title"], "tags": item["tags"]})
            for item in manifest["items"].values()
        ]
    )
    return {
        "entries": size,
        "manifest_bytes": len(data),
        "head_lookup_ms": round(lookup * 1000, 2),
        "one_item_update_ms": round(rewrite * 1000, 2),
        "cold_client_growth_bytes": cold_growth,
        "warm_client_growth_bytes": warm_growth,
        "client_setup_ms": round(setup * 1000, 2),
        "cold_search_ms": round(cold * 1000, 2),
        "warm_search": quantiles(warm),
        "catalog_refresh_ms": round(refresh * 1000, 2),
        "matching_ms": round(match * 1000, 2),
        "exact_pull_ms": round(body * 1000, 2),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--workers", nargs="*", type=int, default=[5, 20])
    parser.add_argument("--parallel-limit", type=int, default=100)
    parser.add_argument("--sizes", nargs="*", type=int, default=[100, 1000, 10000])
    parser.add_argument("--backends", nargs="+", choices=["local", "git"], default=["local", "git"])
    args = parser.parse_args()
    report = {"platform": platform.platform(), "python": platform.python_version(), "results": {}}
    for kind in args.backends:
        results = report["results"][kind] = {"retrieval": [], "contention": []}
        for size in args.sizes:
            with tempfile.TemporaryDirectory() as tmp:
                results["retrieval"].append(retrieval(Path(tmp), kind, size))
        for workers in args.workers:
            for distributed in (False, True):
                with tempfile.TemporaryDirectory() as tmp:
                    results["contention"].append(
                        contention(Path(tmp), kind, workers, distributed, args.parallel_limit)
                    )
    print(json.dumps(report, indent=2))
