"""Check the installed distribution, its public entry points, and test suite."""

import argparse
import importlib.util
import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from importlib.metadata import distribution
from pathlib import Path

from docs_check import ROOT, check


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("core", "mcp"))
    args = parser.parse_args()
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]
    dist = distribution("remote-context")
    if dist.version != project["version"] or dist.metadata["Name"] != "remote-context":
        raise ValueError("Installed project identity differs from the release metadata")
    cli = next(
        entry
        for entry in dist.entry_points
        if entry.group == "console_scripts" and entry.name == "rctx"
    )
    if cli.value != "rctx.cli:main":
        raise ValueError("Incorrect CLI entry point")
    skill = next(
        path for path in dist.files if path.as_posix().endswith("share/rctx/skills/rctx/SKILL.md")
    )
    if skill.locate().read_bytes() != (ROOT / "skills/rctx/SKILL.md").read_bytes():
        raise ValueError("Incorrect installed agent skill")
    mcp_available = importlib.util.find_spec("mcp") is not None
    if mcp_available != (args.mode == "mcp"):
        raise ValueError(f"Expected a clean {args.mode} installation")

    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        subprocess.run([Path(sys.executable).parent / "rctx", "--help"], check=True)
        check(quickstart=True)
        if mcp_available:
            suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
            result = unittest.TextTestRunner(verbosity=2).run(suite)
            if not result.testsRun or result.skipped or not result.wasSuccessful():
                sys.exit("The installed-package tests failed or were skipped")


if __name__ == "__main__":
    main()
