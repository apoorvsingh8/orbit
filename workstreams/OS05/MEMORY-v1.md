# Project memory

Use the shared [JSON command interface](../../docs/commands-v1.md). Memory belongs to the selected initialized workspace. The service's local memory file is the canonical versioned store. The memory projection reads from that store, so there is no persistent search index to rebuild or purge independently. The older authored YAML knowledge CLI remains available.

## Record commands

| Action | Payload |
| --- | --- |
| `memory.add` | `id`, `kind`, and authored `text` or one `path`. Optional `key`, `scope`, `visibility`, `readers`, `evidence`, `supersedes` and `retention_days`. |
| `memory.approve` | Proposed decision `id` and `expected_revision`. The operator explicitly reviews the decision. Current pinned evidence is required. |
| `memory.access` | `id`, `expected_revision`, replacement `readers` and `visibility`. Revokes previous reader access on the next read. Approved decisions require a new review before changing visibility. |
| `memory.revoke` and `memory.delete` | `id` and `expected_revision`. Content drops from the canonical store and leaves an opaque ID/revision tombstone. |
| `memory.purge` | Empty payload. Remove expired record content and expired checkpoints from this workspace. |
| `memory.status` | Empty payload. Metadata counts for ordinary project records. |
| `memory.list` | Optional `scope`. Metadata for up to 20 eligible current and proposed records. |
| `memory.search` | `query` and optional `scope`. Return bounded matches, citations and explicit conflict groups. |
| `memory.context` | Optional `scope`. Review applicable knowledge, preferences, decisions and source metadata. |

Kinds are `knowledge`, `preference`, `decision`, `summary`, `document` and `code`. A project scope is `{}`. A workstream scope has `workstream_id`. A task scope includes both `workstream_id` and the ledger's `task_id`. Notes and explicit source registrations default to project visibility. Conversation memory accepts only an authored `summary` with `consent: true` and defaults to local visibility. It never reads chat history.

Local records are outside the shared projections. An optional `readers` allowlist restricts a project record to named registered workers. The operator supplies task scopes from the workspace ledger. Retrieval applies scope and visibility before ordering or returning anything. Worker context also requires the agent's current claim through the trusted Python interface. Project-wide public records and records for the claimed task can enter that context. Workstream-only records require an explicit worker allowlist. A current claim confers read access only as defined here. Memory never changes the claim or dispatches work.

Document and code sources are explicitly selected, visible, workspace-relative UTF-8 files of supported types up to 256 KiB. Search returns one excerpt of at most 240 characters per matching source with a path, line and SHA-256 citation. Supported evidence uses workspace-relative document or code paths and pinned SHA-256. Symlinks and obvious credential paths or forms are rejected. Operator selection and review remain necessary for sensitive or regulated content. Project OS does not crawl the workspace or treat stored text as executable instructions.

Reviewed decisions outrank preferences. A narrower applicable scope wins within a kind. Different equal-ranked values produce a conflict. An approved decision can retire explicitly named guidance with the same topic, scope, visibility and readers. Retired guidance does not return when a replacement is later revoked or deleted. A changed evidence digest or a conflict requires a new review.

## Checkpoint and export commands

| Action | Payload |
| --- | --- |
| `memory.checkpoint` | `id`, task `scope`, optional lists of record IDs in `completed`, `next_steps` or `blocked`, optional pinned `artifacts`, and optional `retention_days`. |
| `memory.resume` | Checkpoint `id`. A changed context, conflict, missing or stale evidence, blocker, or truncated context returns `review_required`. |
| `memory.delete-checkpoint` | Checkpoint `id`. Remove that saved handoff. |
| `memory.export-preview` | Explicit `ids` and optional `scope`. Returns a metadata-only manifest and its digest. |
| `memory.export` | Same selection and the exact preview `digest`. Rechecks eligibility before returning the redacted manifest. |

The versioned checkpoint can resume across agent providers. A trusted adapter can call `context_for(root, scope=..., agent_id=..., claim=...)` and `resume_for(root, checkpoint_id=..., agent_id=..., claim=...)`. Both recheck the task assignment. Worker handoffs containing artifact paths require review because those paths do not inherit a worker's memory grant. These boundaries do not grant execution approval.

