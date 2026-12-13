# RCTX storage and transaction specification

## Boundaries

| Boundary | Contract | Initial implementation |
| --- | --- | --- |
| Storage | Read an authoritative head, read immutable bytes at a pin, stage objects and conditionally publish a manifest. | Local hard-link slots and Git fast-forward refs. The adapter owns its token and decides whether publication succeeded, raced or has unknown outcome. |
| Retrieval | Rank public catalog metadata from authorized, independently pinned contexts. | Deterministic lexical matching over normalized Unicode tokens. Exact names score 100, exact tokens 95. Prefix, substring and typo matches follow. Ties sort by address. |
| Memory format | Decode and encode the context's declared format. | `markdown/1` stores UTF-8 verbatim. Unknown format identifiers produce a typed error. |
| Granularity | Reconstruct an item from a versioned manifest at a single committed snapshot. | One immutable body reference per item and one complete schema-1 manifest per context. Later layouts require an explicit schema reader. |

The service owns exact target and approval rules. The transaction engine freezes the requested operations, validates revisions and controls retries. The CLI and MCP call the same operations. The skill supplies intent and conflict review. Search receives metadata through the catalog and has no access to document bodies through that interface.

## Objects, names and publication

The SHA-256 of canonical manifest bytes is an opaque snapshot ID. Each manifest includes its parent reference, context UUID, format, default item UUID, complete item metadata, tombstones and the receipt for this publication. New logical item revisions have their own UUIDs. Identical body bytes share an immutable object. Deleting and recreating content produces a distinct revision. History remains reachable through parents. No reclamation runs in this release.

A separate catalog stream maps names to context UUIDs and retains retired bindings. Creation publishes a transaction-specific genesis before conditionally binding the name. An interrupted or losing creation can leave unreachable data. A retry reuses the same genesis. Rename atomically changes the name mapping while preserving the context UUID. In-flight item writes remain bound to their original UUID. Deletion conditionally tombstones the context itself and removes it from discovery. Reusing a deleted name requires a fresh context UUID. A writer with the old identity encounters the tombstone. Catalog reads filter tombstoned bindings. Ordinary item mutations never publish to the name catalog.

The initial local adapter supports native APFS and selected Linux filesystems with durable directory fsync and atomic same-filesystem hard links. Init checks the filesystem type. A fully staged and flushed object is installed by no-overwrite link. After its directory entry is durable, the writer stages the manifest pointer and links it into the next contiguous slot. The slot link decides the winner. Readers use exponential and binary probing and sync the slot directory before relying on a published slot. Direct manipulation of store files is outside the protocol. Power-loss guarantees depend on the filesystem and storage device honoring flushes.

The Git adapter publishes one single-parent commit per context ref, plus a separate lifecycle ref. It fetches the advertised commit into a persistent local cache when needed. A private temporary index constructs each candidate. A non-force push conditionally advances the ref. A reader checks newly observed history and rejects rewinds, unexpected commit envelopes and changes to existing object paths. The server must prevent ref rewrites, deletion and direct pushes by unauthorized publishers. A trusted publisher with unrestricted repository credentials can bypass protocol controls. Git transport can transfer bodies during refresh even when the query itself reads only metadata.

## Transactions

Each request freezes its context identity, original snapshot, transaction ID and expected revisions in a durable private client journal. Updates and deletes require the observed item revision. Context deletion requires the context snapshot. A batch can additionally require a strict snapshot. Cross-context targets and duplicate targets are invalid.

On a definite race, validate the frozen preconditions against the new manifest. Append-only updates to the same default document serialize by publication order. Inserting a nonempty block after a nonempty unterminated block adds one LF separator. Changing an existing item explicitly advances its edit marker. A prepared append detects a replacement, deletion, or competing change to metadata it requested to write. Exceeding 64 KiB fails the whole transaction.

Prepare body bytes and the complete candidate before publication. Unchanged objects remain reachable. A stale candidate can leave immutable bytes behind. Never remove those bytes as rollback. Use bounded exponential backoff with jitter. `RCTX_RETRY_LIMIT` accepts 1 through 100 attempts and defaults to 8. After an uncertain outcome, refresh and check committed receipt history before retrying the same intent. If reconciliation remains unavailable, return `OUTCOME_UNKNOWN` and retain the journal. Completed intents remain locally available for exact replay. Transaction IDs should be globally unique.

For an item conflict, recover the expected revision's body from committed history. Return the latest body, the proposed operation, and an explicit missing value for an absent version. A review digest binds the full proposed batch, stable context, reviewed snapshot and original transaction. Approval authorizes a new transaction against the reviewed revision. A further change triggers a fresh conflict. The calling host obtains human approval. A digest binds content and does not attest who approved it.

