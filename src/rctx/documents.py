"""markdown/1 stores each logical document as one immutable UTF-8 object."""

from .model import Error, body_text
from .storage import checksum

FORMAT = "markdown/1"


def read_body(store, head, item):
    try:
        return body_text(store.read(head, item["content"]).decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise Error("REPOSITORY_INVALID", "Invalid Markdown encoding") from exc


def prepare_body(text):
    data = body_text(text).encode()
    return checksum(data), data


def append_body(previous, addition):
    separator = "\n" if previous and addition and not previous.endswith(("\r", "\n")) else ""
    return previous + separator + addition
