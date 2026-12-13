"""Application commands shared by the CLI and optional MCP transport."""

from . import catalog, snapshots, transactions
from .model import decode, digest, fields, require, uid


def mutate(registry, address, op, *, tx=None, strict=None, confirmed=False):
    require(
        confirmed or op["op"] not in ("delete", "forget"), "Confirm deletion of the exact target"
    )
    alias, name, item = catalog.target(registry, address)
    if item:
        require(op["op"] in ("update", "delete"), "Use an explicit item operation")
        op = {**op, "item_id": item}
    return transactions.submit(registry, alias, name, [op], tx=tx, strict=strict)


def batch(registry, address, request, *, confirm_delete=False):
    alias, name, item = catalog.target(registry, address)
    require(not item, "A batch targets one context")
    fields(request, ["operations"], ["transaction_id", "strict_snapshot"])
    ops = request["operations"]
    transactions.validate(ops)
    require(
        all(op["op"] in ("append", "create", "update", "delete") for op in ops),
        "Expected item operations",
    )
    require(confirm_delete or all(op["op"] != "delete" for op in ops), "Confirm deletion")
    return transactions.submit(
        registry,
        alias,
        name,
        ops,
        tx=request.get("transaction_id"),
        strict=request.get("strict_snapshot"),
    )


def resolve(registry, tx, patch, approval=None):
    path = registry.home / "pending" / (uid(tx) + ".conflict")
    require(path.is_file(), "No recorded conflict", "NOT_FOUND")
    intent = decode(path.with_suffix(".json").read_bytes())
    detail = decode(path.read_bytes())
    index = detail["operation_index"]
    current = detail["latest"]
    require(
        index is not None and current and "body" in current,
        "Resolution requires a live item. Retain the intent or cancel it explicitly.",
    )
    req = intent["request"]
    ops = [dict(op) for op in req["ops"]]
    fields(patch, ["op", "expected_revision"], ["body", "tags", "title"])
    require(
        patch["op"] in ("update", "delete") and patch["expected_revision"] == current["revision"],
        "Resolution must name the reviewed revision",
        "APPROVAL_MISMATCH",
    )
    item = detail["proposed"]["item_id"]
    for i, op in enumerate(ops):
        if op["op"] == "create":
            op.setdefault("item_id", transactions.derived(tx, i))
        if op["op"] == "update":
            op.setdefault("item_id", intent["default_item"])
    ops[index] = {**patch, "item_id": item}
    transactions.validate(ops)
    proposal = {
        "supersedes": tx,
        "store": req["alias"],
        "context": req["name"],
        "context_id": intent["id"],
        "reviewed_snapshot": detail["latest_snapshot"],
        "operations": ops,
        "strict_snapshot": req["strict"],
    }
    binding = digest(proposal)
    if approval is None:
        return {"status": "review_required", "proposal": proposal, "approval_sha256": binding}
    require(binding == approval, "Approval differs from proposal", "APPROVAL_MISMATCH")
    return transactions.submit(
        registry,
        req["alias"],
        req["name"],
        ops,
        tx=transactions.derived(tx, binding),
        strict=req["strict"],
        required_id=intent["id"],
        supersedes=tx,
        approval=binding,
    )


def history(registry, address):
    alias, name, item = catalog.target(registry, address)
    store = registry.store(alias)
    cid = catalog.lookup(store, name)
    rows = []
    for ref, manifest in snapshots.versions(store, cid, store.head(cid)):
        record = manifest["receipt"]
        if not item or any(row.get("item_id") == item for row in record["results"]):
            rows.append({"snapshot": ref, **record})
        if len(rows) == 101:
            break
    require(rows, "No history", "NOT_FOUND")
    return {"history": rows[:100], "truncated": len(rows) > 100}


def doctor(registry, alias):
    count = 0
    for ctx, manifest in catalog.contexts(registry, alias):
        count += len(
            catalog.pull(registry, ctx["address"], at=ctx["snapshot"], all_items=True)["items"]
        )
    return {"status": "valid", "documents": count}


def export(registry, address):
    page = catalog.pull(registry, address, all_items=True)
    bodies = [page["body"]] if "body" in page else [r["body"] for r in page["items"]]
    return {"markdown": "\n\n".join(bodies), "snapshot": page["snapshot"]}
