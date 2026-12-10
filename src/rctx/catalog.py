"""Snapshot-bound reads, index validation, and combined-corpus BM25."""

import math
import re
from collections import Counter, defaultdict

from .model import (
    Error,
    body_text,
    decode,
    fields,
    forward,
    oid,
    provenance,
    require,
    slug,
    string,
    tags,
    tokens,
    uid,
)


def address(value, parts):
    pieces = value.split("/")
    require(len(pieces) == parts, "Expected a qualified RCTX address")
    for part in pieces[:2]:
        slug(part)
    if parts == 3:
        uid(pieces[2])
    return pieces


def base_path(ns, item):
    return f"namespaces/{slug(ns)}/memories/{uid(item)}"


def receipt_path(tx):
    return f"transactions/{uid(tx)[:2]}/{tx}.json"


def inventory(snap):
    if snap.inventory is not None:
        return snap.inventory
    namespaces, triples, deleted = {}, defaultdict(set), set()
    for path in snap.tree:
        p = path.split("/")
        if p[0] == "rctx.json" and len(p) == 1:
            continue
        if (
            p[0] == "transactions"
            and len(p) == 3
            and path == receipt_path(p[-1].removesuffix(".json"))
        ):
            continue
        require(
            p[0] == "namespaces" and len(p) >= 3, "Unexpected managed path", "REPOSITORY_INVALID"
        )
        ns = slug(p[1])
        if p[2:] == ["namespace.json"]:
            data = snap.json(path)
            fields(
                data,
                [
                    "schema_version",
                    "namespace_id",
                    "slug",
                    "display_name",
                    "description",
                    "created_at",
                ],
            )
            require(
                type(data["schema_version"]) is int
                and data["schema_version"] == 1
                and data["slug"] == ns,
                "Invalid namespace descriptor",
                "REPOSITORY_INVALID",
            )
            uid(data["namespace_id"])
            namespaces[ns] = data
        elif len(p) == 5 and p[2] == "memories":
            triples[(ns, uid(p[3]))].add(p[4])
        elif len(p) == 4 and p[2] == "tombstones" and p[3].endswith(".json"):
            deleted.add((ns, uid(p[3][:-5])))
        else:
            raise Error("REPOSITORY_INVALID", "Unexpected namespace entry")
    require(
        all(ns in namespaces for ns, _ in triples.keys() | deleted)
        and not triples.keys() & deleted,
        "Invalid namespace membership",
        "REPOSITORY_INVALID",
    )
    snap.inventory = namespaces, triples
    return snap.inventory


def validate_meta(meta, ns_id, item):
    fields(
        meta,
        [
            "schema_version",
            "item_id",
            "revision",
            "namespace_id",
            "title",
            "tags",
            "created_at",
            "updated_at",
            "created_by",
            "updated_by",
            "last_transaction_id",
            "provenance",
        ],
    )
    require(
        type(meta["schema_version"]) is int
        and meta["schema_version"] == 1
        and meta["item_id"] == item
        and meta["namespace_id"] == ns_id
        and tags(meta["tags"]) == meta["tags"],
        "Invalid memory metadata",
        "REPOSITORY_INVALID",
    )
    for key in ("created_by", "updated_by"):
        fields(meta[key], ["actor", "agent"])
        for label in ("actor", "agent"):
            string(meta[key][label], 256, label)
    for key in ("created_at", "updated_at"):
        string(meta[key], 64, key)
    provenance(meta["provenance"])
    uid(meta["revision"])
    uid(meta["last_transaction_id"])
    string(meta["title"], 256, "title")


def validate_index(idx, meta, body_oid, meta_oid):
    fields(
        idx,
        [
            "index_format_version",
            "analyzer_id",
            "item_id",
            "revision",
            "source",
            "document_length",
            "terms",
        ],
    )
    src = idx["source"]
    fields(src, ["body_blob_oid", "meta_blob_oid", "searchable_sha256"])
    counts = idx["terms"]
    require(
        type(idx["index_format_version"]) is int
        and idx["index_format_version"] == 1
        and idx["analyzer_id"] == "unicode-word-v1"
        and idx["item_id"] == meta["item_id"]
        and idx["revision"] == meta["revision"]
        and src["body_blob_oid"] == body_oid
        and src["meta_blob_oid"] == meta_oid
        and isinstance(src["searchable_sha256"], str)
        and re.fullmatch("[0-9a-f]{64}", src["searchable_sha256"])
        and isinstance(counts, dict)
        and counts
        and all(t and type(n) is int and n > 0 for t, n in counts.items())
        and type(idx["document_length"]) is int
        and sum(counts.values()) == idx["document_length"],
        "Index does not match source blobs or counts",
        "INDEX_INVALID",
    )


def documents(snap, scope=None, item_id=None, *, deep=False, selected=None):
    namespaces, triples = inventory(snap)
    if scope is not None:
        require(scope in namespaces, "Unknown namespace", "NOT_FOUND")
    if selected is not None:
        keys = selected
    elif item_id is not None:
        key = (scope, item_id)
        keys = [key] if key in triples else []
    else:
        keys = sorted(key for key in triples if scope is None or key[0] == scope)
    for start in range(0, len(keys), 32):
        block = keys[start : start + 32]
        paths = []
        for ns, item in block:
            require(
                triples[ns, item] == {"meta.json", "memory.md", "index.json"},
                "Incomplete memory triple",
                "INDEX_INVALID",
            )
            prefix = base_path(ns, item) + "/"
            paths.extend([prefix + "meta.json", prefix + "index.json"])
            if deep:
                paths.append(prefix + "memory.md")
        blobs = snap.blobs(paths)
        for ns, item in block:
            prefix = base_path(ns, item) + "/"
            meta, idx = (decode(blobs[prefix + name]) for name in ("meta.json", "index.json"))
            validate_meta(meta, namespaces[ns]["namespace_id"], item)
            source = [snap.tree[prefix + name][0] for name in ("memory.md", "meta.json")]
            validate_index(idx, meta, *source)
            row = {
                "address": f"{snap.remote.alias}/{ns}/{item}",
                "snapshot": snap.head,
                "repository_id": snap.id,
                **meta,
            }
            if deep:
                body = read_text(blobs[prefix + "memory.md"])
                require(
                    forward(meta, body, *source) == idx,
                    "Index terms differ from body",
                    "INDEX_INVALID",
                )
                row["body"] = body
            yield row, idx


