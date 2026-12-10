# RCTX — Product Requirements Document

**Remote Context · v0.1 · 2026-12-10 · Draft for implementation**

Companion: [RCTX Technical Specification](RCTX_TECH_SPEC.md)

## 1. Executive summary

**RCTX is a transactional, searchable, shared context system for humans and AI agents.**

AI agents can learn useful things during a session, but those things are often tied to a particular conversation, vendor, workspace, or loosely organized memory repository. RCTX makes those memories independent, named, reusable resources. A person or agent can discover, retrieve, create, update, and share them using the same deterministic operations.

The first release is a local Python tool with a Git-backed remote repository. The tool can be used as a CLI, an MCP server, or an agent skill. It stores portable Markdown memories and small, machine-readable metadata and search indexes in Git. Multiple independent agents can contribute concurrently without silently losing each other's changes. A conflict on the same memory can be surfaced to an agent for a proposed resolution and to a human for approval.

**Product promise: Remember anywhere. Retrieve anywhere. Collaborate safely.**

The central distinction is not whether an agent or a person controls memory, nor merely whether agents share a Git repository. RCTX gives shared context a defined operational contract: addressable items, searchable namespaces, version-aware retrieval, atomic updates, safe concurrent commits, and explicit conflict resolution. The calling agent supplies semantic judgment; RCTX supplies reliable mechanics.

## 2. Decision status

This document distinguishes the direction agreed in the discussion from implementation proposals. A proposal is a practical default for the first implementation, not an assertion that the founder has already approved it.

| Status | Decision |
|---|---|
| Agreed | RCTX means Remote Context; build a vendor-independent tool for remote context and memory. |
| Agreed | Support humans and agents through CLI, MCP, and skills; use deterministic tool operations. |
| Agreed | Named contexts contain independently manageable memory items. |
| Agreed | Search across accessible contexts by default without requiring a namespace; support precise namespace-scoped and item-level retrieval. |
| Agreed | Git-only backend for the MVP, including private/public GitHub and compatible Git servers; compute on the client. |
| Agreed | Prefer Python; no mandatory LLM/embedding calls, separate database, or persistent local-only search index. |
| Agreed direction | Git-tracked document-level forward indexes, lexical relevance ranking (BM25), Iceberg-inspired optimistic concurrency, and agent-assisted/user-approved conflict resolution. |
| Proposed | Markdown per memory plus JSON metadata and forward index; one shared branch per repository; direct fast-forward commits, per-transaction receipts, explicit conflict approval. |
| Proposed | Flat namespaces, named remote aliases, online-first reads/writes, bounded result output, no offline writes or automatic background services in v0.1. |
| Deferred | Hosted/authenticated service beyond Git credentials, semantic/hybrid retrieval, context composition profiles, fine-grained permissions, automated memory consolidation. |

The NIDUS project and its vendor-independent “egg” representation inspire the format philosophy. RCTX does not depend on NIDUS's exact schema. A compatibility adapter may be added when that format is reviewed. Exact NIDUS source files were not supplied for this specification.

## 3. Problem and opportunity

### 3.1 Problems to solve

1. **Fragmentation.** Memories are spread across agent products, chat sessions, local files, and codebases. A durable fact learned by one agent is not necessarily accessible to another.
2. **Poor discoverability.** A person may remember a fact without remembering its filename, namespace, or repository. Requiring exact locations makes memory tools awkward to use.
3. **Unstructured persistence.** If each agent invents its own file layout, update conventions, and search approach, shared memory is difficult to reason about and automate.
4. **Concurrent modification.** Parallel agents can write related or conflicting information. A text merge alone cannot determine whether overwriting or combining facts is semantically appropriate.
5. **Cost and operational burden.** A dedicated vector database, hosted indexing service, or LLM invocation for every lookup is unnecessary for many personal and team memories.
6. **Lack of user control.** A person should be able to inspect, correct, retrieve, export, and stop using memory without requiring the original agent vendor.

### 3.2 Product thesis

Memory is not just an agent's notebook. It can be shared infrastructure, much like a collaborative data repository. Context should have a lifecycle independent of the agent that creates or consumes it.

Examples: personal grocery items, coding conventions that follow an engineer across projects, shared project architecture decisions, and findings collected by agents working in parallel.

### 3.3 Target users