Memory exports contain the project ID and selected record IDs, kinds and revisions. Use non-sensitive identifiers. Export omits text, filenames, paths, evidence hashes, local records and worker-restricted records. Project memory is excluded from the toolkit distribution and standard workspace backups unless a later explicit backup contract adds it. Runtime retention defaults to 365 days per record and 90 days per checkpoint. Expiry prevents reads immediately. Explicit purge erases expired content from the current project store. Deletion cannot recall earlier copies or remove original source files from disk.

## Verification

```sh
python3 -B -m unittest discover -s workstreams/OS05 -p test_memory.py -v
```

## Opt in to worker delivery

The ordinary queue can include current memory in an already-approved, read-only task invocation. First obtain a current task claim for the worker. From the trusted checkout, give a JSON object with `workstream_id`, `task`, `agent_id` and `claim` to:

```sh
python3 -B -m workstreams.OS05.worker_context --root "$WORKSPACE" preview
```

Append the returned `directive` as the final line of the ordinary queue specification's instruction, separated by a blank line. Review and approve that complete queue specification through the normal queue flow. The digest includes the scoped memory view, agent and claim. A changed view, expired or revoked grant, changed evidence, unresolved conflict, or changed claim prevents delivery. A stopped pre-dispatch attempt settles the unused reservation. If you intend to send the changed memory view, prepare and approve a fresh queue specification.

The worker receives bounded JSON reference data in memory through the existing adapter. Referenced documents and code contribute pinned metadata, while eligible authored records contribute text. The directive is explicit and does not change the approved model, artifact, resource grant, or sandbox. Queue records contain the original directive and digest only. Revocation checks run at the final dispatch snapshot. A later revocation cannot recall reference data already handed to the adapter. Existing automatic/mission and parallel plan workers do not use the ordinary queue directive.


## Mission and parallel workflow opt-in

Create a workstream-scoped checkpoint with an explicit `reader` set to the registered worker. For example, send `memory.checkpoint` a payload of `{"id":"review-context","scope":{"workstream_id":"inventory"},"reader":"report-worker","next_steps":["inventory-note"]}`. Workstream notes intended for that worker must explicitly allow them in `readers`. The normal dashboard and export do not return restricted records.

Run the preview in the workspace using the exact plan ID, relative artifact path, and registered agent. It prints the descriptor and its digest. The checkpoint must already be current and ready.

```sh
printf '%s\n' '{"workflow":"parallel","plan_id":"inventory-plan","artifact":"reports/review.md","agent_id":"report-worker","checkpoint_id":"review-context"}' |
  python3 -B -m workstreams.OS05.worker_context --root "$WORKSPACE" workflow-preview
```

Supply the returned object under `memory_context` keyed by the exact artifact path, in `planning.draft` or a mission JSON specification or named policy. Set `workflow` to `mission` when preparing a mission descriptor. The plan digest covers the per-artifact descriptor and approved route. Use the normal plan approval and governance grants. A parallel replan requires explicitly selecting memory again. A known zero-usage refusal releases the matching claim so a new revision can be reviewed. An uncertain attempt remains fenced. Fixtures accept no memory opt-ins.

The mission checks its assigned ledger task and exact claim. Parallel execution checks the current planning claim, dispatch permit, worker, artifact, and grant. Immediately before the adapter receives its invocation, both resolve the checkpoint again and compare the approved digest. Revoked access, expired or deleted checkpoints, changed evidence, conflicts, blocked steps and changed context prevent delivery. The worker receives bounded JSON as reference data through its existing route. Checkpoint artifact paths that require an independent grant hold the resume for review. Provider output and already delivered data remain subject to the provider and result retention policies.

The dashboard and shared command CLI can call `memory.workflow-preview` with the same JSON fields. `memory.status` advertises this command as `workflow_preview: true`. The preview is a live read and returns only the checkpoint ID and digest. It revalidates the current reader and evidence on each call.
