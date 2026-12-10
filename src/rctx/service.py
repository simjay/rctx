"""Shared application commands for shell and agent clients."""

from uuid import UUID, uuid5

from .catalog import address, documents
from .model import decode, digest, fields, require, uid
from .transactions import submit, validate_ops


def write(registry, kind, target, *, tx=None, base=None, **values):
    ns_operation = kind in ("create_namespace", "create_memory")
    alias, ns, *item = address(target, 2 if ns_operation else 3)
    op = {"op": kind, "namespace": ns, **{k: v for k, v in values.items() if v is not None}}
    if item:
        op["item_id"] = item[0]
    return submit(registry, alias, [op], tx, base)


def batch(registry, remote, request, *, confirm_delete=False):
    fields(request, ["operations"], ["transaction_id", "base_snapshot", "strict_snapshot"])
    ops = request["operations"]
    validate_ops(ops)
    require(
        confirm_delete or all(op["op"] != "delete_memory" for op in ops),
        "Confirm deletion. Prior snapshots retain the content.",
    )
    return submit(
        registry,
        remote,
        ops,
        request.get("transaction_id"),
        request.get("base_snapshot"),
        request.get("strict_snapshot"),
    )


def resolve(registry, tx, patch, approval=None):
    """Review one conflicted item while retaining the complete original batch."""
    uid(tx)
    frozen_path = registry.home / "pending" / (tx + ".json")
    evidence_path = frozen_path.with_suffix(".conflict")
    require(frozen_path.exists() and evidence_path.exists(), "No recorded conflict", "NOT_FOUND")
    intent, conflict = (decode(p.read_bytes()) for p in (frozen_path, evidence_path))
    original = conflict["proposed"]
    require(
        original["op"] in ("update_memory", "delete_memory") and conflict["current_revision"],
        "This resolution requires a live conflicted item",
    )
    fields(patch, ["expected_revision", "op"], ["title", "body", "tags", "provenance"])
    require(
        patch["op"] in ("update_memory", "delete_memory")
        and patch["expected_revision"] == conflict["current_revision"],
        "Resolution must name the reviewed live revision",
        "APPROVAL_MISMATCH",
    )
    req = intent["request"]
    operations = []
    for op, frozen in zip(req["operations"], intent["operations"], strict=True):
        if frozen == original:
            op = {"namespace": original["namespace"], "item_id": original["item_id"], **patch}
        elif op["op"] == "create_memory":
            op = {**op, "item_id": frozen["item_id"]}
        operations.append(op)
    validate_ops(operations)
    proposal = {
        "supersedes": tx,
        "remote": req["alias"],
        "repository_id": intent["repository_id"],
        "base_snapshot": conflict["latest_snapshot"],
        "strict_snapshot": req["strict"],
        "operations": operations,
    }
    binding = digest(proposal)
    if approval is None:
        return {"status": "review_required", "proposal": proposal, "approval_sha256": binding}
    require(binding == approval, "Approval differs from proposal", "APPROVAL_MISMATCH")
    new_tx = str(uuid5(UUID(tx), binding))
    return submit(
        registry,
        req["alias"],
        operations,
        new_tx,
        conflict["latest_snapshot"],
        req["strict"],
        actor=req["actor"],
        supersedes=tx,
        approval=binding,
    )


def doctor(registry, alias, deep=False):
    snap = registry.remote(alias).fetch()
    return {
        "status": "valid",
        "snapshot": snap.head,
        "deep": deep,
        "documents": sum(1 for _ in documents(snap, deep=deep)),
    }