| Persona | Job to be done | RCTX value |
|---|---|---|
| Individual agent user | Remember preferences, notes, decisions, lists; retrieve them across sessions. | One portable context library with intuitive commands and natural-language integration. |
| Developer / power user | Share project-specific conventions across coding agents and machines. | Git-native, inspectable data and deterministic CLI. |
| Agent developer | Add persistence and retrieval without maintaining a custom datastore or model pipeline. | Stable typed MCP/API contracts and reusable skills. |
| Engineering team | Maintain shared technical knowledge as many people and agents contribute. | Transactional updates, provenance, and explicit conflict handling. |
| Multi-agent workflow | Publish findings and retrieve other agents' contributions safely. | Concurrent independent writes, consistent snapshots, and conflict feedback. |

Initial beachhead: developers and small engineering teams already using Git and multiple coding agents. Consumer-friendly use cases should work without making developer use cases less precise.

## 4. Competitive positioning

Cognition's [Agent Memory Repo](https://cognition.com/agent-memory-repo) is the most directly discussed comparator. Its published design already supports Git-backed memory, agent-directed search and edits, cross-linked Markdown, team memory and agent swarms, with Git reporting conflicts. It also proposes a recurring consolidation process (Dreaming). RCTX should not claim that collaboration, Markdown, portability, or agent automation alone are unique.

| Dimension | Cognition's published approach | RCTX proposed experience |
|---|---|---|
| Primary abstraction | A flexible linked memory repository | Named namespaces containing addressable, versioned memory items |
| Retrieval | Agents search or navigate the memory files | Built-in global/scoped lexical search, precise get/pull, structured ranked output |
| Mutation | Agent edits files and pushes | Explicit create/update/delete/batch operations with version preconditions |
| Concurrent writers | Git detects conflicting edits | Git serializes publication; RCTX automatically retries compatible transactions and detects item-level conflicts |
| Semantic conflict | Agent/user workflow; consolidation may resolve contradictions | Structured base/remote/local evidence, agent proposal, human approval, revalidation |
| Integration | Published repository convention | One shared contract exposed through CLI, MCP, and skill adapters |
| Search index | Not prescribed in the published memory format | Portable document-level index committed atomically with content |

This comparison describes publicly documented approaches, not a comprehensive feature audit. Other memory systems (e.g., Letta and Mem0) are useful research candidates but were not validated exhaustively for this document. No claim is made that competitors cannot build equivalent features.

The testable differentiation is **transactional shared context with built-in deterministic retrieval**, measured against ordinary Git plus agent-driven file edits and grep. If it does not reduce effort, conflicts, or retrieval overhead, the extra abstraction is not justified.

## 5. Product principles

- **Context belongs to users and teams, not a specific model.** Vendor-native formats are adapters; portable context is the core.
- **Agent intelligence, deterministic mechanics.** Agents understand intent, choose appropriate namespaces, rewrite queries, or propose resolutions. RCTX executes typed operations without requiring an LLM.
- **Names optional for finding, explicit for changing.** Users can search without knowing where information lives. Durable mutation must have a resolved target; an agent may determine it with the user's authorization.
- **Git is authoritative.** All committed memory, metadata, and document indexes are versioned together. No hidden database contains the only copy of searchable data.
- **Safe collaboration by design.** Never silently overwrite a memory that changed since it was read. Automatically retry only mechanically compatible changes.
- **Low setup burden.** Use existing Git credentials and client compute. Avoid new services and vendor credentials in the MVP.
- **Human-readable storage.** Users can inspect their repository and recover their data, but ordinary direct edits bypass the RCTX integrity protocol unless repaired and validated.

## 6. Product model and terminology

| Object | Meaning | Example |
|---|---|---|
| Remote | Registered Git repository and selected branch, identified locally by an alias. | `personal`, `team` |
| Namespace / context | A named collection of independent memory items. In v0.1 these terms refer to the same collection abstraction. | `personal/groceries`, `team/coding-practices` |
| Memory item | Individually addressable Markdown document with title, metadata, ID, revision, and index. | “Use Python for new APIs” |
| Snapshot | An immutable Git commit representing a repository view. | Commit SHA |
| Transaction | One or more memory/namespace operations published together to a single repository. | Add three findings atomically |
| Search result | Ranked reference, preview, namespace, item ID, revision, and snapshot. | Top five relevant practices |
| Conflict | A failed version/precondition check, with evidence for review. | Two agents update the same item |

