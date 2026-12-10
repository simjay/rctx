"""Freeze intent once, validate against each fetched parent, publish one commit."""

import getpass
import random
import time

from .catalog import (
    address,
    base_path,
    documents,
    inventory,
    read_text,
    receipt_path,
    validate_meta,
)
from .model import (
    Error,
    body_text,
    decode,
    digest,
    fields,
    forward,
    new_id,
    now,
    oid,
    provenance,
    require,
    slug,
    stored,
    string,
    tags,
    uid,
)
from .storage import locked, save


def initialize(remote):
    remote.writable()
    snap = remote.fetch(empty_ok=True)
    if snap is None:
        descriptor = {
            "format_version": 1,
            "repository_id": new_id(),
            "index_format_version": 1,
            "analyzer_id": "unicode-word-v1",
        }
        commit = remote.candidate(
            None, {"rctx.json": remote.blob(stored(descriptor))}, "Initialize RCTX"
        )
        remote.publish(commit)
        snap = remote.fetch()
    return {"repository_id": snap.id, "snapshot": snap.head}


def published_at(snap, path):
    commit = snap.remote.run("log", "-1", "--format=%H", "--diff-filter=A", snap.head, "--", path)
    value = commit.stdout.decode().strip()
    require(value, "Receipt origin missing", "REPOSITORY_INVALID")
    return oid(value)


def request_digest(request, repository_id):
    return digest({**request, "alias": repository_id})


def committed(snap, path, receipt, replay=True):
    require(
        isinstance(receipt, dict)
        and receipt.get("transaction_id") == path.split("/")[-1][:-5]
        and isinstance(receipt.get("operations"), list),
        "Invalid transaction receipt",
        "REPOSITORY_INVALID",
    )
    results = []
    for op in receipt["operations"]:
        require(
            isinstance(op, dict) and "namespace" in op,
            "Invalid receipt operation",
            "REPOSITORY_INVALID",
        )
        target = f"{snap.remote.alias}/{slug(op['namespace'])}"
        if "item_id" in op:
            target += "/" + uid(op["item_id"])
        results.append({**op, "address": target})
    return {
        "status": "committed",
        "transaction_id": receipt["transaction_id"],
        "repository_id": snap.id,
        "already_committed": replay,
        "published_snapshot": published_at(snap, path),
        "results": results,
    }


def status(remote, tx):
    snap = remote.fetch()
    path = receipt_path(tx)
    if path not in snap.tree:
        return {"status": "not_observed", "transaction_id": tx, "snapshot": snap.head}
    return committed(snap, path, snap.json(path))


def validate_ops(operations, *, maintenance=False):
    require(
        isinstance(operations, list) and 1 <= len(operations) <= 100, "Expected 1 to 100 operations"
    )
    keys = set()
    for op in operations:
        require(isinstance(op, dict), "Expected an operation object")
        kind = op.get("op")
        required, optional = {"op", "namespace"}, set()
        if kind == "create_namespace":
            optional.update(("display_name", "description"))
        elif kind == "create_memory":
            required.add("body")
            optional.update(("title", "tags", "provenance", "item_id"))
        elif kind == "update_memory":
            required.update(("item_id", "expected_revision"))
            optional.update(("body", "title", "tags", "provenance"))
            require(op.keys() & optional, "An update requires changed fields")
        elif kind == "delete_memory":
            required.update(("item_id", "expected_revision"))
        elif kind == "reindex_memory" and maintenance:
            required.update(("item_id", "expected_revision", "body_oid", "meta_oid"))
            oid(op.get("body_oid"))
            oid(op.get("meta_oid"))
        else:
            raise Error("INVALID_ARGUMENT", "Unknown operation")
        fields(op, required, optional)
        slug(op["namespace"])
        if "item_id" in op:
            uid(op["item_id"])
        if "expected_revision" in op:
            uid(op["expected_revision"])
        if "body" in op:
            op["body"] = body_text(op["body"])
        for name, maximum in (("title", 256), ("display_name", 256), ("description", 2048)):
            if name in op:
                op[name] = string(op[name], maximum, name)
        if "provenance" in op:
            op["provenance"] = provenance(op["provenance"])
        if "tags" in op:
            op["tags"] = tags(op["tags"])
        key = (op["namespace"], op.get("item_id"))
        if kind == "create_namespace" or "item_id" in op:
            require(key not in keys, "Duplicate operation target")
            keys.add(key)


