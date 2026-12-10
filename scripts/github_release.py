"""Complete a GitHub draft release with the checked files from the tagged CI run."""

import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path

from release_files import VERSION


def gh(*args):
    return subprocess.check_output(["gh", *args], text=True)


def main():
    tag = os.environ["GITHUB_REF_NAME"]
    if tag != f"v{VERSION}":
        raise ValueError("Release tag differs from the tested package")
    # Listing releases can find an existing draft as well as a published release.
    releases = json.loads(
        gh("api", "--paginate", "--slurp", "repos/{owner}/{repo}/releases?per_page=100")
    )
    found = next((row for page in releases for row in page if row["tag_name"] == tag), None)
    if not found:
        options = ["--prerelease"] if os.environ["PRERELEASE"] == "true" else []
        gh("release", "create", tag, "--verify-tag", "--draft", "--generate-notes", *options)
    info = json.loads(
        gh("release", "view", tag, "--json", "assets,isDraft,isPrerelease,targetCommitish")
    )
    existing = {a["name"]: a for a in info["assets"]}
    for path in sorted(Path("dist").iterdir()):
        if path.name in existing:
            with tempfile.TemporaryDirectory() as tmp:
                gh("release", "download", tag, "--pattern", path.name, "--dir", tmp)
                if (
                    hashlib.sha256((Path(tmp) / path.name).read_bytes()).digest()
                    != hashlib.sha256(path.read_bytes()).digest()
                ):
                    raise ValueError(f"GitHub Release already has different bytes for {path.name}")
        elif info["isDraft"]:
            gh("release", "upload", tag, str(path))
        else:
            raise ValueError(f"Published release is missing {path.name}")
    if info["isDraft"]:
        gh("release", "edit", tag, "--draft=false")


if __name__ == "__main__":
    main()