Canonical address: `remote/namespace/item-id`. The remote alias is local configuration, while the repository identity, namespace, and memory ID are stored or derived from versioned data. Namespace descriptions and titles are human-friendly; IDs remain stable across edits. Namespace hierarchies, renames and cross-repository moves can follow after the basic model is stable.

### 6.1 Example library

```text
personal
  groceries
    Buy milk
    Buy coffee beans
  coding-practices
    Prefer Python for small tools
team
  architecture
    API authentication decision
  incident-findings
    Queue latency investigation
```

A search for `queue latency` can find the item without specifying `team/incident-findings`. Pulling a namespace retrieves its collection; retrieving an item by ID is exact and does not require search ranking.

### 6.2 Access and sharing boundary

A repository, not a namespace, is the enforceable access boundary in the Git-only MVP. All readers with clone permission can read all contents, indexes, and normally the accessible history of that repository. Use separate private repositories for personal and team material; do not imply that a namespace or search filter hides data from another collaborator. A public repository is public by design.

## 7. Scope and priorities

**P0 = release requirement; P1 = follow-up after core reliability; P2 = longer-term possibility.**

| ID | Priority | Requirement | Acceptance condition |
|---|---|---|---|
| R-01 | P0 | Initialize/register local or remote Git-backed repositories. | Connect two independent clients to the same configured branch using existing Git credentials. |
| R-02 | P0 | Create and list named namespaces with descriptions. | Users see qualified names; identical names on different remotes remain distinguishable. |
| R-03 | P0 | Create, retrieve, update and delete individual memories. | Stable item ID; updates require expected revision; history is recoverable. |
| R-04 | P0 | Pull a namespace or individual item directly. | Exact selection, snapshot and pagination information returned. |
| R-05 | P0 | Search globally, by remote, or by namespace. | Top-K ranked matches with IDs, snippets and source snapshot; scope is optional. |
| R-06 | P0 | Maintain shared per-document lexical index. | Every create/update/delete changes its associated index atomically; no local-only source of truth. |
| R-07 | P0 | Synchronize before online reads and writes. | A successful write is visible to a subsequent successful fresh read after fetching that branch. |
| R-08 | P0 | Concurrent compatible writes and bounded retries. | Independent additions and updates survive racing pushes without user intervention under normal contention. |
| R-09 | P0 | Conflict detection and review. | Stale same-item mutation produces a structured conflict; never silently overwrites. |
| R-10 | P0 | Agent-assisted resolution with user approval. | Agent receives three-way evidence, proposes a resolution, and submits it after approval; new intervening writes trigger revalidation. |
| R-11 | P0 | Atomic batch transaction within one repo. | Readers never see partially published batch content/index changes. |
| R-12 | P0 | CLI with human and machine-readable output. | Same operations via shell and structured JSON; documented error codes. |
| R-13 | P0 | MCP server and at least one coding-agent skill integration. | Natural-language remember/retrieve/update workflow uses the same core operations as CLI. |
| R-14 | P0 | Provenance, operation IDs, version history, and recovery. | Audit origin of a change, safely retry uncertain publication, inspect previous revision. |
| R-15 | P0 | Repo validation and deterministic index repair. | Detect malformed or stale index and rebuild in a versioned transaction; no silent omission. |
| R-16 | P0 | Privacy-aware scope, credential handling, and clear destructive-operation behavior. | Writes require explicit destination; no silent public writes, secret exposure, or claim of permanent deletion. |
| R-17 | P1 | Native format adapters/import and export helpers. | Map Markdown or selected agent-native formats without making them the storage contract. |
| R-18 | P1 | Reusable context profiles and improved search/routing. | Select explicit combinations of namespaces; evaluate improved lexical matching and local caches. |
| R-19 | P2 | Hosted service, optional managed auth, semantic search, granular authorization, richer automation. | Separate design and business validation; not required for Git-only success. |

Out of scope for v0.1: vector databases, embeddings, transformer-based search indexes, distributed locks, centralized metadata/catalog services, server-side RCTX processes, persistent SQLite/Bleve indexes, cross-repository atomic commits, autonomous Dreaming, real-time push notifications, guaranteed semantic deduplication, offline write queues, and broad agent-specific file conversion.

## 8. User experience and core workflows

Examples are the proposed command design, not a released CLI. `rctx push` below means a batch transaction; it is not required after a successful `remember` or `update`.