## Verification

Run the shared adapter tests, CLI and MCP tests, and the benchmark runner. Search cases cover exact, normalized, partial, typo, ambiguity, empty result and body-only terms. Concurrency and recovery cases include a single winner, compatible rebase, batch atomicity, snapshot paging, unknown outcomes, tombstones and intervening edits. Deployment-specific authentication, server ref permissions and power-loss behavior require verification on the deployment infrastructure.

The benchmark uses a synthetic catalog at 100, 1,000 and 10,000 items, separately timing fresh-client search, repeated search, catalog refresh, lexical scoring and exact retrieval. It also exercises synchronized writers with independent client state. Use `--workers`, `--sizes` and `--backends` to vary the workload. The counters include explicit retry exhaustion. Capacity depends on the store, device, transport and distribution of writes across contexts.

### Measurements on December 13, 2026

These runs used Python 3.11.14 on macOS 26.3 arm64, native APFS and a local bare Git repository. Search used one context with four categories of titled Markdown items. Cold timings use a fresh client cache. Warm p95 is the slowest of five queries. Host filesystem caches were shared. Times are in milliseconds.

| Store | Items | Cold search | Warm search p50 / p95 | Catalog refresh | Matching | Exact pull | Head lookup | One-item update |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| local | 100 | 2.14 | 1.74 / 1.8 | 0.66 | 0.97 | 0.68 | 0.05 | 3.14 |
| local | 1,000 | 14.37 | 14.32 / 15.38 | 4.19 | 9.94 | 4.1 | 0.11 | 11.91 |
| local | 10,000 | 145.01 | 141.55 / 142.89 | 41.03 | 101.36 | 39.63 | 0.11 | 102.78 |
| git | 100 | 202.47 | 76.8 / 77.67 | 78.06 | 1.02 | 86.31 | 72.84 | 250.41 |
| git | 1,000 | 218.94 | 91.05 / 91.21 | 80.06 | 10.11 | 88.28 | 72.61 | 267.3 |
| git | 10,000 | 359.07 | 224.2 / 226.11 | 120.05 | 101.6 | 129.27 | 72.26 | 435.32 |

The 10,000-item manifest occupied 2,206,706 bytes. The cold Git query grew the client cache by 725,545 bytes. The five warm queries added 0 bytes. Cache growth measures disk usage. WAN latency and wire traffic remain unmeasured.

Each client submitted one independent item creation. The runner checked final item counts against acknowledged publications. Latency includes failed attempts. Throughput counts committed writes. CPU seconds include Git child processes. The 1,000-client local run queued requests with a maximum of 20 active at once.

| Store | Clients / active | Contexts | Committed | Retried | Exhausted | Commits/s | p50 / p95 / p99 ms | CPU s |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| local | 5 / 5 | hot | 5 | 4 | 0 | 227.5 | 12.65 / 21.63 / 21.63 | 0.03 |
| local | 5 / 5 | distributed | 5 | 0 | 0 | 763.79 | 6.09 / 6.21 / 6.21 | 0.02 |
| local | 20 / 20 | hot | 20 | 19 | 0 | 121.26 | 57.82 / 124.2 / 163.57 | 0.21 |
| local | 20 / 20 | distributed | 20 | 0 | 0 | 660.38 | 28.15 / 29.11 / 29.41 | 0.14 |
| local | 100 / 100 | hot | 49 | 99 | 51 | 27.46 | 1075.59 / 1648.66 / 1764.12 | 3.38 |
| local | 100 / 100 | distributed | 100 | 0 | 0 | 610.92 | 151.54 / 158.91 / 159.42 | 0.66 |
| local | 1000 / 20 | hot | 608 | 602 | 392 | 9.51 | 512.0 / 3561.32 / 3858.94 | 78.59 |
| local | 1000 / 20 | distributed | 1000 | 0 | 0 | 396.66 | 48.83 / 68.8 / 81.32 | 5.78 |
| git | 5 / 5 | hot | 5 | 4 | 0 | 3.1 | 997.36 / 1612.23 / 1612.23 | 4.35 |
| git | 5 / 5 | distributed | 5 | 0 | 0 | 9.36 | 529.53 / 533.81 / 533.81 | 2.28 |
| git | 20 / 20 | hot | 8 | 18 | 12 | 0.96 | 7895.18 / 8253.59 / 8353.81 | 58.84 |
| git | 20 / 20 | distributed | 20 | 0 | 0 | 11.55 | 1656.6 / 1729.56 / 1731.08 | 13.6 |

Independent contexts incurred zero publication retries in these runs. Under concentrated writes, some clients exhausted eight attempts and retained their intents for recovery.
