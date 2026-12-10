"""Command-line adapter. All mutations use the transaction engine."""

import argparse
import json
import sys
from pathlib import Path

from . import catalog, service, transactions
from .model import Error, decode, require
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
    root = CommandParser(prog="rctx", description="Transactional shared context in Git")
    root.set_defaults(json=False)
    commands = root.add_subparsers(dest="command", required=True)

    def group(name):
        return commands.add_parser(name).add_subparsers(dest="action", required=True)

    remote = group("remote")
    add = remote.add_parser("add")
    add.add_argument("alias")
    add.add_argument("url")
    add.add_argument("--branch", default="main")
    add.add_argument("--visibility", choices=("private", "public", "unknown"), default="unknown")
    add.add_argument(
        "--allow-write",
        action="store_true",
        help="authorize this repository as a write destination",
    )
    add.add_argument("--no-search", action="store_true")
    remote.add_parser("list")
    for name in ("init", "sync", "doctor", "reindex"):
        command = commands.add_parser(name)
        command.add_argument("remote")
        if name == "doctor":
            command.add_argument("--deep", action="store_true")
    create = group("namespace").add_parser("create")
    create.add_argument("target")
    create.add_argument("--description", default="")
    create.add_argument("--transaction-id")
    ls = commands.add_parser("list")
    ls.add_argument("--remote")
    get = commands.add_parser("get")
    get.add_argument("target")
    get.add_argument("--at")
    pull = commands.add_parser("pull")
    pull.add_argument("target")
    pull.add_argument("--limit", type=int, default=20)
    pull.add_argument("--cursor")
    pull.add_argument("--all", action="store_true")
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument("--remote")
    search.add_argument("--namespace")
    search.add_argument("--tag")
    search.add_argument("--limit", type=int, default=10)
    search.add_argument("--allow-partial", action="store_true")
    for name in ("remember", "update", "forget"):
        command = commands.add_parser(name)
        command.add_argument("target")
        command.add_argument("--transaction-id")
        if name != "forget":
            command.add_argument("--title")
            command.add_argument("--tag", dest="tags", action="append")
        if name == "remember":
            command.add_argument("text")
        else:
            command.add_argument("--if-revision", required=True)
            command.add_argument("--base-snapshot")
        if name == "update":
            command.add_argument("--text")
        if name == "forget":
            command.add_argument(
                "--yes",
                action="store_true",
                help="delete from current view; history retains content",
            )
    push = commands.add_parser("push")
    push.add_argument("remote")
    push.add_argument("--file", required=True, type=Path)
    push.add_argument("--yes", action="store_true", help="confirm deletions in the batch")
    tx = group("transaction")
    status = tx.add_parser("status")
    status.add_argument("remote")
    status.add_argument("id")
    tx.add_parser("retry").add_argument("id")
    resolve = commands.add_parser("resolve")
    resolve.add_argument("id")
    resolve.add_argument("--file", required=True, type=Path)
    resolve.add_argument("--approve", metavar="SHA256")
    commands.add_parser("history").add_argument("target")
    export = commands.add_parser("export")
    export.add_argument("target")
    export.add_argument("--format", choices=["markdown"], default="markdown")
    serve = group("mcp").add_parser("serve")
    serve.add_argument("--allow-write", action="store_true")
    return root


def json_file(path):
    with path.open("rb") as f:
        data = f.read(8 * 1024 * 1024 + 1)
    require(len(data) <= 8 * 1024 * 1024, "Request file exceeds 8 MiB", "SIZE_LIMIT")
    return decode(data, "INVALID_ARGUMENT")


def execute(reg, a):
    match a.command:
        case "remote":
            if a.action == "list":
                return {"remotes": [reg.remote(alias).config for alias in reg.aliases()]}
            config = reg.register(
                a.alias, a.url, a.branch, a.visibility, a.allow_write, not a.no_search
            )
            return {
                "remote": config,
                "notice": "Repository readers can access every namespace and history. "
                "Visibility is user-attested. Public or unknown destinations may expose all writes.",
            }
        case "init":
            return transactions.initialize(reg.remote(a.remote))
        case "sync":
            snap = reg.remote(a.remote).fetch()
            return {"snapshot": snap.head, "repository_id": snap.id}
        case "namespace":
            return service.write(
                reg, "create_namespace", a.target, description=a.description, tx=a.transaction_id
            )
        case "list":
            return catalog.list_namespaces(reg, a.remote)
        case "remember":
            return service.write(
                reg,
                "create_memory",
                a.target,
                tx=a.transaction_id,
                body=a.text,
                title=a.title,
                tags=a.tags,
            )
        case "update":
            return service.write(
                reg,
                "update_memory",
                a.target,
                tx=a.transaction_id,
                base=a.base_snapshot,
                expected_revision=a.if_revision,
                body=a.text,
                title=a.title,
                tags=a.tags,
            )
        case "forget":
            require(a.yes, "Pass --yes to delete. Git history retains earlier content.")
            return service.write(
                reg,
                "delete_memory",
                a.target,
                tx=a.transaction_id,
                base=a.base_snapshot,
                expected_revision=a.if_revision,
            )
        case "get":
            return catalog.get(reg, a.target, a.at)
        case "search":
            return catalog.search(
                reg, a.query, a.remote, a.namespace, a.tag, a.limit, a.allow_partial
            )
        case "pull":
            return catalog.pull(reg, a.target, a.limit, a.cursor, a.all)
        case "export":
            page = catalog.pull(reg, a.target, all_items=True)
            return {
                "snapshot": page["snapshot"],
                "markdown": "\n\n".join(
                    f"# {row['title']}\n\n{row['body']}" for row in page["items"]
                ),
            }
        case "doctor":
            return service.doctor(reg, a.remote, a.deep)
        case "reindex":
            return transactions.reindex(reg, a.remote)
        case "push":
            return service.batch(reg, a.remote, json_file(a.file), confirm_delete=a.yes)
        case "transaction":
            if a.action == "status":
                return transactions.status(reg.remote(a.remote), a.id)
            return transactions.retry(reg, a.id)
        case "resolve":
            return service.resolve(reg, a.id, json_file(a.file), a.approve)
        case "history":
            return transactions.history(reg, a.target)
        case "mcp":
            from .mcp_server import serve

            serve(reg, a.allow_write)
            return None


EXIT = {
    "INVALID_ARGUMENT": 2,
    "EMPTY_QUERY": 2,
    "SIZE_LIMIT": 2,
    "NOT_FOUND": 3,
    "VERSION_CONFLICT": 4,
    "WRITE_DISABLED": 5,
    "READ_DISABLED": 5,
    "PUSH_REJECTED": 5,
    "GIT_ERROR": 6,
    "GIT_UNAVAILABLE": 6,
    "RETRY_EXHAUSTED": 6,
    "OUTCOME_UNKNOWN": 7,
    "REPOSITORY_INVALID": 8,
    "INDEX_INVALID": 8,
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
