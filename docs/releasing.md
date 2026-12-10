# Releasing remote-context

The distribution name is `remote-context`. Its command and Python package are `rctx`. The version in `pyproject.toml` controls the release. For development, install `.[dev,mcp]` in a virtual environment, then run `make check test dist`. Use an environment with only the built wheel for `make core-smoke`.

## Rehearse on main

Run the Release workflow using **Run workflow** on main. It verifies the package metadata and ancestry, runs CI on the selected commit, and exercises staging, checksums, partial upload recovery and digest mismatch rejection. Dispatching this workflow performs a rehearsal. The Contention and ranking benchmarks workflow also accepts manual runs. Its timing covers in-memory BM25 ranking only.

## Publish

1. Select the version in `pyproject.toml` and merge it after the required RCTX CI check passes. A stable release also needs the acceptance and evaluation evidence in the technical specification.
2. From the tested commit on main, the repository owner creates and pushes a matching tag. For example, version `0.1.0.dev0` takes tag `v0.1.0.dev0`.
3. Release calls CI on the tag and verifies SHA256SUMS. GitHub environment `pypi` and the PyPI Trusted Publisher for `simjay/rctx` and `release.yml` authorize the upload. It checks remote digests before sending missing files.
4. After publication, Release checks both PyPI file hashes and installs the exact public version as CLI-only and with MCP. It then publishes the GitHub Release with the same files, checksums, and generated notes. Development, alpha, beta, and release candidate tags become GitHub prereleases.
5. After the first verified PyPI upload, update the install example in `docs/index.html` and README. For a development release, use `pipx install remote-context==0.1.0.dev0`. Use `pipx install remote-context` for the stable release. GitHub Pages serves `main/docs`.

## Recovery

Use **Re-run failed jobs** on the original run to reuse its retained artifacts (30 days). Re-running the upload verifies each observed filename and hash against that run. A different digest stops the release. Resolve a mismatch before proceeding. Retry a failed verification or GitHub Release job independently after PyPI succeeds. A draft release can resume with matching existing assets. For a defective published version, document the issue, yank it on PyPI when appropriate, and release the fix with a new version.

## Acceptance coverage

The following mapping names methods in `tests/test_repository.py` and `tests/test_interfaces.py`. It describes the local fixtures exercised by CI. The technical specification also calls for real provider authentication, scale measurements, and usability evaluation before a stable release.

| Scenarios | Test methods (omit the `test_` prefix) |
| --- | --- |
| C01, C02 | `independent_add_and_update_races` |
| C03, C11 | `same_item_conflict_approval_and_intervening_write` |
| C04, C19 | `snapshot_and_token_aba_and_tombstone` |
| C05, C10 | `same_id_and_same_namespace_races` uses independent clients in threads. Replay mismatch is covered by `receipt_recovers_before_and_after_uncertain_push`. |
| C06 | `batch_conflict_then_approved_atomic_resolution` |
| C07 | `strict_read_cursor_and_rebuild_from_git`, `snapshot_and_token_aba_and_tombstone` cover pinned pages and historical gets. An in-flight search race is still open. |
| C08, C09 | `receipt_recovers_before_and_after_uncertain_push`, `uncertain_disconnect_and_retry_after_restart` |
| C12 | `repair_race_never_publishes_outdated_terms` |
| C13, C21 | `branch_rewrite_and_server_policy` covers local Git rewrite, deletion and rejected pushes. Hosted authentication is still open. |
| C14 | `corruption_repair_and_source_guard`, `managed_symlink_and_read_only_remote` |
| C15 | `fail_closed_partial_and_duplicate_scope` |
| C16 | `repair_race_never_publishes_outdated_terms`, `snapshot_and_token_aba_and_tombstone` cover changed terms, deletion and historical reads. |
| C17 | `parallel_cli_shared_cache_and_scoped_search` uses two CLI processes. `agent_remember_recall_and_read_only_policy` separately exercises MCP stdio. |
| C18, C20 | `strict_read_cursor_and_rebuild_from_git` |
