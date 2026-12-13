# Releasing remote-context

The distribution name is `remote-context`. Its command and Python package are `rctx`. The version in `pyproject.toml` controls the release. For development, install `.[dev,mcp]` in a virtual environment, then run `make check test dist`. Use an environment with only the built wheel for `make core-smoke`.

## Rehearse on main

Run the Release workflow using **Run workflow** on main. It verifies the package metadata and ancestry, runs CI on the selected commit, and exercises staging, checksums, partial upload recovery and digest mismatch rejection. Dispatching this workflow performs a rehearsal. The Contention and ranking benchmarks workflow also accepts manual runs. It exercises both adapters and reports retrieval and concurrent publication measurements.

## Publish

1. Select the version in `pyproject.toml` and merge it after the required RCTX CI check passes. A stable release also needs the acceptance and evaluation evidence in the technical specification.
2. From the tested commit on main, the repository owner creates and pushes a matching tag. For example, version `0.1.0.dev0` takes tag `v0.1.0.dev0`.
3. Release calls CI on the tag and verifies SHA256SUMS. GitHub environment `pypi` and the PyPI Trusted Publisher for `simjay/rctx` and `release.yml` authorize the upload. It checks remote digests before sending missing files.
4. After publication, Release checks both PyPI file hashes and installs the exact public version as CLI-only and with MCP. It then publishes the GitHub Release with the same files, checksums, and generated notes. Development, alpha, beta, and release candidate tags become GitHub prereleases.
5. After the first verified PyPI upload, update the install example in `docs/index.html` and README. For a development release, use `pipx install remote-context==0.1.0.dev0`. Use `pipx install remote-context` for the stable release. GitHub Pages serves `main/docs`.

## Recovery

Use **Re-run failed jobs** on the original run to reuse its retained artifacts (30 days). Re-running the upload verifies each observed filename and hash against that run. A different digest stops the release. Resolve a mismatch before proceeding. Retry a failed verification or GitHub Release job independently after PyPI succeeds. A draft release can resume with matching existing assets. For a defective published version, document the issue, yank it on PyPI when appropriate, and release the fix with a new version.

## Acceptance coverage

The shared adapter suite in `tests/test_repository.py` exercises conditional publication, concurrent edits, pinned reads, name reuse, conflict review, and recovery across process exits. `tests/test_interfaces.py` exercises the installed CLI and MCP transport. The [technical specification](RCTX_TECH_SPEC.md) records the workloads, measurements, and deployment assumptions.
