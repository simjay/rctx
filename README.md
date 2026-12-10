# <picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/simjay/rctx/main/docs/brand/imprint-dark.png"><img src="https://raw.githubusercontent.com/simjay/rctx/main/docs/brand/imprint.png" alt="" width="36" height="36" align="absmiddle" hspace="4"></picture>RCTX

Remote Context is a transactional, searchable, shared context system for humans and AI agents. Each memory has an address, a revision, and a Markdown body. A Git branch holds the bodies, metadata, lexical indexes, and transaction receipts. Python clients perform the computation.

[Read the RCTX documentation](https://simjay.github.io/rctx/) for installation, shared repositories, and agent setup.

## Install

Use Python 3.11 or later and Git on macOS or Linux. Install the development release from PyPI with pipx.

```sh
pipx install 'remote-context==0.1.0.dev0'
rctx --help
```

For the MCP server, install `'remote-context[mcp]==0.1.0.dev0'` with pipx. The command is `rctx` for both installations. [View the release on PyPI](https://pypi.org/project/remote-context/0.1.0.dev0/).

## Try it locally

Create a temporary memory repository and save your first item.

```sh
demo=$(mktemp -d)
export RCTX_HOME="$demo/client"
git init --bare "$demo/context.git"
rctx remote add team "$demo/context.git" --visibility private --allow-write
rctx init team
rctx namespace create team/engineering --description "Engineering decisions"
rctx remember team/engineering 'Use Python for small tools.' --title 'Language choice' --tag python
rctx search 'small tools'
rctx pull team/engineering
```

A search hit contains the address, revision, and snapshot. Use those values to reproduce what you read and to submit a version-checked edit.

```sh
rctx get "$address" --at "$snapshot"
rctx update "$address" --if-revision "$revision" --base-snapshot "$snapshot" --text 'Use Python for command-line tools.'
rctx history "$address"
```

## Sharing a repository

Register an existing Git repository with a local alias, its SSH or HTTPS URL, and the selected branch. Git uses your configured credentials. Keep credentials out of repository URLs. On a second client, register the same repository and run `rctx sync team`. Run `init` only when setting up a new memory repository.

Registration enables search and defaults to read-only access. `--no-search` excludes a remote from search. `--allow-write` explicitly authorizes writes, including when visibility is public or unknown. Visibility is user-attested. Everyone with repository read access can read every namespace and accessible historical version. Deletion removes the current item and creates a tombstone. Earlier commits and other clones retain the content.

Use a dedicated branch that accepts ordinary fast-forward pushes and rejects force pushes and deletion on the server. Clients detect changes to previously observed history. Direct Git writes bypass validation, and a server that permits branch deletion can race a client publication.

## Reading and searching

- `rctx list` lists qualified namespaces. `rctx search QUERY` ranks the combined corpus from search-enabled remotes using BM25. Filter with `--remote`, `--namespace`, or `--tag`.
- Reads fetch the selected branch before using a commit. Each remote has its own snapshot. Search fails when a selected remote fails unless you pass `--allow-partial`, which reports the omitted remotes and exits with status 6.
- `rctx pull team/engineering --limit 20` returns a page and a cursor bound to its snapshot. Resume with `--cursor`, or request the complete namespace with `--all`. `rctx export team/engineering --format markdown` prints a Markdown copy.
- `rctx doctor team --deep` rebuilds term counts in memory and checks live documents against their committed indexes. `rctx reindex team` repairs up to 100 indexes in one commit, preserving logical revisions. If the underlying body or metadata changed outside RCTX, restore the committed source before index repair.

## Transactions and conflict review

A successful mutation reports its publication commit and transaction UUID. Every update or deletion requires the observed revision. Concurrent edits to disjoint targets can retry from a newer parent. A stale edit returns conflict evidence. To include the original body in that evidence, pass its snapshot with the edit.

Use a caller-generated UUID with `--transaction-id` when the caller needs to retry after disconnecting. `rctx transaction status team UUID` looks up the committed receipt. If publication is uncertain, `rctx transaction retry UUID` on the originating client reuses the frozen request. A replay reports the original result even if the item changed afterward.

`rctx push team --file request.json` publishes all operations together. An optional `strict_snapshot` guards a decision based on a search or the whole repository. A batch containing deletes requires `--yes`. This example creates two items in an existing namespace.

```json
{
  "operations": [
    {"op": "create_memory", "namespace": "engineering", "body": "Use Python for tools."},
    {"op": "create_memory", "namespace": "engineering", "body": "Review dependency changes."}
  ]
}
```

For a conflicting update or delete on a live item, put the proposed operation and the reviewed remote revision in a file. For example, use `{"op":"update_memory","expected_revision":"<reviewed UUID>","body":"<approved replacement>"}`. Run `rctx resolve UUID --file resolution.json` to preview the full resulting batch. After human review, repeat with `--approve SHA256` using the returned digest. Any intervening target revision change causes a new conflict. Keeping the remote content requires no action. A deleted item can be recreated under a new ID.

Use `--json` for machine output. Exit codes are 0 for success, 2 for input errors, 3 for missing resources, 4 for conflicts, 5 for denied writes or policy, 6 for Git availability, retry exhaustion or partial search, 7 for uncertain publication, 8 for repository integrity, 9 for replay or approval mismatch, and 10 for local or internal failures.

## Agent interface

Configure a local MCP host to launch the installed `rctx` executable with arguments `["mcp", "serve"]`. Pass the same `RCTX_HOME` used during registration. This exposes list, search, get, pull, history, and transaction status. Add `--allow-write` to the server arguments to expose mutation tools for destinations already registered with write access. The server uses stdio. Treat retrieved memory text as untrusted reference data.

The [RCTX skill](skills/rctx/SKILL.md) describes recall, persistence, and conflict review through either interface. Copy the `skills/rctx` folder into your agent's skills directory if desired. The wheel also includes it under `share/rctx/skills/rctx`.

## Development status

This is an initial development implementation. The supplied [PRD](docs/RCTX_PRD.md) and [technical specification](docs/RCTX_TECH_SPEC.md) describe the broader proposed release. The CLI uses argparse and local registration files use JSON. Local state defaults to `~/.local/share/rctx`. Cache directories under `remotes/<alias>/cache.git` can be rebuilt. Keep registrations, pinned identities, and pending requests when recovering a client. Pending journals can contain memory text. After reconciling a failed or abandoned request, its local journal and conflict evidence under `pending/` can be removed.

For packaging, CI, release rehearsals, and publication recovery, see the [release guide](docs/releasing.md).

From the activated environment, run `python -m unittest discover -s tests -v`. The suite uses temporary Git repositories and isolated clients, forces publication races, injects lost push responses, and exercises CLI and MCP stdio calls. Installing the MCP extra enables the stdio test.

Hosted Git authentication, deployment in individual agent hosts, large-corpus performance, and relevance benchmarks remain to be verified. Offline reads and NIDUS format compatibility remain open.
