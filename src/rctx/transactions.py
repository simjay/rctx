"""Freeze intent, validate item preconditions, and publish one context snapshot."""

import os
import random
import time
from uuid import UUID, uuid5

from . import catalog, snapshots
from .documents import FORMAT, append_body, prepare_body, read_body
from .model import (
    Error,
    body_text,
    decode,
    digest,
    fields,
    new_id,
    now,
    require,
    slug,
    stored,
    string,
    tags,
    uid,
)
from .storage import checksum, object_name, write_file


def derived(tx, label):
    return str(uuid5(UUID(tx), str(label)))


def validate(ops):
    require(isinstance(ops, list) and 1 <= len(ops) <= 100, "Expected 1 to 100 operations")
    targets = set()
    for op in ops:
        require(isinstance(op, dict), "Expected operation object")
        kind = op.get("op")
        if kind in ("append", "create"):
            fields(
                op,
                ["op", "body"],
                ["item_id", "title", "tags"] if kind == "create" else ["title", "tags"],
            )
        elif kind in ("update", "delete"):
            fields(
                op,
                ["op", "expected_revision"]
                if kind == "update"
                else ["op", "item_id", "expected_revision"],
                ["item_id", "body", "title", "tags"] if kind == "update" else [],
            )
            uid(op["expected_revision"])
            require(kind == "delete" or op.keys() & {"body", "title", "tags"}, "Empty update")
        elif kind in ("new", "rename", "forget"):
            require(len(ops) == 1, "Lifecycle requests must be separate")
            if kind == "new":
                fields(op, ["op"], ["description"])
                string(op.get("description", ""), 2048, "description")
            elif kind == "rename":
                fields(op, ["op", "name"])
                slug(op["name"])
            else:
                fields(op, ["op", "expected_revision"])
                object_name(op["expected_revision"])
        else:
            raise Error("INVALID_ARGUMENT", "Unknown operation")
        if "item_id" in op:
            item = uid(op["item_id"])
            require(item not in targets, "Duplicate operation target")
            targets.add(item)
        if "body" in op:
            body_text(op["body"])
        if "title" in op:
            string(op["title"], 256, "title")
        if "tags" in op:
            tags(op["tags"])


def receipt(ref, manifest):
    record = manifest["receipt"]
    if manifest["id"] == "catalog":
        ref = record["results"][0]["revision"]
    return {**record, "published_snapshot": ref, "status": "committed"}


def find_receipt(store, key, head, tx, stop=None):
    for ref, manifest in snapshots.versions(store, key, head):
        if manifest["receipt"]["transaction_id"] == tx:
            return receipt(ref, manifest)
        if ref == stop:
            break
    return None


def replay(found, fingerprint):
    require(
        found["input_sha256"] == fingerprint,
        "Transaction ID has different input",
        "IDEMPOTENCY_MISMATCH",
    )
    return {**found, "already_committed": True}


