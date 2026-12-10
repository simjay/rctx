"""Verify a release manifest and reconcile its files with the PyPI version API."""

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
VERSION = PROJECT["version"]


def inventory(directory):
    stem = f"remote_context-{VERSION}"
    names = [stem + "-py3-none-any.whl", stem + ".tar.gz"]
    if PROJECT["name"] != "remote-context" or {p.name for p in directory.iterdir()} - {
        "SHA256SUMS"
    } != set(names):
        raise ValueError("Expected the remote-context wheel and source distribution for " + VERSION)
    return {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in names}


def remote_hashes():
    url = f"https://pypi.org/pypi/remote-context/{VERSION}/json"
    try:
        with urllib.request.urlopen(url, timeout=15) as response:
            data = json.load(response)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return {}
        raise
    return {item["filename"]: item["digests"]["sha256"] for item in data["urls"]}


def missing_files(expected, published):
    for name, digest in published.items():
        if expected.get(name) != digest:
            raise ValueError(f"Unexpected published file or digest for {name}")
    return sorted(expected.keys() - published.keys())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("manifest", "verify", "stage", "published", "rehearse"))
    parser.add_argument("--directory", type=Path, default=Path("dist"))
    parser.add_argument("--pending", type=Path, default=Path("pending"))
    args = parser.parse_args()
    expected = inventory(args.directory)
    manifest = "".join(f"{digest}  {name}\n" for name, digest in sorted(expected.items()))
    sums = args.directory / "SHA256SUMS"
    if args.mode == "manifest":
        sums.write_text(manifest)
        return
    if sums.read_text() != manifest:
        sys.exit("Release checksum verification failed")
    if args.mode == "verify":
        return
    if args.mode == "published":
        for attempt in range(12):
            if not missing_files(expected, remote_hashes()):
                return
            if attempt < 11:
                time.sleep(10)
        sys.exit("PyPI has not exposed both verified release files")
    existing = {} if args.mode == "rehearse" else remote_hashes()
    missing = missing_files(expected, existing)
    args.pending.mkdir(exist_ok=False)
    for name in missing:
        shutil.copyfile(args.directory / name, args.pending / name)
    if args.mode == "rehearse":
        if inventory(args.pending) != expected or missing_files(expected, expected):
            sys.exit("Release staging rehearsal failed")
        one = next(iter(expected))
        if missing_files(expected, {one: expected[one]}) != sorted(expected.keys() - {one}):
            sys.exit("Partial upload recovery rehearsal failed")
        try:
            missing_files(expected, {one: "different"})
        except ValueError:
            pass
        else:
            sys.exit("Digest mismatch was accepted")
    if "GITHUB_OUTPUT" in os.environ:
        with open(os.environ["GITHUB_OUTPUT"], "a") as output:
            print(f"upload={'true' if missing else 'false'}", file=output)


if __name__ == "__main__":
    main()