def submit(
    registry,
    alias,
    operations,
    tx=None,
    base=None,
    strict=None,
    *,
    actor=None,
    supersedes=None,
    approval=None,
    maintenance=False,
):
    tx = new_id() if tx is None else uid(tx)
    validate_ops(operations, maintenance=maintenance)
    if strict is not None:
        oid(strict)
    if base is not None:
        oid(base)
    client = registry.remote(alias)
    client.writable()
    actor = actor or {"actor": getpass.getuser(), "agent": "rctx"}
    request = {
        "operations": operations,
        "alias": alias,
        "actor": actor,
        "base": base,
        "strict": strict,
        "supersedes": supersedes,
        "approval": approval,
    }
    journal = registry.home / "pending" / (tx + ".json")
    with locked(journal.parent / (tx[:2] + ".lock")):
        if journal.exists():
            intent = decode(journal.read_bytes())
            require(
                intent["request"] == request,
                "Transaction ID has different input",
                "IDEMPOTENCY_MISMATCH",
            )
        else:
            snap = client.fetch(at=base)
            path = receipt_path(tx)
            if path in snap.tree:
                receipt = snap.json(path)
                require(
                    isinstance(receipt, dict)
                    and receipt.get("input_sha256") == request_digest(request, snap.id),
                    "Transaction ID has different input",
                    "IDEMPOTENCY_MISMATCH",
                )
                return committed(snap, path, receipt)
            namespaces, _ = inventory(snap)
            frozen = []
            for operation in operations:
                op = operation.copy()
                if op["op"] == "create_namespace":
                    op["namespace_id"] = new_id()
                else:
                    require(op["namespace"] in namespaces, "Unknown namespace", "NOT_FOUND")
                    op["namespace_id"] = namespaces[op["namespace"]]["namespace_id"]
                if op["op"] == "create_memory" and "item_id" not in op:
                    op["item_id"] = new_id()
                if op["op"] in ("create_memory", "update_memory"):
                    op["new_revision"] = new_id()
                frozen.append(op)
            intent = {
                "transaction_id": tx,
                "request": request,
                "operations": frozen,
                "time": now(),
                "repository_id": snap.id,
                "original_snapshot": snap.head,
            }
            save(journal, intent)
        return finish(client, intent, journal)


def retry(registry, tx):
    journal = registry.home / "pending" / (uid(tx) + ".json")
    with locked(journal.parent / (tx[:2] + ".lock")):
        require(journal.is_file(), "No pending transaction. Check transaction status.", "NOT_FOUND")
        intent = decode(journal.read_bytes())
        return finish(registry.remote(intent["request"]["alias"]), intent, journal)


def finish(client, intent, journal):
    client.writable()
    tx = intent["transaction_id"]
    path = receipt_path(tx)
    request = intent["request"]
    uncertain = False
    for attempt in range(5):
        try:
            snap = client.fetch()
        except Error as exc:
            if uncertain:
                raise Error(
                    "OUTCOME_UNKNOWN",
                    "Could not verify publication. Retry this transaction ID.",
                    transaction_id=tx,
                ) from exc
            raise
        require(snap.id == intent["repository_id"], "Repository changed", "REPOSITORY_INVALID")
        if path in snap.tree:
            receipt = snap.json(path)
            # A second client may independently freeze generated IDs for the same caller input.
            require(
                isinstance(receipt, dict)
                and receipt.get("input_sha256") == request_digest(request, snap.id),
                "Transaction ID has different input",
                "IDEMPOTENCY_MISMATCH",
            )
            result = committed(snap, path, receipt)
            journal.unlink()
            return result
        if request["strict"] and request["strict"] != snap.head:
            raise Error(
                "VERSION_CONFLICT",
                "Strict snapshot dependency changed",
                transaction_id=tx,
                latest_snapshot=snap.head,
                requires_review=True,
            )
        try:
            changes, results = apply_ops(snap, intent)
        except Error as exc:
            if exc.code == "VERSION_CONFLICT":
                save(journal.with_suffix(".conflict"), exc.details)
            raise
        receipt_ops = [{k: v for k, v in op.items() if k != "address"} for op in results]
        receipt = {
            "schema_version": 1,
            "transaction_id": tx,
            "request_sha256": digest(intent),
            "input_sha256": request_digest(request, snap.id),
            "actor": request["actor"],
            "operations": receipt_ops,
            "supersedes_transaction_id": request["supersedes"],
            "approval_sha256": request["approval"],
        }
        changes[path] = client.blob(stored(receipt))
        candidate = client.candidate(snap.head, changes, f"RCTX transaction {tx}")
        try:
            outcome = client.publish(candidate)
        except Error as exc:
            if exc.code != "GIT_UNAVAILABLE":
                raise
            outcome = "unknown"
        if outcome == "accepted":
            client.record_publication(candidate, snap.descriptor)
            journal.unlink()
            return {
                "status": "committed",
                "already_committed": False,
                "published_snapshot": candidate,
                "transaction_id": tx,
                "repository_id": snap.id,
                "results": results,
            }
        uncertain = outcome == "unknown"
        time.sleep(random.uniform(0, 0.1 * 2**attempt))
    try:
        latest = client.fetch()
    except Error as exc:
        if uncertain:
            raise Error(
                "OUTCOME_UNKNOWN", "Could not verify final push", transaction_id=tx
            ) from exc
        raise
    if path in latest.tree:
        receipt = latest.json(path)
        require(
            isinstance(receipt, dict)
            and receipt.get("input_sha256") == request_digest(request, latest.id),
            "Transaction ID has different input",
            "IDEMPOTENCY_MISMATCH",
        )
        result = committed(latest, path, receipt)
        journal.unlink()
        return result
    raise Error(
        "OUTCOME_UNKNOWN" if uncertain else "RETRY_EXHAUSTED",
        "Check transaction status or retry the same ID",
        transaction_id=tx,
    )


