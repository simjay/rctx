"""Name discovery, pinned manifests, and exact Markdown reads."""

from .documents import read_body
from .model import Error, require, slug, uid
from .snapshots import pinned, snapshot


def target(registry, value):
    """store/context[/item] or context[#item] in the default store."""
    path, sep, item = value.partition("#")
    parts = path.split("/")
    if len(parts) == 1:
        alias, name = registry.default(), parts[0]
    elif len(parts) == 2:
        alias, name = parts
        # A UUID can name a context as well as an item. Never guess a mutation target.
        if not sep:
            try:
                item_id = uid(name)
            except Error:
                item_id = None
            if item_id and alias not in registry.aliases():
                alias, name, item = registry.default(), alias, item_id
            elif item_id and alias in names(registry.store(registry.default()))[1]["names"]:
                raise Error(
                    "AMBIGUOUS_TARGET",
                    "Use context#item for an item or store/context/ for a context",
                )
    else:
        require(len(parts) == 3 and not sep, "Expected store/context/item")
        alias, name, item = parts
    return slug(alias), slug(name), uid(item) if sep or item else None


def names(store):
    head = store.head("catalog")
    return head, snapshot(store, "catalog", head) if head else {
        "names": {},
        "past": {},
        "id": "catalog",
    }


def lookup(store, name):
    _, catalog = names(store)
    cid = catalog["names"].get(name)
    require(cid, "Unknown context", "NOT_FOUND")
    return cid


def live(manifest):
    require(not manifest["deleted"], "Context has been deleted", "NOT_FOUND")


def pull(registry, address, limit=20, cursor=None, at=None, *, all_items=False):
    alias, name, item = target(registry, address)
    store = registry.store(alias)
    _, mapping = names(store)
    current = mapping["names"].get(name)
    candidates = list(dict.fromkeys(filter(None, [current, *mapping["past"].get(name, [])])))
    require(candidates, "Unknown context", "NOT_FOUND")
    after = ""
    if cursor:
        parts = cursor.split("/")
        require(
            len(parts) == 3 and parts[0] in candidates and not item and not at,
            "Cursor belongs to another context",
        )
        cid, at, after = parts
        uid(after)
        candidates = [cid]
    if not at:
        require(current, "Unknown context", "NOT_FOUND")
        candidates = [current]
    for cid in candidates:
        try:
            head, ref, manifest = pinned(store, cid, at)
            break
        except Error as exc:
            if exc.code != "NOT_FOUND":
                raise
    else:
        raise Error("NOT_FOUND", "Unknown snapshot for this context")
    live(manifest)
    prefix = f"{alias}/{name}"
    result = {"address": prefix, "context_id": cid, "revision": ref, "snapshot": ref}
    items = manifest["items"]

    def row(i):
        return {
            **{k: items[i][k] for k in ("title", "tags", "revision")},
            "item_id": i,
            "address": prefix + "/" + i,
            "snapshot": ref,
            "body": read_body(store, head, items[i]),
        }

    if item:
        require(item in items, "Unknown item", "NOT_FOUND")
        return {**result, **row(item)}
    require(1 <= limit <= 100, "Limit must be 1 to 100")
    ids = sorted(i for i in items if i > after)
    selected = ids if all_items else ids[:limit]
    return {
        **result,
        "items": [row(i) for i in selected],
        "next_cursor": f"{cid}/{ref}/{selected[-1]}" if len(selected) < len(ids) else None,
    }


def contexts(registry, alias=None, *, searchable=False):
    seen = set()
    for label in [alias] if alias else registry.aliases():
        config = registry.config(label)
        if searchable and not config["search"]:
            require(alias is None, "Search disabled for this store", "READ_DISABLED")
            continue
        store = registry.store(label)
        _, catalog = names(store)
        for name, cid in sorted(catalog["names"].items()):
            _, ref, manifest = pinned(store, cid)
            if manifest["deleted"]:
                continue
            require(cid not in seen, "Duplicate context in scope", "DUPLICATE_REMOTE")
            seen.add(cid)
            yield (
                {
                    "address": f"{label}/{name}",
                    "name": name,
                    "context_id": cid,
                    "snapshot": ref,
                    "revision": ref,
                    "description": manifest["description"],
                    "item_count": len(manifest["items"]),
                },
                manifest,
            )


def discovery(registry, alias=None, scope=None):
    """Expose only public, pinned metadata to retrieval strategies."""
    for ctx, manifest in contexts(registry, alias, searchable=True):
        if scope and scope != ctx["address"]:
            continue
        yield ctx
        for item_id, item in manifest["items"].items():
            yield {
                "address": ctx["address"] + "/" + item_id,
                "name": item["title"],
                "tags": item["tags"],
                "revision": item["revision"],
                "snapshot": ctx["snapshot"],
                "context_id": ctx["context_id"],
            }


def list_contexts(registry, remote=None):
    return {"contexts": [row for row, _ in contexts(registry, remote)]}
