"""Validate the published guide and run its quickstart with the installed CLI."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
GUIDE = ROOT / "docs" / "index.html"


class Guide(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.targets = []
        self.quickstart = []
        self.in_example = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if "id" in attrs:
            if attrs["id"] in self.ids:
                raise ValueError(f"Duplicate anchor {attrs['id']}")
            self.ids.add(attrs["id"])
        for key in ("href", "src"):
            if key in attrs:
                self.targets.append(attrs[key])
        if tag == "pre":
            self.in_example = attrs.get("data-example") == "quickstart"

    def handle_endtag(self, tag):
        if tag == "pre":
            self.in_example = False

    def handle_data(self, data):
        if self.in_example:
            self.quickstart.append(data)


def check(quickstart=False):
    guide = Guide()
    guide.feed(GUIDE.read_text())
    guide.close()
    for target in guide.targets:
        url = urlsplit(target)
        if target.startswith("#"):
            if unquote(url.fragment) not in guide.ids:
                raise ValueError(f"Missing anchor {target}")
        elif target.startswith("https://github.com/simjay/rctx/blob/main/"):
            if not (ROOT / unquote(url.path.split("/blob/main/")[1])).is_file():
                raise ValueError(f"Missing repository file {target}")
        elif not url.scheme and not (GUIDE.parent / unquote(url.path)).exists():
            raise ValueError(f"Missing documentation target {target}")
    example = "".join(guide.quickstart)
    if not example:
        raise ValueError("Missing quickstart example")
    if quickstart:
        with tempfile.TemporaryDirectory() as tmp:
            env = {
                **os.environ,
                "TMPDIR": tmp,
                "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}",
            }
            # Request compact output for the final search so its result can be checked.
            result = subprocess.run(
                ["/bin/sh", "-ec", example + '\nrctx --json search "small tools"'],
                check=False,
                env=env,
                cwd=tmp,
                text=True,
                capture_output=True,
                timeout=90,
            )
            if result.returncode:
                raise RuntimeError(result.stderr or result.stdout)
            hit = json.loads(result.stdout.splitlines()[-1])["hits"][0]
            if hit["address"].split("/")[:2] != ["team", "engineering"] or not hit["revision"]:
                raise ValueError("Quickstart did not retrieve the saved memory")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--quickstart", action="store_true")
    check(parser.parse_args().quickstart)
