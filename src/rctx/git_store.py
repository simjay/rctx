"""Git transport and per-context fast-forward publication."""

import os
import re
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from .model import Error, require
from .storage import Head, checksum, directory, key_name, object_name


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
        raise Error("TRANSPORT_ERROR", "Git unavailable or operation timed out") from exc
    if check and result.returncode:
        if args[0] in ("fetch", "ls-remote"):
            denied = any(
                msg in result.stderr.lower()
                for msg in (b"authentication failed", b"403", b"permission denied")
            )
            raise Error(
                "ACCESS_DENIED" if denied else "TRANSPORT_ERROR",
                "Could not refresh authoritative Git ref",
            )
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


class GitStore:
    def __init__(self, cache, location, writable):
        self.cache = cache
        self.url = remote_url(location)
        self.writable = writable
        self.prepared_blobs = {}

    def run(self, *args, **kwargs):
        return git(*args, repo=self.cache, **kwargs)

    def setup(self):
        directory(self.cache.parent)
        git("init", "--bare", "--template=", str(self.cache))
        self.run("ls-remote", "--refs", "--", self.url, "refs/heads/rctx/catalog")

    def verify_range(self, commit, seen):
        """Check the Git envelope before remembering a newly observed history."""
        exclude = ["^" + seen] if seen else []
        log = self.run(
            "log",
            "--format=commit %P%x09%s",
            "--name-status",
            "--no-renames",
            "--root",
            commit,
            *exclude,
        ).stdout
        for line in log.splitlines():
            if not line:
                continue
            if line.startswith(b"commit "):
                parents, _, subject = line[7:].partition(b"\t")
                valid = len(parents.split()) <= 1 and re.fullmatch(
                    rb"Publish RCTX snapshot [0-9a-f]{64}", subject
                )
            else:
                valid = line in (b"A\thead", b"M\thead") or re.fullmatch(
                    rb"A\tobjects/[0-9a-f]{64}", line
                )
            require(valid, "Unexpected change to protected Git history", "REPOSITORY_INVALID")

    def head(self, key):
        ref = "refs/heads/rctx/" + key_name(key)
        seen_ref = "refs/rctx/seen/" + key
        for _ in range(16):
            seen = (
                self.run("rev-parse", "--verify", "-q", seen_ref, check=False)
                .stdout.strip()
                .decode()
            )
            listing = self.run("ls-remote", "--refs", "--", self.url, ref).stdout.split()
            if not listing:
                require(not seen, "Previously observed ref disappeared", "HISTORY_CHANGED")
                return None
            commit = listing[0].decode()
            if commit != seen:
                if self.run("cat-file", "-e", commit, check=False).returncode:
                    self.run("fetch", "--no-tags", "--no-write-fetch-head", "--", self.url, commit)
                if seen:
                    require(
                        self.run(
                            "merge-base", "--is-ancestor", seen, commit, check=False
                        ).returncode
                        == 0,
                        "Previously observed history changed",
                        "HISTORY_CHANGED",
                    )
                self.verify_range(commit, seen)
            pointer = object_name(self.run("show", commit + ":head").stdout.decode())
            if commit != seen:
                subject = self.run("log", "-1", "--format=%s", commit).stdout.decode().strip()
                require(
                    subject == "Publish RCTX snapshot " + pointer,
                    "Invalid Git snapshot pointer",
                    "REPOSITORY_INVALID",
                )
                if self.run(
                    "update-ref", seen_ref, commit, seen or "0" * len(commit), check=False
                ).returncode:
                    continue
            return Head(commit, object_name(pointer))

        raise Error("TRANSPORT_ERROR", "Local Git cache ref remained busy")

    def read(self, head, ref):
        data = self.run("show", head.token + ":objects/" + object_name(ref)).stdout
        require(checksum(data) == ref, "Immutable object differs", "REPOSITORY_INVALID")
        return data

    def publish(self, key, base, manifest, objects):
        require(self.writable, "Store is read-only", "WRITE_DISABLED")
        ref = checksum(manifest)
        with tempfile.TemporaryDirectory(dir=self.cache) as tmp:
            env = {"GIT_INDEX_FILE": str(Path(tmp) / "index")}
            self.run("read-tree", base.token if base else "--empty", extra=env)
            entries = []
            for oid, data in {**objects, ref: manifest}.items():
                require(checksum(data) == oid, "Invalid object digest", "REPOSITORY_INVALID")
                entries.append(("objects/" + oid, data))
            entries.append(("head", ref.encode()))
            records = []
            for path, data in entries:
                blob = self.prepared_blobs.get(path) if path != "head" else None
                if blob is None:
                    blob = (
                        self.run("hash-object", "-w", "--stdin", data=data).stdout.decode().strip()
                    )
                    if path != "head":
                        self.prepared_blobs[path] = blob
                records.append(f"100644 {blob}\t{path}\0")
            self.run(
                "update-index", "-z", "--index-info", data="".join(records).encode(), extra=env
            )
            tree = self.run("write-tree", extra=env).stdout.decode().strip()
            parent = ["-p", base.token] if base else []
            commit = (
                self.run("commit-tree", tree, *parent, "-m", "Publish RCTX snapshot " + ref)
                .stdout.decode()
                .strip()
            )
        target = "refs/heads/rctx/" + key_name(key)
        try:
            result = self.run(
                "push", "--porcelain", "--", self.url, commit + ":" + target, check=False
            )
        except Error as exc:
            raise Error("OUTCOME_UNKNOWN", "Git publication needs reconciliation") from exc
        if result.returncode == 0:
            return True
        for line in result.stdout.splitlines():
            if line.startswith(b"!\t"):
                reason = line.split(b"\t")[-1]
                if reason.startswith(b"[rejected]") or reason in {
                    b"[remote rejected] (failed to update ref)",
                    b"[remote rejected] (incorrect old value provided)",
                    b"[remote rejected] (reference already exists)",
                }:
                    return False
                raise Error("PUSH_REJECTED", "Git server denied publication")
        if any(
            msg in result.stderr.lower()
            for msg in (b"authentication failed", b"permission denied", b"403")
        ):
            raise Error("ACCESS_DENIED", "Git credentials do not authorize publication")
        raise Error("OUTCOME_UNKNOWN", "Git publication needs reconciliation")
