"""Versioned complete manifests and traversal of committed history."""

from .documents import FORMAT
from .model import Error, decode, require, slug, uid
from .storage import Backend, object_name


def snapshot(store: Backend, key, head=None, *, ref=None):
    head = head or store.head(key)
    require(head, "Missing context history", "NOT_FOUND")
    manifest = decode(store.read(head, ref or head.ref))
    require(
        isinstance(manifest, dict) and manifest.get("schema") == 1 and manifest.get("id") == key,
        "Unsupported manifest schema or identity",
        "REPOSITORY_INVALID",
    )
    if key != "catalog":
        require(
            manifest.get("format") == FORMAT,
            "Unsupported memory format",
            "UNSUPPORTED_FORMAT",
        )
    try:
        if manifest["parent"] is not None:
            object_name(manifest["parent"])
        receipt = manifest["receipt"]
        uid(receipt["transaction_id"])
        object_name(receipt["input_sha256"])
        require(
            isinstance(receipt["results"], list), "Invalid receipt operations", "REPOSITORY_INVALID"
        )
        if key == "catalog":
            for name, cid in manifest["names"].items():
                slug(name)
                uid(cid)
            for name, ids in manifest["past"].items():
                slug(name)
                require(isinstance(ids, list), "Invalid retired names", "REPOSITORY_INVALID")
                for cid in ids:
                    uid(cid)
        else:
            uid(manifest["default"])
            require(
                isinstance(manifest["deleted"], bool)
                and isinstance(manifest["description"], str)
                and isinstance(manifest["items"], dict)
                and isinstance(manifest["tombstones"], dict),
                "Invalid context metadata",
                "REPOSITORY_INVALID",
            )
            for item_id, item in manifest["items"].items():
                uid(item_id)
                uid(item["revision"])
                object_name(item["content"])
                require(
                    isinstance(item["title"], str)
                    and isinstance(item["tags"], list)
                    and all(isinstance(t, str) for t in item["tags"])
                    and item_id not in manifest["tombstones"],
                    "Invalid item metadata",
                    "REPOSITORY_INVALID",
                )
    except (KeyError, TypeError, AttributeError, Error) as exc:
        raise Error("REPOSITORY_INVALID", "Malformed snapshot metadata") from exc
    return manifest


def versions(store, key, head):
    ref = head.ref if head else None
    while ref:
        manifest = snapshot(store, key, head, ref=ref)
        yield ref, manifest
        ref = manifest["parent"]


def pinned(store, cid, at=None):
    head = store.head(cid)
    require(head, "Context history missing", "REPOSITORY_INVALID")
    if at and at != head.ref:
        object_name(at)
        for ref, manifest in versions(store, cid, head):
            if ref == at:
                return head, ref, manifest
        raise Error("NOT_FOUND", "Snapshot outside this context history")
    return head, head.ref, snapshot(store, cid, head)