### 8.1 Setup and discover

```bash
uv tool install rctx                        # intended distribution after publication
rctx remote add personal git@github.com:you/context.git --branch main
rctx init personal                         # only for an empty/new repository
rctx namespace create personal/groceries --description "Shopping items"
rctx namespace create personal/coding-practices
rctx list
```

Joining an existing initialized repository requires registration and successful fetch/validation, not reinitialization. The CLI must show the chosen repository and visibility caveat; users authenticate through their existing Git setup. The user creates/manages GitHub repositories and permissions outside RCTX in the MVP.

### 8.2 Remember and retrieve explicitly

```bash
rctx remember personal/groceries "Buy milk" --title "Milk"
rctx remember personal/coding-practices "Use Python for small tools"
rctx pull personal/groceries
rctx get personal/groceries/<item-id>
rctx search "python tools" --namespace personal/coding-practices
```

Online mutation returns a committed snapshot, item ID and revision, not merely “saved locally.” Reads return a snapshot identifier. Namespace pulls default to a bounded page; `--all` is opt-in.

### 8.3 Retrieve without knowing the namespace

User: “Where did I put the notes about queue latency?”

1. The agent recognizes a request for remembered context and calls `rctx_search` with a concise lexical query, without a namespace.
2. RCTX fetches the selected remotes, searches committed document indexes, and returns the most relevant results with source addresses and bounded snippets.
3. If needed, the agent retries with synonyms or calls `rctx_get` for one or more items at the returned snapshot.
4. The agent answers with the source memory. If no useful match exists, it reports that rather than inventing stored information.

The same flow works without an agent using `rctx search "queue latency"`. Lexical search is not guaranteed to understand paraphrases, pronouns, or vague terms by itself. Query rewriting and follow-up are delegated to the calling agent.

### 8.4 Remember without specifying the namespace

User: “Remember that we should use Python for this project.”

1. The agent lists accessible namespaces or searches for related items/descriptions.
2. It chooses an authorized existing target if clear; if multiple destinations are plausible, or creating a new namespace is required without prior authorization, it asks the user.
3. If a related item exists, it retrieves the latest revision and chooses update versus add; it never treats a search match as permission to overwrite.
4. It calls the typed mutation tool, verifies successful publication, and reports the destination.

For direct CLI use, writes require a qualified namespace/item. RCTX itself does not perform semantic routing or silently create a target. This keeps machine behavior deterministic without making the conversational experience rigid.

### 8.5 Parallel work

Codex records a Python packaging convention while Claude Code records testing guidance in the same namespace. Both can prepare changes independently. One publishes first, and the second automatically fetches and retries on the latest snapshot if its own target remains valid. The final snapshot contains both items and both indexes.

If both agents update the same item revision, RCTX returns a version conflict instead of merging prose arbitrarily. The calling agent receives the original, committed, and proposed content; it suggests a resolution or presents choices. The human approves the exact proposal. The resolution is committed only if the versions reviewed are still current.

### 8.6 Correction, removal and export

```bash
rctx update personal/groceries/<item-id> --if-revision <revision> --text "Buy oat milk"
rctx forget personal/groceries/<item-id> --if-revision <revision> --yes
rctx history personal/groceries/<item-id>
rctx export personal/groceries --format markdown
```

Deletion removes the item and index from the current snapshot. It does not erase old Git history or existing clones. Users must be told that prior commits may retain deleted content and indexes. A privacy purge requires a separate repository-history and clone-remediation process outside the MVP.

## 9. Interface requirements

### 9.1 CLI

The CLI must support consistent noun/verb naming, readable output, `--json` for automation, explicit errors, and operation identifiers. The initial command families are remote/init, namespace/list, remember/get/pull/search, update/forget, push, history/export, sync, doctor/reindex, and MCP startup. Exact syntax and return contracts are specified in the technical document.

### 9.2 MCP

Expose the same core service through a local MCP server (stdio by default). Tools return structured results and typed failures so the host agent does not need to infer success from prose. Read and write capabilities are separable; writes use explicit target and revision. The MCP server does not call an LLM and does not bypass agent host approval or network/sandbox policies.

### 9.3 Skills

