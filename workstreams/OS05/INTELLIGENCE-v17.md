# Project intelligence

Intelligence searches an initialized workspace’s explicitly indexed text files and consented decisions and lessons. It runs locally using deterministic token ranking and a small built-in vocabulary covering software and project concepts. For example, a search for `permission` can find a passage about an authorization grant. Results contain a short excerpt and a citation with the record ID, revision and SHA-256. File citations also include the workspace-relative path and a one-based line when available.

## Index and retrieve

Pass one JSON command envelope at a time to `project-os --root WORKSPACE command`. The dashboard’s command endpoint accepts the same envelope. For example, pin an existing file and search it with these two separate requests.

```json
{"request_id":"index-access-design","action":"intelligence.index","payload":{"sources":[{"id":"access-design","path":"docs/access.md"}]}}
```

```json
{"request_id":"find-access-design","action":"intelligence.search","payload":{"query":"permission","limit":3}}
```

Use `intelligence.list` or `intelligence.status` with an empty payload to see IDs, revisions and availability. Refresh an edited file with `intelligence.index` and the file’s `expected_revision`. Search excludes files whose bytes changed after indexing. It checks note evidence the same way. The index stores file pins and authored records in local project service state. Index writes and safe file access require POSIX. Indexing accepts bounded UTF-8 text through explicitly supplied paths. The file reader rejects symlinks, hidden paths and recognized credential patterns. Only select material you have permission to use.

## Decisions, lessons and impact

Use `intelligence.record` with `id`, `kind` of `decision` or `lesson`, `topic`, `text`, `evidence` containing indexed source IDs, and `consent:true`. Evidence pins the exact current source revisions. Use `supersedes` to explicitly retire existing records of the same kind and topic. If current decisions with the same topic contain different text, `intelligence.advise` returns the conflicting citations and packing those decisions fails until they are resolved.

Use `intelligence.impact` with an indexed Python file ID. It reports direct and transitive dependents among current indexed Python files and lists files it could not analyze. It parses source with Python’s AST and resolves static imports among the indexed paths. Runtime imports, system dependencies, files outside the index and other languages are outside this analysis.

Use `intelligence.performance` with an empty payload to review counts from verified local mission and provider-worker publications. It reports measured token totals separately and excludes missing or changed artifacts. Use the figures as evidence for operator review. Agent routing and model training remain explicit operations.

## Review a context pack

After reviewing the sources, call `intelligence.context-pack` with `{"ids":["access-design"]}`. The returned descriptor pins the exact workspace, IDs and pack digest. Pass the descriptor as the orchestration policy’s optional `context` before approving the plan. The orchestrator includes it in the approval digest. The queued session stores the descriptor and resolves it at native dispatch. Use `intelligence.resolve-pack` with `{"descriptor": ...}` to validate it again. A changed source, evidence revision, decision conflict or revoked record invalidates the approval’s context. Retrieved excerpts are reference data and carry no execution authority. The live read runs again even when its request ID is reused.

To stop later pack resolution and retrieval, call `intelligence.revoke` with the record ID and its current `expected_revision`. Revocation cannot retract excerpts that have already reached an authorized recipient.

## Reuse across projects

Mark each eligible source or note `shareable:true` with `consent:true`. In the source project call `intelligence.share` with a grant `id`, the target enrollment ID in `project`, the exact `ids`, a UTC `expires` up to 30 days ahead, and `consent:true`. Both projects must enroll each other using the existing project registry. A record can be shared only if its evidence is shareable too.

From the receiver, call `intelligence.reuse` with `source_project`, `grant_id` and `query`. The result contains bounded excerpts and opaque record citations. It omits source paths and evidence lists. Reuse checks the live grant, both workspace identities and the pinned revisions every time. Call `intelligence.revoke-share` with the grant ID in the source project to stop later reuse.
