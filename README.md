# <picture><source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/simjay/rctx/main/docs/brand/imprint-dark.png"><img src="https://raw.githubusercontent.com/simjay/rctx/main/docs/brand/imprint.png" alt="" width="36" height="36" align="absmiddle" hspace="4"></picture>RCTX

RCTX shares versioned Markdown between humans and agents. Each named context has its own history. Use a local directory or a Git repository.

## Try it

Install the prerelease with pipx and Python 3.11 or newer. Git is needed for the Git backend.

```sh
pipx install 'remote-context==0.1.0.dev1'
rctx init personal --backend local
rctx new grocery-shopping
rctx push grocery-shopping 'Buy milk'
rctx push grocery-shopping 'Buy eggs'
rctx search grocerry
rctx pull grocery-shopping
```

The two pushes append lines to the same document. Use `--new-item` to add a separate document. Each pull includes the context snapshot and each item's address and revision. Use the exact item address from the result to edit or delete it.

```sh
rctx push "$address" 'Buy oat milk' --update --if-revision "$revision"
rctx forget "$address" --if-revision "$new_revision" --yes
```

`rctx list` lists live contexts. Search ranks names, titles, descriptions and tags, including partial and misspelled terms. Use `rctx pull "$address" --at "$snapshot"` for the exact version behind a hit. Context pulls page by default and return a snapshot-bound cursor.

## Stores and addresses

The first store becomes the default. Use `init --default` to select another registration. Use `context`, `store/context`, or `store/context/item-uuid`. Use `context/item-uuid` for an item in the default store. If a store alias and context name overlap, `context#item-uuid` selects the item explicitly. Mutations require exact destinations.

```sh
rctx init shared --backend local --location /path/to/shared/directory
rctx init team --backend git --location git@example.com:org/memory.git --allow-write
rctx list --store team
```

Local setup grants write access unless you specify `--read-only`. Git setup requires `--allow-write` for publication. Use `--no-search` to exclude a registration from discovery. Git credentials or operating-system permissions govern access to the entire store and retained history. Configure the Git server to restrict writes to authorized RCTX publishers and reject force pushes and deletions on `refs/heads/rctx/*`.

## Transactions and recovery

Use `--json` for automation. Supply a transaction UUID with `--transaction-id` before a write that may need recovery. Retry using the same request and ID. `rctx transaction status STORE UUID` checks durable history. `rctx transaction retry UUID` resumes the frozen intent on the originating client. Local state under `RCTX_HOME` includes private journals containing proposed content.

`rctx push CONTEXT --file batch.json` commits up to 100 operations together. Every operation targets the named context. A delete requires `--yes`. Optional `strict_snapshot` binds the decision to a reviewed context snapshot.

```json
{"operations":[{"op":"create","title":"Menu","body":"Soup"},{"op":"append","body":"Buy carrots"}]}
```

Conflicting item edits return base, latest and proposed data. Prepare a patch such as `{"op":"update","expected_revision":"<reviewed item revision>","body":"<replacement>"}`. Preview the resulting batch with `rctx resolve UUID --file patch.json`. After human approval, submit the same patch with `--approve DIGEST`. A changed revision requires fresh review.

Use `history ADDRESS`, `export ADDRESS`, `doctor STORE`, and `rename CONTEXT NEW-NAME` for maintenance. Context deletion requires its snapshot revision and confirmation. The history retains deleted content.

## Agent and developer setup

Install the packaged [rctx skill](skills/rctx/SKILL.md) in your agent's skill directory. The wheel includes it under `share/rctx/skills/rctx`. For an MCP client, install `'remote-context[mcp]==0.1.0.dev1'` with pipx and launch `rctx mcp serve` over stdio. Add `--allow-write` to expose mutation tools for writable registrations.

See the [product requirements](docs/RCTX_PRD.md), [storage and transaction specification](docs/RCTX_TECH_SPEC.md), and [release guide](docs/releasing.md). Run `python -m unittest discover -s tests -v` from an installed checkout. Run `python scripts/extended_checks.py` for retrieval and concurrency measurements.