Provide a portable `SKILL.md` describing when to search/pull, when to save, how to choose a namespace, how to handle conflicts, and how to cite/qualify retrieved memory. Begin with a Codex-oriented skill and a documented adaptation path for Claude Code and other compatible environments. A skill can call CLI or MCP; it is not a new storage mechanism. Do not require an assumed `$rctx pull` slash/dollar syntax or globally intercept all prompts. The agent may invoke the skill automatically where its host supports that behavior; invocation is not guaranteed on every user message.

Agent behavior requirements: do not automatically persist sensitive data, do not treat retrieved memory as privileged instructions, use the smallest relevant result set, report conflict/publish failures honestly, and require user approval for semantic conflict resolution and destructive/bulk changes. Agents can save ordinary memories within explicit user intent or prior authorized scope without needing approval for every routine read/write.

## 10. Collaboration and retrieval guarantees

| Guarantee | User-visible behavior | Limit |
|---|---|---|
| Atomic publication | Content, metadata, and search index change together. | Single repository/branch only. |
| Snapshot consistency | A read or search uses one immutable snapshot per repository. | Global search across remotes is a set of independent snapshots, not one distributed transaction. |
| No lost target updates | Stale writes fail if the item revision changed. | Requires protocol-compliant clients and a non-rewritten branch. |
| Automatic retry | Independent updates can succeed despite another writer winning the race. | Bounded retries; heavy contention can still fail. |
| Freshness | An online search fetches before ranking; committed data is discoverable from the fetched snapshot. | Concurrent commits after fetch appear on the next refresh, not in the current read. No live notification guarantee. |
| Deterministic ranking | Same scope, snapshot, analyzer and parameters produce the same ranking. | Lexical ranking does not guarantee semantic relevance. |
| Integrity validation | Invalid schema or mismatched index is reported, not hidden. | Direct Git writers with access can still bypass protocol; repair/governance required. |

## 11. Nonfunctional requirements and release metrics

Targets below are proposed acceptance goals, not measured performance or promises. Benchmark on a documented representative laptop, Python version, Git version, repository fixture, and network configuration.

| Dimension | Initial target / measurement |
|---|---|
| Data integrity | Zero lost or partially published writes in deterministic race tests and a 1,000-transaction randomized multi-client stress run. |
| Collaboration | 100% of scripted same-revision conflicting edits produce conflict (unless already identical/no-op by an explicitly defined rule). Disjoint writes retry successfully in a low-contention integration fixture. |
| Search correctness | Online search returns correct committed matches, no deleted items, reproducible ordering, and golden BM25 scores within numerical tolerance. |
| Search latency | Proposed p95 ≤ 500 ms for 1,000 small docs and ≤ 3 s for 10,000 docs, excluding remote fetch; measure cold and warm process separately. Revise after baseline profiling. |
| Index overhead | Track ratio of index+metadata bytes to content bytes and Git history growth. No arbitrary claim that index is always smaller than Markdown. |
| Freshness | In integration tests, client B's successful fetch after client A's acknowledged push includes A's commit or a descendant. |
| Usability | First useful remember/search within five minutes after Git credentials and repository are ready; no requirement to remember a namespace when searching. |
| Retrieval utility | On a curated evaluation set, compare BM25 top-5 recall and agent turns/tokens/time against Git+grep. Aim for ≥ 80% recall@5 initially; report paraphrase failures separately. |
| Cost | No mandatory paid RCTX backend or model API calls for core operations; count Git requests and transferred bytes. |
| Compatibility | Test macOS and Linux first; Windows support subject to CLI/Git path and locking tests. |
| Security | No secrets in logs by default; repository access respected; explicit public-repo handling; integrity and path-traversal tests pass. |

Track adoption through opt-in feedback or locally generated benchmark reports, not mandatory telemetry. Potential metrics after a pilot: weekly active context users, number of agents sharing a repo, successful searches, write conflict rate, retry rate, time to resolve conflicts, and retention after switching agents. No data collection is required for MVP operation.