def conflict(snap, intent, op, current, tomb=None):
    base = None
    if "expected_revision" in op:
        original = snap.remote.fetch(at=intent["original_snapshot"])
        previous = next(documents(original, op["namespace"], op["item_id"], deep=True), None)
        if previous and previous[0]["revision"] == op["expected_revision"]:
            base = previous[0]
    raise Error(
        "VERSION_CONFLICT",
        "Target precondition failed",
        transaction_id=intent["transaction_id"],
        latest_snapshot=snap.head,
        expected_revision=op.get("expected_revision"),
        current_revision=(current or {}).get("revision"),
        base=base,
        remote=current,
        tombstone=tomb,
        proposed=op,
        requires_review=True,
    )


def apply_ops(snap, intent):
    changes, results = {}, []
    tx, stamp = intent["transaction_id"], intent["time"]
    actor = intent["request"]["actor"]
    remote = snap.remote
    for op in intent["operations"]:
        kind, ns, ns_id = op["op"], op["namespace"], op["namespace_id"]
        ns_path = f"namespaces/{ns}/namespace.json"
        result = {
            "op": kind,
            "namespace": ns,
            "address": f"{remote.alias}/{ns}",
            "namespace_id": ns_id,
        }
        if kind == "create_namespace":
            if ns_path in snap.tree:
                conflict(snap, intent, op, snap.json(ns_path))
            desc = {
                "schema_version": 1,
                "slug": ns,
                "namespace_id": ns_id,
                "created_at": stamp,
                "display_name": op.get("display_name", ns),
                "description": op.get("description", ""),
            }
            changes[ns_path] = remote.blob(stored(desc))
        else:
            require(
                ns_path in snap.tree and snap.json(ns_path)["namespace_id"] == ns_id,
                "Namespace identity changed",
                "REPOSITORY_INVALID",
            )
            item = op["item_id"]
            root = base_path(ns, item) + "/"
            meta_path, body_path, index_path = [
                root + p for p in ("meta.json", "memory.md", "index.json")
            ]
            tomb_path = f"namespaces/{ns}/tombstones/{item}.json"
            result.update(item_id=item, address=result["address"] + "/" + item)
            meta = snap.json(meta_path) if meta_path in snap.tree else None
            if kind != "reindex_memory" and any(
                p in snap.tree for p in (meta_path, body_path, index_path)
            ):
                existing = next(documents(snap, ns, item, deep=True))[0]
            else:
                existing = None
            tomb = snap.json(tomb_path) if tomb_path in snap.tree else None
            if tomb or (kind == "create_memory" and meta is not None):
                conflict(snap, intent, op, existing, tomb)
            if kind != "create_memory" and (
                meta is None or meta["revision"] != op["expected_revision"]
            ):
                conflict(snap, intent, op, existing)
            if kind == "delete_memory":
                changes.update(dict.fromkeys([meta_path, body_path, index_path]))
                tomb = {
                    "item_id": item,
                    "namespace_id": ns_id,
                    "previous_revision": meta["revision"],
                    "transaction_id": tx,
                    "deleted_at": stamp,
                    "actor": actor,
                }
                changes[tomb_path] = remote.blob(stored(tomb))
                result["previous_revision"] = meta["revision"]
            elif kind == "reindex_memory":
                body_oid, meta_oid = snap.tree[body_path][0], snap.tree[meta_path][0]
                require(
                    (body_oid, meta_oid) == (op["body_oid"], op["meta_oid"]),
                    "Repair source changed",
                    "VERSION_CONFLICT",
                )
                body = read_text(snap.blobs([body_path])[body_path])
                changes[index_path] = remote.blob(stored(forward(meta, body, body_oid, meta_oid)))
                result["revision"] = meta["revision"]
            else:
                body = op.get("body", existing["body"] if existing else "")
                if meta is None:
                    meta = {
                        "schema_version": 1,
                        "namespace_id": ns_id,
                        "item_id": item,
                        "created_at": stamp,
                        "created_by": actor,
                        "tags": [],
                        "provenance": [],
                        "title": next(
                            (s.strip()[:256] for s in body.splitlines() if s.strip()), ""
                        ),
                    }
                meta.update({k: op[k] for k in ("title", "tags", "provenance") if k in op})
                meta.update(
                    revision=op["new_revision"],
                    updated_at=stamp,
                    updated_by=actor,
                    last_transaction_id=tx,
                )
                validate_meta(meta, ns_id, item)
                require(len(stored(meta)) <= 16384, "Metadata exceeds 16 KiB", "SIZE_LIMIT")
                body_oid, meta_oid = remote.blob(body.encode()), remote.blob(stored(meta))
                idx = forward(meta, body, body_oid, meta_oid)
                changes.update(
                    {meta_path: meta_oid, body_path: body_oid, index_path: remote.blob(stored(idx))}
                )
                result["revision"] = meta["revision"]
        results.append(result)
    return changes, results