def submit(
    registry,
    alias,
    name,
    ops,
    *,
    tx=None,
    strict=None,
    required_id=None,
    supersedes=None,
    approval=None,
):
    validate(ops)
    if strict is not None:
        object_name(strict)
    alias, name = slug(alias), slug(name)
    require(registry.config(alias)["write"], "Store is read-only", "WRITE_DISABLED")
    request = {
        "alias": alias,
        "name": name,
        "ops": ops,
        "strict": strict,
        "required_id": required_id,
        "supersedes": supersedes,
        "approval": approval,
    }
    supplied = tx is not None
    tx = uid(tx) if supplied else new_id()
    path = registry.home / "pending" / (tx + ".json")
    fingerprint = digest(request)
    if not path.exists():
        store = registry.store(alias)
        catalog_head, mapping = catalog.names(store)
        kind = ops[0]["op"]
        key_is_catalog = kind in ("new", "rename")
        current = mapping["names"].get(name)
        current_head = store.head(current) if current and not key_is_catalog else None
        if supplied:
            # Retired bindings let another client reconcile a receipt after name reuse.
            heads = {"catalog": catalog_head} if key_is_catalog else {current: current_head}
            if not key_is_catalog:
                for retired in set(mapping["past"].get(name, [])) - heads.keys():
                    heads[retired] = store.head(retired)
            for key, pin in heads.items():
                found = find_receipt(store, key, pin, tx)
                if found:
                    return replay(found, fingerprint)
        cid = derived(tx, "context") if kind == "new" else current
        require(cid, "Unknown context", "NOT_FOUND")
        require(
            required_id is None or required_id == cid,
            "Context identity changed",
            "VERSION_CONFLICT",
        )
        stream = "catalog" if key_is_catalog else cid
        head = catalog_head if key_is_catalog else current_head
        append_guard = None
        default_item = None
        if kind not in ("new", "rename"):
            original = snapshots.snapshot(store, cid, head)
            catalog.live(original)
            default_item = original["default"]
            target_ids = [
                op.get("item_id", derived(tx, index) if op["op"] == "create" else default_item)
                for index, op in enumerate(ops)
            ]
            require(len(set(target_ids)) == len(target_ids), "Duplicate item target in batch")
            if any(op["op"] == "append" for op in ops):
                item_id = original["default"]
                item = original["items"].get(item_id, {})
                append_guard = {
                    "item_id": item_id,
                    "epoch": item.get("epoch"),
                    "revision": item.get("revision"),
                }
        if append_guard and supersedes:
            prior = decode((registry.home / "pending" / (uid(supersedes) + ".json")).read_bytes())
            append_guard = prior["append_guard"]
        frozen = {
            "request": request,
            "input_sha256": fingerprint,
            "transaction_id": tx,
            "id": cid,
            "stream": stream,
            "base": head.ref if head else None,
            "time": now(),
            "append_guard": append_guard,
            "default_item": default_item,
        }
        write_file(path, stored(frozen), exclusive=True)
    intent = decode(path.read_bytes())
    require(
        intent["input_sha256"] == fingerprint,
        "Transaction ID has different input",
        "IDEMPOTENCY_MISMATCH",
    )
    return finish(registry, intent)


def retry(registry, tx):
    path = registry.home / "pending" / (uid(tx) + ".json")
    require(path.exists(), "No local recovery intent", "NOT_FOUND")
    return finish(registry, decode(path.read_bytes()))


def conflict(intent, ref, index, base, latest, proposed, *, deleted_revision=None):
    raise Error(
        "VERSION_CONFLICT",
        "Reviewed target has changed",
        transaction_id=intent["transaction_id"],
        context_id=intent["id"],
        latest_snapshot=ref,
        operation_index=index,
        target=intent["request"]["alias"] + "/" + intent["request"]["name"],
        deleted_revision=deleted_revision,
        base=base,
        latest=latest,
        proposed=proposed,
        requires_review=True,
    )


def evidence(store, head, item):
    return {**item, "body": read_body(store, head, item)} if item else None


def item_base(store, intent, head, item_id, revision):
    for _, manifest in snapshots.versions(store, intent["id"], head):
        item = manifest["items"].get(item_id)
        if item and item["revision"] == revision:
            return evidence(store, head, item)
    return None


