"""Wire values, canonical bytes, and the unicode-word-v1 forward index."""

import hashlib
import json
import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from uuid import UUID, uuid4


class Error(Exception):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.code = code
        self.details = details

    def result(self):
        return {"ok": False, "error": {"code": self.code, "message": str(self), **self.details}}


def require(condition, message, code="INVALID_ARGUMENT"):
    if not condition:
        raise Error(code, message)


def canonical(value):
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode()
    except (ValueError, UnicodeError, TypeError) as exc:
        raise Error("INVALID_ARGUMENT", "Invalid JSON value") from exc


def stored(value):
    return canonical(value) + b"\n"


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def decode(data, code="REPOSITORY_INVALID"):
    def unique(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), "Duplicate JSON key", code)
        return result

    def invalid(_):
        raise ValueError()

    try:
        return json.loads(data.decode(), object_pairs_hook=unique, parse_constant=invalid)
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise Error(code, "Invalid JSON encoding") from exc


def fields(value, required, optional=()):
    require(
        isinstance(value, dict)
        and set(required) <= value.keys()
        and value.keys() <= set(required) | set(optional),
        "Missing or unknown fields",
    )


def slug(value):
    require(
        isinstance(value, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", value),
        "Invalid namespace or remote name",
    )
    return value


def uid(value):
    try:
        require(str(UUID(value)) == value, "Expected canonical UUID")
    except (TypeError, ValueError, AttributeError) as exc:
        raise Error("INVALID_ARGUMENT", "Expected canonical UUID") from exc
    return value


def oid(value):
    require(
        isinstance(value, str) and re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", value),
        "Expected full Git object ID",
    )
    return value


def new_id():
    return str(uuid4())


def now():
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def string(value, maximum, label):
    require(isinstance(value, str) and "\0" not in value, f"Invalid {label}")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    try:
        value.encode()
    except UnicodeError as exc:
        raise Error("INVALID_ARGUMENT", f"Invalid Unicode in {label}") from exc
    require(len(value) <= maximum, f"{label} exceeds limit", "SIZE_LIMIT")
    return value


def body_text(value):
    value = string(value, 65536, "body")
    require(len(value.encode()) <= 65536, "Body exceeds 64 KiB", "SIZE_LIMIT")
    return value


def tags(value):
    require(isinstance(value, list) and len(value) <= 32, "Expected at most 32 tags")
    return sorted({string(tag, 64, "tag") for tag in value})


def provenance(value):
    require(isinstance(value, list) and len(value) <= 32, "Invalid provenance list")
    result = []
    for entry in value:
        fields(entry, ["kind"], ["reference"])
        result.append({key: string(text, 512, "provenance") for key, text in entry.items()})
    return result


def tokens(value):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())


def forward(meta, body, body_oid, meta_oid):
    terms = Counter(tokens("\n".join([meta["title"], *meta["tags"], body])))
    require(terms, "Memory must contain searchable text")
    payload = {"title": meta["title"], "tags": meta["tags"], "body": body}
    index = {
        "index_format_version": 1,
        "analyzer_id": "unicode-word-v1",
        "item_id": meta["item_id"],
        "revision": meta["revision"],
        "source": {
            "body_blob_oid": body_oid,
            "meta_blob_oid": meta_oid,
            "searchable_sha256": digest(payload),
        },
        "document_length": terms.total(),
        "terms": dict(terms),
    }
    require(len(stored(index)) <= 524288, "Index exceeds 512 KiB", "SIZE_LIMIT")
    return index
