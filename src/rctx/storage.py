"""Local registrations, immutable Git objects, and fast-forward publication."""

import contextlib
import fcntl
import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .model import Error, decode, oid, require, slug, stored, uid


@contextlib.contextmanager
def locked(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("a+b") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def save(path, value):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as output:
        output.write(stored(value))
        output.flush()
        os.fsync(output.fileno())
    os.replace(output.name, path)


def git(*args, repo=None, data=b"", extra=None, check=True):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_TERMINAL_PROMPT="0",
        GIT_ALLOW_PROTOCOL="file:https:ssh",
        GIT_NO_REPLACE_OBJECTS="1",
        LC_ALL="C",
        GIT_SSH_COMMAND="ssh -o BatchMode=yes",
        GIT_AUTHOR_NAME="RCTX",
        GIT_AUTHOR_EMAIL="rctx@localhost",
        GIT_COMMITTER_NAME="RCTX",
        GIT_COMMITTER_EMAIL="rctx@localhost",
    )
    env.update(extra or {})
    cmd = [
        "git",
        "-c",
        "core.hooksPath=/dev/null",
        "-c",
        "gc.auto=0",
        "-c",
        "push.followTags=false",
        "-c",
        "push.recurseSubmodules=no",
    ]
    if repo:
        cmd += ["--git-dir", str(repo)]
    try:
        result = subprocess.run(
            [*cmd, *args],
            input=data,
            capture_output=True,
            check=False,
            timeout=45,
            env=env,
            cwd="/",
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Error("GIT_UNAVAILABLE", "Git unavailable or operation timed out") from exc
    if check and result.returncode:
        raise Error(
            "GIT_ERROR", f"Git {args[0]} failed. Check repository access and branch policy."
        )
    return result


def remote_url(value):
    require(
        isinstance(value, str) and value and not any(ord(c) < 32 for c in value), "Invalid Git URL"
    )
    if value.startswith(("/", "./", "../", "~/")):
        path = Path(value).expanduser().resolve()
        require(path.is_dir(), "Local Git repository must exist")
        return str(path)
    if re.fullmatch(r"[A-Za-z0-9_.]+@[A-Za-z0-9.-]+:[A-Za-z0-9._/-]+", value):
        return value
    try:
        url = urlsplit(value)
        require(
            url.scheme in ("ssh", "https")
            and url.hostname
            and not url.hostname.startswith("-")
            and url.path.startswith("/")
            and not url.password
            and not url.query
            and not url.fragment
            and (url.scheme == "ssh" or url.username is None)
            and (url.username is None or re.fullmatch(r"[A-Za-z0-9_.]+", url.username))
            and "@" not in url.path
            and "%" not in url.netloc,
            "Use a credential-free Git URL",
        )
        _ = url.port
    except ValueError as exc:
        raise Error("INVALID_ARGUMENT", "Invalid Git URL") from exc
    return value


class Registry:
    def __init__(self, home=None):
        self.home = Path(home or os.getenv("RCTX_HOME") or Path.home() / ".local/share/rctx")
        self.remotes = self.home / "remotes"

    def register(self, alias, url, branch="main", visibility="unknown", write=False, search=True):
        alias, url = slug(alias), remote_url(url)
        require(visibility in {"private", "public", "unknown"}, "Invalid visibility")
        require(
            not branch.startswith("-")
            and git("check-ref-format", "refs/heads/" + branch, check=False).returncode == 0,
            "Invalid branch",
        )
        directory = self.remotes / alias
        config = {
            "alias": alias,
            "url": url,
            "branch": branch,
            "visibility": visibility,
            "write": write,
            "search": search,
        }
        with locked(directory / "lock"):
            require(not (directory / "config.json").exists(), "Remote alias already registered")
            save(directory / "config.json", config)
        return config

    def aliases(self):
        return sorted(path.parent.name for path in self.remotes.glob("*/config.json"))

    def remote(self, alias):
        directory = self.remotes / slug(alias)
        require((directory / "config.json").is_file(), "Unknown remote", "NOT_FOUND")
        return Remote(directory, decode((directory / "config.json").read_bytes()))


class Remote:
    def __init__(self, directory, config):
        self.dir = directory
        self.config = config
        self.alias = config["alias"]
        self.url = config["url"]
        self.ref = "refs/heads/" + config["branch"]
        self.cache = directory / "cache.git"

    def run(self, *args, **kwargs):
        return git(*args, repo=self.cache, **kwargs)

    def writable(self):
        require(self.config["write"], "Writes disabled for this remote", "WRITE_DISABLED")

    def fetch(self, *, empty_ok=False, at=None):
        with locked(self.dir / "lock"):
            state_path = self.dir / "identity.json"
            previous = decode(state_path.read_bytes()) if state_path.exists() else {}
            if not self.cache.exists():
                git("init", "--bare", "--template=", str(self.cache))
            if empty_ok and not previous:
                refs = self.run("ls-remote", "--refs", "--", self.url).stdout.splitlines()
                if not refs:
                    return None
            self.run("fetch", "--no-tags", "--no-recurse-submodules", "--", self.url, self.ref)
            head = self.run("rev-parse", "--verify", "FETCH_HEAD^{commit}").stdout.decode().strip()
            if previous:
                self.ancestor(previous["head"], head, "Known branch history changed")
            snapshot = Snapshot(self, head)
            if previous:
                require(
                    previous["descriptor"] == snapshot.descriptor,
                    "Repository identity changed",
                    "REPOSITORY_INVALID",
                )
            self.run("update-ref", "refs/rctx/last-fetch", head)
            save(state_path, {"head": head, "descriptor": snapshot.descriptor})
        if at is None or at == head:
            return snapshot
        require(
            self.run("cat-file", "-t", oid(at), check=False).stdout == b"commit\n",
            "Expected an accessible commit",
            "NOT_FOUND",
        )
        self.ancestor(at, head, "Snapshot outside selected history")
        historical = Snapshot(self, at)
        require(
            historical.descriptor == snapshot.descriptor,
            "Snapshot repository identity changed",
            "REPOSITORY_INVALID",
        )
        return historical

    def record_publication(self, commit, descriptor):
        # Another local fetch can observe a descendant before this push returns.
        with locked(self.dir / "lock"):
            path = self.dir / "identity.json"
            state = decode(path.read_bytes()) if path.exists() else {}
            if (
                state
                and self.run(
                    "merge-base", "--is-ancestor", commit, state["head"], check=False
                ).returncode
                == 0
            ):
                return
            if state:
                self.ancestor(state["head"], commit, "Known branch history changed")
            self.run("update-ref", "refs/rctx/last-fetch", commit)
            save(path, {"head": commit, "descriptor": descriptor})

    def ancestor(self, earlier, later, message):
        require(
            self.run("merge-base", "--is-ancestor", earlier, later, check=False).returncode == 0,
            message,
            "HISTORY_CHANGED",
        )

    def blob(self, data):
        return self.run("hash-object", "-w", "--stdin", data=data).stdout.decode().strip()

    def candidate(self, parent, changes, message):
        with tempfile.TemporaryDirectory(dir=self.dir) as temporary:
            env = {"GIT_INDEX_FILE": str(Path(temporary) / "index")}
            self.run("read-tree", parent or "--empty", extra=env)
            records = []
            for path, blob in changes.items():
                entry = "100644 " + blob if blob else "0 " + "0" * len(parent)
                records.append(f"{entry}\t{path}\0")
            self.run(
                "update-index", "-z", "--index-info", data="".join(records).encode(), extra=env
            )
            tree = self.run("write-tree", extra=env).stdout.decode().strip()
            parents = ["-p", parent] if parent else []
            return self.run("commit-tree", tree, *parents, "-m", message).stdout.decode().strip()

    def publish(self, commit):
        result = self.run(
            "push", "--porcelain", "--", self.url, commit + ":" + self.ref, check=False
        )
        if result.returncode == 0:
            return "accepted"
        for line in result.stdout.splitlines():
            if not line.startswith(b"!\t"):
                continue
            summary = line.rsplit(b"\t", 1)[-1]
            if summary.startswith(b"[rejected]"):
                return "raced"
            if summary.startswith(b"[remote rejected]"):
                if summary in (
                    b"[remote rejected] (failed to update ref)",
                    b"[remote rejected] (incorrect old value provided)",
                    b"[remote rejected] (reference already exists)",
                ):
                    return "raced"
                raise Error("PUSH_REJECTED", "Server rejected publication. Check branch policy.")
        return "unknown"


class Snapshot:
    def __init__(self, remote, head):
        self.remote, self.head = remote, head
        self.tree = {}
        self.inventory = None
        listing = remote.run(
            "ls-tree", "-rlz", head, "--", "rctx.json", "namespaces", "transactions"
        ).stdout
        for line in listing.split(b"\0"):
            if not line:
                continue
            entry, raw_path = line.split(b"\t", 1)
            mode, kind, blob, size = entry.split()
            require(
                mode == b"100644" and kind == b"blob" and raw_path.isascii(),
                "Invalid managed tree entry",
                "REPOSITORY_INVALID",
            )
            path = raw_path.decode()
            self.tree[path] = (blob.decode(), int(size))
        self.descriptor = self.json("rctx.json")
        require(
            isinstance(self.descriptor, dict)
            and set(self.descriptor)
            == {"format_version", "repository_id", "index_format_version", "analyzer_id"}
            and type(self.descriptor["format_version"]) is int
            and self.descriptor["format_version"] == 1
            and type(self.descriptor["index_format_version"]) is int
            and self.descriptor["index_format_version"] == 1
            and self.descriptor["analyzer_id"] == "unicode-word-v1",
            "Unsupported repository descriptor",
            "REPOSITORY_INVALID",
        )
        self.id = uid(self.descriptor["repository_id"])

    def blobs(self, paths):
        requests = []
        for path in paths:
            require(path in self.tree, "Missing managed file", "REPOSITORY_INVALID")
            blob, size = self.tree[path]
            limit = 524288 if path.endswith("/index.json") else 65536
            require(size <= limit, "Managed blob exceeds limit", "REPOSITORY_INVALID")
            requests.append((path, blob, size))
        if not requests:
            return {}
        data = self.remote.run(
            "cat-file", "--batch", data="".join(blob + "\n" for _, blob, _ in requests).encode()
        ).stdout
        pos, result = 0, {}
        for path, blob, size in requests:
            header = f"{blob} blob {size}\n".encode()
            require(data.startswith(header, pos), "Invalid Git object", "REPOSITORY_INVALID")
            pos += len(header)
            result[path] = data[pos : pos + size]
            pos += size + 1
        return result

    def json(self, path):
        return decode(self.blobs([path])[path])
