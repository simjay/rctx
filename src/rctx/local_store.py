"""Immutable objects and contiguous hard-link publication slots."""

import subprocess
import sys
from functools import lru_cache
from pathlib import Path

from .model import Error, require
from .storage import Head, checksum, directory, key_name, object_name, sync_dir, write_file


@lru_cache(maxsize=64)
def filesystem(path, device):
    if sys.platform == "darwin":
        device = subprocess.check_output(["df", "-P", path], text=True).splitlines()[-1].split()[0]
        mounts = subprocess.check_output(["mount"], text=True).splitlines()
        fs = next(
            (
                line.rsplit(" (", 1)[1].split(",")[0].rstrip(")")
                for line in mounts
                if line.startswith(device + " on ")
            ),
            "unknown",
        )
    else:
        fs = subprocess.check_output(["stat", "-f", "-c", "%T", path], text=True).strip()
    require(
        fs in {"apfs", "ext2/ext3", "ext4", "xfs", "btrfs"},
        f"Unsupported local filesystem {fs}",
        "UNSUPPORTED_BACKEND",
    )


class LocalStore:
    def __init__(self, path, writable):
        self.root = Path(path).expanduser().resolve()
        self.writable = writable
        if self.root.is_dir():
            filesystem(self.root, self.root.stat().st_dev)

    def setup(self):
        if self.writable:
            directory(self.root)
        require(self.root.is_dir(), "Local store directory is missing", "NOT_FOUND")
        filesystem(self.root, self.root.stat().st_dev)
        if self.writable:
            for name in ("objects", "streams"):
                directory(self.root / name)
            sync_dir(self.root)

    def slots(self, key):
        return self.root / "streams" / key_name(key)

    def head(self, key):
        require(self.root.is_dir(), "Local store is unavailable", "TRANSPORT_ERROR")
        slots = self.slots(key)

        def slot(n):
            return slots / f"{n:020d}"

        if not slot(1).exists():
            return None
        low, high = 1, 2
        while slot(high).exists():
            low, high = high, high * 2
        while high - low > 1:
            mid = (low + high) // 2
            if slot(mid).exists():
                low = mid
            else:
                high = mid
        # Also finish durability for a publisher interrupted immediately after link.
        sync_dir(slots)
        return Head(str(low), object_name(slot(low).read_text()))

    def read(self, head, ref):
        path = self.root / "objects" / object_name(ref)
        require(
            path.is_file() and not path.is_symlink(),
            "Missing immutable object",
            "REPOSITORY_INVALID",
        )
        data = path.read_bytes()
        require(checksum(data) == ref, "Object digest mismatch", "REPOSITORY_INVALID")
        return data

    def publish(self, key, base, manifest, objects):
        require(self.writable, "Store is read-only", "WRITE_DISABLED")
        ref = checksum(manifest)
        for oid, data in {**objects, ref: manifest}.items():
            require(checksum(data) == oid, "Object digest mismatch", "REPOSITORY_INVALID")
            path = self.root / "objects" / oid
            if not path.exists() and write_file(path, data, exclusive=True):
                continue
            require(path.read_bytes() == data, "Immutable object differs", "REPOSITORY_INVALID")
            sync_dir(path.parent)
        slots = self.slots(key)
        number = int(base.token) if base else 0
        if base:
            require(
                (slots / f"{number:020d}").read_text() == base.ref,
                "Invalid expected head",
                "REPOSITORY_INVALID",
            )
        if not base:
            directory(slots)
            sync_dir(slots.parent)
        try:
            return write_file(slots / f"{number + 1:020d}", ref.encode(), exclusive=True)
        except OSError as exc:
            raise Error("OUTCOME_UNKNOWN", "Could not confirm durable slot publication") from exc
