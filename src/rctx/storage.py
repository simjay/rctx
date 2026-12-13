"""Publication contract and local client configuration."""

import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .model import Error, decode, require, slug, stored, uid


@dataclass(frozen=True)
class Head:
    token: str
    ref: str


def checksum(data):
    return hashlib.sha256(data).hexdigest()


def key_name(key):
    return key if key == "catalog" else uid(key)


def object_name(ref):
    require(
        isinstance(ref, str) and len(ref) == 64 and all(c in "0123456789abcdef" for c in ref),
        "Invalid immutable reference",
        "REPOSITORY_INVALID",
    )
    return ref


class Backend(Protocol):
    def setup(self) -> None: ...
    def head(self, key: str) -> Head | None: ...
    def read(self, head: Head, ref: str) -> bytes: ...
    def publish(
        self, key: str, base: Head | None, manifest: bytes, objects: dict[str, bytes]
    ) -> bool:
        """Stage verified immutable bytes, then CAS. False means definite race.
        Raise OUTCOME_UNKNOWN if publication may have happened.
        """
        ...


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def directory(path):
    if not path.is_dir():
        directory(path.parent)
        path.mkdir(mode=0o700, exist_ok=True)
        sync_dir(path.parent)


def write_file(path, data, *, exclusive=False):
    """Durable replace or create-if-absent. Stage on the destination filesystem."""
    directory(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        try:
            tmp.write(data)
            tmp.flush()
            os.fsync(tmp.fileno())
            if exclusive:
                try:
                    os.link(tmp.name, path)
                except FileExistsError:
                    sync_dir(path.parent)
                    return False
            else:
                os.replace(tmp.name, path)
            sync_dir(path.parent)
            return True
        finally:
            Path(tmp.name).unlink(missing_ok=True)


class Registry:
    def __init__(self, home=None):
        self.home = Path(home or os.getenv("RCTX_HOME") or Path.home() / ".local/share/rctx")
        self.stores = self.home / "stores"

    def aliases(self):
        return sorted(p.parent.name for p in self.stores.glob("*/config.json"))

    def default(self):
        path = self.home / "default"
        require(path.is_file(), "Configure a store with rctx init", "NOT_FOUND")
        return slug(path.read_text())

    def register(self, alias, backend, location, *, write, search=True, default=False):
        alias = slug(alias)
        config = {
            "alias": alias,
            "backend": backend,
            "location": str(location),
            "write": write,
            "search": search,
        }
        adapter = self.adapter(config)
        adapter.setup()
        path = self.stores / alias / "config.json"
        if not write_file(path, stored(config), exclusive=True):
            require(
                decode(path.read_bytes()) == config, "Store alias already configured differently"
            )
        write_file(self.home / "default", alias.encode(), exclusive=not default)
        return config

    def adapter(self, config) -> Backend:
        if config["backend"] == "local":
            from .local_store import LocalStore

            return LocalStore(config["location"], config["write"])
        if config["backend"] == "git":
            from .git_store import GitStore

            return GitStore(
                self.stores / slug(config["alias"]) / "cache.git",
                config["location"],
                config["write"],
            )
        raise Error("INVALID_ARGUMENT", "Unknown storage backend")

    def config(self, alias):
        path = self.stores / slug(alias) / "config.json"
        require(path.exists(), "Unknown store", "NOT_FOUND")
        return decode(path.read_bytes())

    def store(self, alias):
        return self.adapter(self.config(alias))
