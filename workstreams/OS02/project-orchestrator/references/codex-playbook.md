# Codex execution playbook

## Choose the mode

Read the [project intake playbook](project-intake.md) to identify the pathway and stop condition. Use a scoped assignment for each independent workstream. The coordinator handles routing, monitoring and evidence review. Workers handle implementation, integration and tests. Use the fresh visible route by default and honor any explicit authorized alternative. For delegated work, give each worker a separate write scope unless the lead deliberately serializes the shared area.

| Mode | Action | Completion condition |
| --- | --- | --- |
| Explore | Read the entry file, project constraints, evidence, and existing chats as authorized. | Findings and unresolved questions are recorded. |
| Plan | Define task dependencies, inputs, write scopes, acceptance criteria, and expected evidence. | The plan names the decisions needed before execution. |
| Build | Implement the approved brief and verify the normal entry points. | Artifacts and passing evidence are available for review. |
| Autonomous | Keep eligible work moving within the authorized scope. Resolve routine implementation questions from the brief, contracts, and evidence. | Every authorized deliverable is verified or has a specific remaining gate. |
| Audit | Review the exact candidate and rerun acceptance checks in isolated fixtures using an independent reviewer. | The reviewer records the tested candidate, commands, outcomes, and open findings. |
| Recovery | Inspect the latest claim, heartbeat, host status, and artifacts. Apply an authorized claim transfer and resume from durable evidence. | One active writer owns the resumed task and its next action is recorded. |
| Release | Assemble exact candidate and task evidence, obtain independent acceptance, and record the authorized local release. | The release command accepts the candidate and approval. |
| Budget | Use configured estimates, committed resources, and limits to run policy preflight. | The policy decision and any changed authorization are recorded before spending. |

## Prepare and dispatch

1. Read `AGENTS.md` plus the stage and project contracts. Use [the task brief](task-brief.md) for each assignment. Check the absolute workspace, the task's workspace-relative scopes, and active claims. Inspect changed paths at handoff. Keep in-scope work moving while a genuine permission or scope decision is pending.
2. Run `orbit --root WORKSPACE resume` and `orbit --root WORKSPACE dispatch-plan`. If the project uses policy or budgets, pass its approved input to `orbit --root WORKSPACE policy REQUEST.json` before performing the host action. A dispatch plan identifies eligible work. Host permissions and policy determine whether it can be sent.
3. For new visible work, use `team --visible-plan TASK` and `team --visible-attach TASK` using the procedure in the active toolkit’s `docs/everyday-work.md`. Get explicit permission to create the fresh sidebar chat, verify the exact ID before attaching, and deliver the approved instruction only after attachment. For an existing authorized workstream, find its chat using Codex `list_threads` on the correct host. Check registered session IDs and read only the metadata needed for the selected assignment. Match stable IDs from the project registry and confirm project or workspace context. Use `read_thread` with `includeTurns: false` to confirm metadata, and read a bounded latest turn only when authorized and necessary. Match by ID even when titles coincide.
4. For the manual or existing-session route, register an authorized agent and bind its actual session with `agent register AGENT --provider codex --session-ref THREAD_ID --scope SCOPE`. Add `--capability session-worker` and a matching `sessions` scope only for a reviewed Orbit-managed native worker. Assign the task and retain the returned claim. Run `dispatch-request TASK --claim CLAIM` and compare the returned session, scope, and claim with the approved brief.
5. Use the host tool authorized for the action. Use host subagents only inside authorized workstream chats, within their scope and the host’s permissions. Reuse an existing sidebar chat through `send_message_to_thread` only when the user has given the explicit permission that tool requires. Use `create_thread` only when the user explicitly requested a new sidebar chat. If host delivery lacks authorization, leave the approved brief and assignment available to resume. A dispatch request records the prepared action and host delivery must be observed separately.

## Wait and record observations

Wait on a small batch of active sessions, for example one to four. Use the last returned cursor for each target when available and keep individual waits at 60 seconds or less so the lead can handle new input.

```json
{
  "targets": [
    {"threadId": "first-verified-thread-id"},
    {"threadId": "second-verified-thread-id", "afterCursor": "last-returned-cursor"}
  ],
  "timeoutMs": 30000
}
```

Call Codex `wait_threads` with those arguments, adding the observed `hostId` to targets when needed. A call can return early as one target finishes or needs attention. For each poll, match `poll.thread.id` to the registry's `thread_ref`. For list results, match `threads[].id`. Use the returned status. A missing result or timeout leaves the previous observation intact. Keep concurrently eligible work moving and revisit the remaining sessions in the next batch.

If the workspace has a coordination registry, send a metadata-only projection of the actual host payload to the CLI on stdin. Keep the observed IDs and statuses, including object-shaped status when supplied. Omit turn content and other session data.

```sh
orbit --root WORKSPACE observe-threads < observation.json
orbit --root WORKSPACE monitor
```

The input object can contain `polls` with entries shaped as `{"thread":{"id":"…","status":"…"}}` or `threads` with entries shaped as `{"id":"…","status":"…"}`. Use the host tool's real observation to populate that object. Report observed status separately from task completion. Record an authorized heartbeat against the active claim only when supported by evidence of live work.

## Handoff, recovery, and release

1. Resolve routine worker questions using the approved brief, contracts, and direct checks. Record consequential decisions where a new worker can find them. Ask the founder for decisions that require their authority, with the affected task and independent work still in progress.
2. For each proposed completion, inspect the named artifacts, confirm the write scope, and review the prescribed checks performed by the authorized worker. Capture the verified artifact with `evidence TASK PATH --claim CLAIM` and complete with `complete TASK --claim CLAIM`. Fix or requeue work whose acceptance criteria remain unmet.
3. On restart, run `resume` and `monitor`. Reconcile claims with current observations and disk evidence. A stale finding requires a recovery decision. Before requeueing, confirm the claim and its observed heartbeat are current, quiesce the former writer where authorized, and record the reason. Use the recovery proposal's heartbeat with `requeue TASK --claim CLAIM --reason REASON --expected-heartbeat TIME` when supplied. Reassign with a new claim and brief that names the reusable evidence.
4. Give the independent reviewer the exact candidate identifier, task list, fixtures, and acceptance commands. Resolve findings and repeat affected tests on the final candidate. When authorized, run `release RELEASE_ID --task TASK_ID --approval PATH` using that reviewer's passing approval. Repeat `--task` for each covered task. Record the resulting release and remaining decisions in the project handoff.