def read_text(data):
    try:
        body = data.decode()
    except UnicodeError as exc:
        raise Error("REPOSITORY_INVALID", "Invalid memory encoding") from exc
    require(body_text(body) == body, "Invalid stored line endings", "REPOSITORY_INVALID")
    return body


def get(registry, target, at=None):
    alias, ns, item = address(target, 3)
    snap = registry.remote(alias).fetch(at=at)
    for row, _ in documents(snap, ns, item, deep=True):
        return row
    raise Error("NOT_FOUND", "Memory absent at selected snapshot")


def pull(registry, target, limit=20, cursor=None, all_items=False):
    alias, ns = address(target, 2)
    require(1 <= limit <= 100, "Limit must be 1 to 100")
    at, after = None, ""
    if cursor:
        pieces = cursor.split("/")
        require(
            len(pieces) == 4 and pieces[:2] == [alias, ns], "Cursor belongs to another namespace"
        )
        at, after = oid(pieces[2]), uid(pieces[3])
    snap = registry.remote(alias).fetch(at=at)
    namespaces, triples = inventory(snap)
    require(ns in namespaces, "Unknown namespace", "NOT_FOUND")
    ids = sorted(item for slug_, item in triples if slug_ == ns and item > after)
    selected = ids if all_items else ids[:limit]
    rows = [
        row for row, _ in documents(snap, ns, deep=True, selected=[(ns, item) for item in selected])
    ]
    more = len(ids) > len(selected)
    return {
        "snapshot": snap.head,
        "items": rows,
        "next_cursor": f"{target}/{snap.head}/{selected[-1]}" if more else None,
    }


def list_namespaces(registry, remote=None):
    rows, snapshots = [], {}
    for alias in [remote] if remote else registry.aliases():
        snap = registry.remote(alias).fetch()
        namespaces, triples = inventory(snap)
        counts = Counter(ns for ns, _ in triples)
        snapshots[alias] = snap.head
        rows.extend(
            {"address": f"{alias}/{ns}", "item_count": counts[ns], **data}
            for ns, data in sorted(namespaces.items())
        )
    return {"namespaces": rows, "snapshots": snapshots}


def rank(corpus, query_terms):
    if not corpus:
        return []
    n = len(corpus)
    avg = sum(index["document_length"] for _, index in corpus) / n
    df = Counter(t for _, idx in corpus for t in query_terms if t in idx["terms"])
    hits = []
    for row, idx in corpus:
        norm = 1.2 * (0.25 + 0.75 * idx["document_length"] / avg)
        parts = []
        for t in query_terms:
            f = idx["terms"].get(t, 0)
            if f:
                idf = math.log1p((n - df[t] + 0.5) / (df[t] + 0.5))
                parts.append(idf * f * 2.2 / (f + norm))
        if parts:
            hits.append({**row, "score": math.fsum(parts)})
    return sorted(
        hits, key=lambda h: (-h["score"], h["repository_id"], h["address"].split("/", 1)[1])
    )


def search(registry, query, remote=None, namespace=None, tag=None, limit=10, allow_partial=False):
    terms = sorted(set(tokens(string(query, 2048, "query"))))
    require(terms, "Enter a searchable term", "EMPTY_QUERY")
    require(len(terms) <= 128 and 1 <= limit <= 100, "Query or result limit exceeded")
    ns = None
    if namespace:
        alias, ns = address(namespace, 2)
        require(remote is None or remote == alias, "Remote and namespace disagree")
        remote = alias
    aliases = [remote] if remote else registry.aliases()
    snapshots, corpus, errors, identities = {}, [], [], set()
    for alias in aliases:
        client = registry.remote(alias)
        if not client.config["search"]:
            require(remote is None, "Search disabled for selected remote", "READ_DISABLED")
            continue
        try:
            snap = client.fetch()
            key = (snap.id, client.ref)
            require(
                key not in identities,
                "Duplicate repository and branch in scope",
                "DUPLICATE_REMOTE",
            )
            docs = [
                (row, idx) for row, idx in documents(snap, ns) if tag is None or tag in row["tags"]
            ]
            corpus.extend(docs)
            identities.add(key)
            snapshots[alias] = snap
        except Error as exc:
            if not allow_partial:
                raise
            errors.append({"remote": alias, **exc.result()["error"]})
    hits = rank(corpus, terms)[:limit]
    for hit in hits:
        alias, ns, item = address(hit["address"], 3)
        path = base_path(ns, item) + "/memory.md"
        body = read_text(snapshots[alias].blobs([path])[path])
        positions = [body.lower().find(t) for t in terms]
        start = max(0, min((p for p in positions if p >= 0), default=0) - 60)
        hit.update(snippet=body[start : start + 400], snippet_truncated=len(body) > 400)
    return {
        "query": query,
        "snapshots": {k: v.head for k, v in snapshots.items()},
        "fresh": True,
        "complete": not errors,
        "errors": errors,
        "corpus_documents": len(corpus),
        "hits": hits,
    }
