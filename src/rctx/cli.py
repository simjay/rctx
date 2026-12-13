"""Command-line adapter. All mutations use the transaction engine."""

import argparse
import json
import sys
from pathlib import Path

from . import catalog, service, transactions
from .model import Error, decode, require
from .search import search
from .storage import Registry


class CommandParser(argparse.ArgumentParser):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.add_argument(
            "--json",
            action="store_true",
            default=argparse.SUPPRESS,
            help="emit compact machine-readable output",
        )

    def error(self, message):
        raise Error("INVALID_ARGUMENT", message)


def parser():
    root = CommandParser(
        prog="rctx",
        description="Share versioned Markdown contexts",
        epilog="Setup and recovery: init, rename, transaction, resolve, history, export, doctor, mcp",
    )
    root.set_defaults(json=False)
    commands = root.add_subparsers(
        dest="command", required=True, metavar="{new,list,search,pull,push,forget}"
    )
    init = commands.add_parser("init")
    init.add_argument("store")
    init.add_argument("--backend", choices=["local", "git"], default="local")
    init.add_argument("--location")
    access = init.add_mutually_exclusive_group()
    access.add_argument("--allow-write", action="store_true")
    access.add_argument("--read-only", action="store_true")
    init.add_argument("--no-search", action="store_true")
    init.add_argument("--default", action="store_true")
    new = commands.add_parser("new")
    new.add_argument("target")
    new.add_argument("--description", default="")
    listing = commands.add_parser("list")
    listing.add_argument("--store")
    find = commands.add_parser("search")
    find.add_argument("query")
    find.add_argument("--store")
    find.add_argument("--limit", type=int, default=10)
    pull = commands.add_parser("pull")
    pull.add_argument("target")
    pull.add_argument("--at")
    pull.add_argument("--cursor")
    pull.add_argument("--limit", type=int, default=20)
    push = commands.add_parser("push")
    push.add_argument("target")
    push.add_argument("content", nargs="?")
    modes = push.add_mutually_exclusive_group()
    modes.add_argument("--update", action="store_true")
    modes.add_argument("--new-item", action="store_true")
    modes.add_argument("--file", type=Path, help="atomic JSON batch")
    push.add_argument("--if-revision")
    push.add_argument("--title")
    push.add_argument("--tag", action="append", dest="tags")
    push.add_argument("--yes", action="store_true")
    forget = commands.add_parser("forget")
    forget.add_argument("target")
    forget.add_argument("--if-revision", required=True)
    forget.add_argument("--yes", action="store_true")
    rename = commands.add_parser("rename")
    rename.add_argument("target")
    rename.add_argument("name")
    for cmd in (new, push, forget, rename):
        cmd.add_argument("--transaction-id")
    for command in ("history", "export"):
        commands.add_parser(command).add_argument("target")
    commands.add_parser("doctor").add_argument("store")
    tx = commands.add_parser("transaction").add_subparsers(dest="action", required=True)
    status = tx.add_parser("status")
    status.add_argument("store")
    status.add_argument("id")
    tx.add_parser("retry").add_argument("id")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("id")
    resolve.add_argument("--file", type=Path, required=True)
    resolve.add_argument("--approve")
    serve = (
        commands.add_parser("mcp").add_subparsers(dest="action", required=True).add_parser("serve")
    )
    serve.add_argument("--allow-write", action="store_true")
    return root


def json_file(path):
    with path.open("rb") as f:
        data = f.read(8 * 1024 * 1024 + 1)
    require(len(data) <= 8 * 1024 * 1024, "Request file exceeds 8 MiB", "SIZE_LIMIT")
    return decode(data, "INVALID_ARGUMENT")