def reindex(registry, alias):
    client = registry.remote(alias)
    client.writable()
    snap = client.fetch()
    namespaces, triples = inventory(snap)
    ops = []
    for (ns, item), entries in triples.items():
        require(
            {"meta.json", "memory.md"} <= entries <= {"meta.json", "memory.md", "index.json"},
            "Cannot repair incomplete source",
            "REPOSITORY_INVALID",
        )
        root = base_path(ns, item) + "/"
        mp, bp, ip = [root + name for name in ("meta.json", "memory.md", "index.json")]
        meta = snap.json(mp)
        validate_meta(meta, namespaces[ns]["namespace_id"], item)
        body = read_text(snap.blobs([bp])[bp])
        bo, mo = snap.tree[bp][0], snap.tree[mp][0]
        expected = stored(forward(meta, body, bo, mo))
        if ip in snap.tree and snap.blobs([ip])[ip] == expected:
            continue
        receipt = receipt_path(meta["last_transaction_id"])
        require(receipt in snap.tree, "Missing source receipt", "REPOSITORY_INVALID")
        origin = published_at(snap, receipt)
        for path, blob in ((bp, bo), (mp, mo)):
            original = (
                client.run("rev-parse", "--verify", origin + ":" + path).stdout.decode().strip()
            )
            require(
                original == blob,
                "Source edited outside RCTX. Restore its committed revision.",
                "REPOSITORY_INVALID",
            )
        ops.append(
            {
                "op": "reindex_memory",
                "namespace": ns,
                "item_id": item,
                "expected_revision": meta["revision"],
                "body_oid": bo,
                "meta_oid": mo,
            }
        )
    if not ops:
        return {"status": "valid", "snapshot": snap.head}
    return submit(registry, alias, ops, base=snap.head, maintenance=True)


def history(registry, target):
    alias, ns, item = address(target, 3)
    client = registry.remote(alias)
    snap = client.fetch()
    path = base_path(ns, item) + "/meta.json"
    commits = (
        client.run("log", "-101", "--format=%H", snap.head, "--", path).stdout.decode().splitlines()
    )
    require(commits, "No memory history", "NOT_FOUND")
    rows = []
    for commit in commits[:100]:
        raw = client.run("show", commit + ":" + path, check=False)
        rows.append(
            {
                "snapshot": commit,
                "revision": decode(raw.stdout)["revision"] if not raw.returncode else None,
            }
        )
    return {
        "address": target,
        "snapshot": snap.head,
        "history": rows,
        "truncated": len(commits) > 100,
    }