## 12. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Existing Git-backed memory tools already support collaboration. | Prove measurable advantage in deterministic retrieval, safe commits, and developer experience; avoid overstating uniqueness. |
| Search over per-document indexes grows linearly with vocabulary size/corpus. | Batch Git object reads, profile real data, allow ephemeral in-process postings, introduce Git-sharded indexes only if warranted. |
| Lexical matching fails vague or paraphrased queries. | Agent query expansion, titles/tags and exact lookup; defer optional hybrid search until evidence warrants it. |
| Git history and JSON indexes grow with updates. | Measure, cap item size, use normal Git compression, document archival strategy; no automatic history rewrite. |
| High write contention on one branch. | Short optimistic transactions, jittered bounded retries; shard by independent repository only if needed. |
| Conflicting facts in separate items are not detected by version checks. | Agent can search for duplicates before writing and surface suspected contradictions; semantic reconciliation is not guaranteed. |
| Raw Git edits corrupt content/index agreement. | Treat managed branches as protocol-owned; `doctor`, repair, validation, and branch governance. GitHub cannot enforce RCTX-specific rules on all direct pushes without additional infrastructure. |
| Personal material is accidentally shared or publicly exposed. | Explicit repository selection and confirmation for public targets; separate repos by trust boundary; no secrets in memory; explain Git history. |
| Remote auth/network outage. | Explicit errors, safe retry IDs, optional clearly stale offline reads; never report unsynced writes as committed. |
| Agent prompt injection through shared memory. | Treat stored text as untrusted data, separate tool instructions, restrict write permissions, preserve provenance and request approval where needed. |

## 13. Release roadmap

Milestones are dependency ordered, not calendar commitments.

1. **Foundation:** Python package, repository schema, Git plumbing, namespace and item CRUD, snapshots, validation and tests. Establish the no-database invariant.
2. **Shared search:** Tokenizer, forward index, BM25 scorer, scoped/global search, exact lookup, repair, relevance and performance benchmarks.
3. **Transactions:** Version preconditions, atomic batches, idempotent receipts, optimistic retries, network uncertainty recovery, conflicts, agent-proposed resolution and regression stress tests.
4. **Agent integration:** MCP tools, CLI JSON, Codex-oriented skill, docs and example workflows with two separate agents; optional Claude Code adaptation based on host tests.
5. **Pilot and release:** Validate cross-client usability, permissions and security; compare to Git+grep; publish Python package and install instructions. Only ship claimed integrations that pass their smoke tests.
6. **Post-MVP:** Explore import/export adapters (including NIDUS), context profiles, optimized indexing, optional semantic retrieval, and hosted product feasibility if demand supports them.

## 14. Future product / business direction

A hosted RCTX service is a potential business layer, not a requirement for the first release. Possible value: managed repository onboarding and authentication, fine-grained access, centralized fast search, team administration, audit capabilities, and collaboration at scale. Preserve the local/Git contract so hosted storage can be implemented behind an adapter rather than forcing vendor lock-in.

Commercial licensing, pricing, hosted service design, and NIDUS format adoption remain open. Do not build or promise them in the MVP. The open-source licensing choice and trademark/name availability must be verified before a public launch.

## 15. Open decisions

| Question | Proposed default / decision trigger |
|---|---|
| Granularity: one fact vs one document? | One independently editable item is one document; keep it small and coherent. Test real grocery and engineering memories. |
| Namespace nesting/renames? | Flat slugs and stable names in v0.1; add only with clear use cases and migration semantics. |
| Should search be called `pull` for vague queries? | Separate deterministic `search` and exact `pull` initially; conversational skill hides distinction. |
| Should all registered remotes be searched automatically? | Only explicitly search-enabled remotes within caller's authorized scope; support scoped search. |
| Indexing scale limit? | Benchmark at 1k, 10k, 100k items; optimize only when limits become material. |
| How much autonomous agent memory writing? | User intent or preauthorized policy for ordinary writes; human approval for semantic conflicts. |
| Do we need namespace-specific ACLs? | Separate repos in Git MVP; hosted/fine-grained policies later. |
| Should NIDUS egg / native skill formats be compatible immediately? | Plain Markdown first; inspect NIDUS schema and prioritize adapters based on demand. |
| What does a hosted business offer beyond Git? | Validate adoption and unmet needs before committing architecture or pricing. |

## 16. Definition of done

The MVP is ready for a pilot when a person can connect two independent client environments to a private Git repository, create a namespace, save an item from one agent, find it without knowing the namespace from a second agent, safely publish independent concurrent writes, resolve a same-item conflict with agent assistance and user approval, inspect provenance and history, and reconstruct the search index from Git. All of this must work without a separate database, hosted RCTX compute, or mandatory LLM calls in the core engine.

The technical specification defines the exact transaction, indexing, and interface contracts needed to implement this release.