def apply_items(store, head, state, intent):
    req, tx = intent["request"], intent["transaction_id"]
    ref = head.ref
    items, objects, results = state["items"], {}, []
    if state["deleted"] or (req["strict"] and req["strict"] != ref):
        conflict(
            intent,
            ref,
            None,
            {"snapshot": req["strict"] or intent["base"]},
            {"snapshot": ref, "deleted": state["deleted"]},
            req["ops"],
        )
    for index, op in enumerate(req["ops"]):
        kind = op["op"]
        if kind == "forget":
            if ref != op["expected_revision"]:
                conflict(
                    intent, ref, index, {"snapshot": op["expected_revision"]}, {"snapshot": ref}, op
                )
            state["deleted"] = True
            results.append({"op": kind})
            continue
        if kind == "update" and "item_id" not in op:
            op = {**op, "item_id": intent["default_item"]}
        item_id = state["default"] if kind == "append" else op.get("item_id", derived(tx, index))
        current = items.get(item_id)
        if kind == "append":
            guard = intent["append_guard"]
            changed = guard["item_id"] != item_id or guard["epoch"] != (current or {}).get("epoch")
            metadata_changed = ("tags" in op or "title" in op) and guard["revision"] != (
                current or {}
            ).get("revision")
            if changed or metadata_changed:
                original_id = guard["item_id"]
                previous = item_base(store, intent, head, original_id, guard["revision"])
                conflict(
                    intent,
                    ref,
                    index,
                    previous,
                    evidence(store, head, items.get(original_id)),
                    {**op, "item_id": original_id},
                )
        if kind == "create" and (current or item_id in state["tombstones"]):
            conflict(intent, ref, index, None, evidence(store, head, current), op)
        if kind in ("update", "delete") and (
            not current or current["revision"] != op["expected_revision"]
        ):
            previous = item_base(store, intent, head, item_id, op["expected_revision"])
            conflict(
                intent,
                ref,
                index,
                previous,
                evidence(store, head, current),
                op,
                deleted_revision=state["tombstones"].get(item_id),
            )
        row = {
            "op": kind,
            "item_id": item_id,
            "address": req["alias"] + "/" + req["name"] + "/" + item_id,
        }
        if kind == "delete":
            state["tombstones"][item_id] = items.pop(item_id)["revision"]
            if item_id == state["default"]:
                state["default"] = derived(tx, "next default")
        else:
            item = dict(current or {"title": "", "tags": []})
            if "body" in op:
                value = op["body"]
                if kind == "append" and current:
                    old = read_body(store, head, current)
                    value = append_body(old, value)
                item["content"], data = prepare_body(value)
                objects[item["content"]] = data
                if not current:
                    item["title"] = next(
                        (s.strip()[:256] for s in value.splitlines() if s.strip()), ""
                    )
            if "title" in op:
                item["title"] = op["title"]
            if "tags" in op:
                item["tags"] = tags(op["tags"])
            item["revision"] = row["revision"] = derived(tx, f"revision-{index}")
            if kind != "append":
                item["epoch"] = item["revision"]
            items[item_id] = item
        results.append(row)
    return state, objects, results


def make_manifest(state, parent, intent, results):
    record = {k: intent[k] for k in ("transaction_id", "input_sha256", "time")}
    record.update(
        context_id=intent["id"],
        results=results,
        supersedes=intent["request"]["supersedes"],
        approval_sha256=intent["request"]["approval"],
    )
    return stored({**state, "schema": 1, "parent": parent, "receipt": record})


def genesis(store, intent):
    cid = intent["id"]
    op = intent["request"]["ops"][0]
    state = {
        "id": cid,
        "format": FORMAT,
        "description": op.get("description", ""),
        "items": {},
        "default": derived(cid, "default"),
        "tombstones": {},
        "deleted": False,
    }
    if not store.head(cid):
        store.publish(cid, None, make_manifest(state, None, intent, []), {})
    head = store.head(cid)
    require(head, "Could not confirm initial context", "OUTCOME_UNKNOWN")
    # Only this creation transaction can allocate this ID.
    origin = find_receipt(store, cid, head, intent["transaction_id"])
    require(
        origin and origin["input_sha256"] == intent["input_sha256"],
        "Context creation identity mismatch",
        "IDEMPOTENCY_MISMATCH",
    )
    return origin["published_snapshot"]