def execute(reg, a):
    match a.command:
        case "init":
            from .model import slug

            slug(a.store)
            require(a.backend == "local" or a.location, "Git requires --location")
            location = a.location or reg.home / "local" / a.store
            local = a.backend == "local"
            if local:
                location = Path(location).expanduser().resolve()
            config = reg.register(
                a.store,
                a.backend,
                location,
                write=a.allow_write or (local and not a.read_only),
                search=not a.no_search,
                default=a.default,
            )
            return {"store": config, "default": reg.default()}
        case "new":
            return service.mutate(
                reg, a.target, {"op": "new", "description": a.description}, tx=a.transaction_id
            )
        case "list":
            return catalog.list_contexts(reg, a.store)
        case "search":
            return search(reg, a.query, a.store, limit=a.limit)
        case "pull":
            return catalog.pull(reg, a.target, a.limit, a.cursor, a.at)
        case "push":
            if a.file:
                require(
                    a.content is None
                    and a.if_revision is None
                    and a.title is None
                    and a.tags is None,
                    "Batch content and preconditions belong in the JSON request",
                )
                request = json_file(a.file)
                if a.transaction_id:
                    require(
                        isinstance(request, dict)
                        and request.get("transaction_id", a.transaction_id) == a.transaction_id,
                        "Batch transaction IDs disagree",
                    )
                    request["transaction_id"] = a.transaction_id
                return service.batch(reg, a.target, request, confirm_delete=a.yes)
            require(a.content is not None, "Supply Markdown content")
            require(a.update == bool(a.if_revision), "Updates require --update and --if-revision")
            op = {
                "op": "update" if a.update else "create" if a.new_item else "append",
                "body": a.content,
            }
            for field in ("title", "tags"):
                if getattr(a, field) is not None:
                    op[field] = getattr(a, field)
            if a.update:
                op["expected_revision"] = a.if_revision
            return service.mutate(reg, a.target, op, tx=a.transaction_id)
        case "forget":
            _, _, item = catalog.target(reg, a.target)
            return service.mutate(
                reg,
                a.target,
                {"op": "delete" if item else "forget", "expected_revision": a.if_revision},
                tx=a.transaction_id,
                confirmed=a.yes,
            )
        case "rename":
            return service.mutate(
                reg, a.target, {"op": "rename", "name": a.name}, tx=a.transaction_id
            )
        case "history":
            return service.history(reg, a.target)
        case "export":
            return service.export(reg, a.target)
        case "doctor":
            return service.doctor(reg, a.store)
        case "transaction":
            if a.action == "retry":
                return transactions.retry(reg, a.id)
            return transactions.status(reg, a.store, a.id)
        case "resolve":
            return service.resolve(reg, a.id, json_file(a.file), a.approve)
        case "mcp":
            from .mcp_server import serve

            serve(reg, a.allow_write)
            return None


EXIT = {
    "INVALID_ARGUMENT": 2,
    "AMBIGUOUS_TARGET": 2,
    "EMPTY_QUERY": 2,
    "SIZE_LIMIT": 2,
    "NOT_FOUND": 3,
    "VERSION_CONFLICT": 4,
    "WRITE_DISABLED": 5,
    "READ_DISABLED": 5,
    "PUSH_REJECTED": 5,
    "GIT_ERROR": 6,
    "RETRY_EXHAUSTED": 6,
    "OUTCOME_UNKNOWN": 7,
    "REPOSITORY_INVALID": 8,
    "UNSUPPORTED_FORMAT": 8,
    "UNSUPPORTED_BACKEND": 8,
    "ACCESS_DENIED": 5,
    "TRANSPORT_ERROR": 6,
    "HISTORY_CHANGED": 8,
    "DUPLICATE_REMOTE": 8,
    "IDEMPOTENCY_MISMATCH": 9,
    "APPROVAL_MISMATCH": 9,
}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        args = parser().parse_args(argv)
    except Error as exc:
        if "--json" in argv:
            print(json.dumps(exc.result()))
        else:
            print(f"rctx: {exc}. Run rctx --help for usage.", file=sys.stderr)
        return 2
    try:
        data = execute(Registry(), args)
        if data is None:
            return 0
        result = {"ok": True, **data}
        code = 0 if data.get("complete", True) else 6
    except Error as exc:
        result = exc.result()
        code = EXIT.get(exc.code, 10)
    except OSError:
        result = Error("LOCAL_IO_ERROR", "Could not access local RCTX files").result()
        code = 10
    if args.command == "export" and not args.json and result["ok"]:
        print(result["markdown"])
    else:
        print(
            json.dumps(result, ensure_ascii=True, indent=None if args.json else 2),
            file=sys.stdout if args.json or result["ok"] else sys.stderr,
        )
    return code
