# RCTX product requirements

RCTX gives humans and agents a shared, exact address for versioned Markdown. A context starts empty and gains a default document on first append. A context can hold additional independently editable items. Each document is limited to 64 KiB of UTF-8. Preserve the submitted text, including line endings.

## Everyday workflow

| Command | User outcome |
| --- | --- |
| new | Create a uniquely named context explicitly. |
| list | See accessible contexts and their current snapshots. |
| search | Discover contexts and items by name, title, tags and description. |
| pull | Read a specific context or item at a committed snapshot. |
| push | Append to a context, add an item, or replace a reviewed item revision. |
| forget | Remove an exact item or context after review and confirmation. |

The default is lexical, index-free discovery. Match exact normalized names first, support partial terms and typos, and return bounded metadata hits with scores. Exact addresses and revisions identify write targets. Show ambiguous choices to the caller. A hit includes the snapshot needed to reproduce its contents.

## Correctness and scope

- Local and Git stores share the same behavior. Configure write and search permissions per store. All readers of a store can access its retained history.
- Publish an entire transaction in one context. Reject requests that span contexts. Concurrent compatible changes survive retries. Concurrent edits to the same reviewed revision return a structured conflict.
- An append adds one submitted block to the default document. Compatible appends follow publication order. Replacing or deleting that document fences a previously prepared append.
- Make an unknown publication outcome recoverable by transaction ID. Show success only for confirmed publication. Preserve intent and three-way evidence during conflict review. Require human approval of the exact resolution.
- Keep one vendor-independent CLI skill. MCP remains an optional transport. Storage, ranking, Markdown interpretation and physical document granularity have distinct internal responsibilities.

## Release scope

This prerelease uses a clean format. Previous repository layouts and scripts have no migration requirement. The release uses complete context manifests, whole-document revisions and two storage adapters. Future format profiles, section-level edits, sharded manifests, hosted storage and persistent search indexes require separate decisions. Measure real search and contention before expanding scope.