def apply_names(store, head, state, intent):
    req, cid = intent["request"], intent["id"]
    op, old = req["ops"][0], req["name"]
    name = op.get("name", old)
    names = state["names"]
    occupied = names.get(name)
    if occupied and not snapshots.snapshot(store, occupied)["deleted"]:
        conflict(intent, head.ref, 0, None, {"name": name, "context_id": occupied}, op)
    if op["op"] == "new":
        revision = genesis(store, intent)
    else:
        _, revision, manifest = snapshots.pinned(store, cid)
        if names.get(old) != cid or manifest["deleted"]:
            conflict(
                intent,
                head.ref,
                0,
                {"context_id": cid},
                {
                    "revision": revision,
                    "context_id": names.get(old),
                    "deleted": manifest["deleted"],
                },
                op,
            )
        del names[old]
        state["past"].setdefault(old, []).append(cid)
    if occupied:
        state["past"].setdefault(name, []).append(occupied)
    names[name] = cid
    return state, {}, [{"op": op["op"], "address": req["alias"] + "/" + name, "revision": revision}]


def finish(registry, intent):
    alias = intent["request"]["alias"]
    require(registry.config(alias)["write"], "Store is read-only", "WRITE_DISABLED")
    store = registry.store(alias)
    key, tx = intent["stream"], intent["transaction_id"]
    try:
        attempts = int(os.environ.get("RCTX_RETRY_LIMIT", "8"))
        require(1 <= attempts <= 100, "Retry limit must be 1 to 100")
    except ValueError as exc:
        raise Error("INVALID_ARGUMENT", "Invalid retry limit") from exc
    uncertain = False
    for attempt in range(attempts + 1):
        try:
            head = store.head(key)
            found = (
                find_receipt(store, key, head, tx, intent["base"])
                if head and head.ref != intent["base"]
                else None
            )
            if found:
                return replay(found, intent["input_sha256"])
            if attempt == attempts:
                break
            parent = head.ref if head else None
            if key == "catalog":
                state = (
                    snapshots.snapshot(store, key, head)
                    if head
                    else {"id": key, "names": {}, "past": {}}
                )
                state, objects, results = apply_names(store, head, state, intent)
            else:
                state = snapshots.snapshot(store, key, head)
                state, objects, results = apply_items(store, head, state, intent)
            data = make_manifest(state, parent, intent, results)
            if store.publish(key, head, data, objects):
                return {
                    **receipt(checksum(data), decode(data)),
                    "already_committed": False,
                    "attempts": attempt + 1,
                }
        except Error as exc:
            if exc.code == "VERSION_CONFLICT":
                write_file(registry.home / "pending" / (tx + ".conflict"), stored(exc.details))
            if exc.code not in ("OUTCOME_UNKNOWN", "TRANSPORT_ERROR"):
                if uncertain and exc.code in (
                    "ACCESS_DENIED",
                    "PUSH_REJECTED",
                    "GIT_ERROR",
                    "HISTORY_CHANGED",
                    "REPOSITORY_INVALID",
                ):
                    raise Error(
                        "OUTCOME_UNKNOWN",
                        "Unable to establish publication outcome",
                        transaction_id=tx,
                        cause=exc.code,
                    ) from exc
                raise
            uncertain |= exc.code == "OUTCOME_UNKNOWN"
        except OSError as exc:
            if uncertain:
                raise Error(
                    "OUTCOME_UNKNOWN", "Unable to reconcile publication", transaction_id=tx
                ) from exc
            raise
        time.sleep(random.uniform(0, min(0.5, 0.01 * 2 ** min(attempt, 8))))
    raise Error(
        "OUTCOME_UNKNOWN" if uncertain else "RETRY_EXHAUSTED",
        "Retry the same transaction ID",
        transaction_id=tx,
        attempts=attempts,
    )


def status(registry, alias, tx):
    uid(tx)
    store = registry.store(alias)
    head, mapping = catalog.names(store)
    found = find_receipt(store, "catalog", head, tx)
    if found:
        return found
    ids = set(mapping["names"].values())
    for retired in mapping["past"].values():
        ids.update(retired)
    for key in sorted(ids):
        found = find_receipt(store, key, store.head(key), tx)
        if found:
            return found
    return {"status": "not_observed", "transaction_id": tx}
