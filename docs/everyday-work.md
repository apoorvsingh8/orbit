# Everyday work from your coding agent

Stay in the conversation already open for your project. Use the dashboard for decisions, evidence, and views you want to inspect directly. Start with the `workspace` and `install_dir` from setup so the agent uses the correct project and local launcher.

| Job | What to ask the agent | What to expect |
| --- | --- | --- |
| Resume after a break | “Resume this Orbit workspace. Tell me what's ready, what's blocked, and the one decision I should make next.” | Current task and workflow IDs, latest evidence, and any gate still pending. |
| Plan a bounded change | “Propose the smallest change to fix [problem]. Limit edits to [scope]. Name the test and wait for review.” | A proposed scope and acceptance check. |
| Review a decision | “Show the pending approval for [item]. What worker, model, files, output, and limits would I authorize?” | The exact revision and scope, plus the local review link if available. |
| Check a result | “Show the verification for [artifact]. If it failed, explain the check and propose a bounded repair.” | The observed test result, evidence path or receipt, and the need for any renewed approval. |
| Hand off | “Write a handoff for [item] with its workspace ID, verified evidence, and next authorized action.” | A short note with exact IDs or paths another agent can reopen. |
| Find work later | “Pin [item]” or “Snooze [item] until [date and time].” | Organization in the current workspace. Execution authority stays with the reviewed action. |

## Route the request

Start with the requested outcome and the selected project. Check existing requirements, tasks, evidence and approvals before opening a new line of work. The [intake playbook](../workstreams/OS02/project-orchestrator/references/project-intake.md) lists the inputs, deliverables, gates and transitions for Ideate, Research, Write requirements, Implement existing requirements, Build new, Improve existing, Test / QA and Diagnose / repair.

Ask for the pathway directly or describe the outcome. For example, “Compare three approaches using our current constraints. Save the findings and stop before requirements” calls for Research. “Implement the accepted parser spec, preserve the current CLI contract and test the integrated candidate” calls for Implement existing requirements followed by Test / QA. “Find why this acceptance check fails and report the evidence” calls for Diagnose / repair with diagnosis-only scope.

Use `orbit --root WORKSPACE pathway preview 'GOAL'` to inspect a proposed route. In an initialized or adopted project, record the selected route with `pathway record 'GOAL'` and read it with `pathway show`. Pass `--pathway ID` to preview or record the user's explicit choice. Add a stable `--conversation CHAT_ID` to save and resume this conversation's route. See the [copyable intake commands](../workstreams/OS02/project-orchestrator/references/project-intake.md#preview-record-and-resume-a-route) for evidence flags and chat command payloads.

Keep accepted requirements, baseline and evidence in the current project when changing pathways. For a separately authorized local coordinator guard, follow [hook setup and host trust](coordinator-host-guard.md). Frame the new scope and explicitly record any decision that invalidates an earlier check. The coordinator tracks the route and approval state, plans scoped tasks, and opens authorized workstream chats. A request for planning or diagnosis can finish with the accepted artifact for that step.

## Read status from the installed CLI

From a POSIX shell, set `orbit_cli` and `workspace` to the paths from setup. These are workspace reads. If you use a checkout, use `./orbit`. In Windows PowerShell call the full launcher path with `python`.

```sh
python3 "$orbit_cli" --root "$workspace" resume
python3 "$orbit_cli" --root "$workspace" monitor
printf '%s\n' '{"action":"workspace.list","request_id":"attention-example","payload":{"filter":"attention"}}' \
  | python3 "$orbit_cli" --root "$workspace" command
```

Open **Workspace** for the project summary, **Kanban** for the [board and dependencies](v18-workspace.md#read-a-kanban-card), and **Goals** for the current workflow plan. The installed dashboard reports the project in its header. Check it after switching projects, especially when two have similarly named tasks. A reported active provider session may have no verified task result yet. Use the result or evidence view to confirm delivery.

## Handoff and links

For any link the agent provides, verify that it opens the expected local dashboard project and item. Use item links to inspect work and approval links to review the exact request. Opening a link gives you a place to inspect the record. Use the separate approval control to authorize it. Read the actual scope, worker, budget and expiry before deciding.

See [ask the CLI for a task, approval, or result link](dashboard-links.md) for copyable commands, supported IDs, and the already-running dashboard option.

If the link is stale or the dashboard has stopped, reopen the same workspace and ask the agent to locate the exact item ID or regenerate the link. If an approval has changed, inspect the current revision before authorizing anything. Share a workspace ID, item ID, and short evidence summary when the recipient uses a different machine. A loopback URL only works against that machine's own dashboard. Keep personal files, tokens, and provider transcripts out of handoffs.

> Resume [workspace ID] at [item ID or supported local link]. Check [verification or evidence path]. Continue within [scope] and ask before crossing [approval boundary].

If work is currently running, use the scope and lifecycle controls shown for that item. After an uncertain interruption, locate its receipt and verify whether the action took effect before sending another run. See [recovery and operations](operations.md#approve-work-and-recover-safely).

## Parallel sessions

Ask your coding agent to “split this into independent tasks, run the approved work in parallel and monitor the results.” The installed Codex and Claude Code skills coordinate the work from your current chat. That chat only orchestrates. It takes in changes, queues, starts and steers work, even small changes, and stays free for you. Workers do the implementation, integration and tests. The chat routes, monitors, triages and accepts recorded evidence. On a supported interactive host, [start each independent workstream as a fresh, visible chat](#start-a-visible-worker-from-chat). Use **Sessions** in the optional local dashboard to inspect the binding and task evidence.

Check pending tasks, completed dependencies, overlapping paths, current assignments and previous worker sessions. When the user explicitly authorizes managed headless execution, Orbit schedules ready independent tasks within the workspace budget. You can use one approved subscription for multiple workers, or distribute tasks across both. Include only routes you approve. A task assignment on its own never starts a subscription turn.

### Ask which model would handle each task

> Show me the approved models for the parser and its tests, explain each choice and flag anything blocked. Wait to start.

Use `orbit --root PROJECT team --models` on macOS to inspect local CLI catalogs and saved routes without sending a task prompt. Distinguish observed exact IDs, aliases, configured-only models and authorized routes. A catalog entry cannot confirm account access, quota or spending eligibility. If a probe times out or returns only aliases, verify the exact ID separately. At setup, use the observed exact IDs to propose a default and a task-by-task model split, even for a single provider. For example, consider a separate build model if two suitable IDs are verified. Explain the tradeoffs using the user's constraints and available evidence. Avoid guessing quality or spend from model names. Confirm the routes and limits together as part of workspace authorization. Keep existing approved routes until the operator explicitly changes them. See [automatic worker setup](onboarding.md#automatic-workers-from-chat) for exact IDs, `--team-route build@codex=BUILD_ID` overrides and turn limits.

For existing tasks, send up to 64 briefs on stdin to `orbit --root PROJECT team --recommend`, for example `{"tasks":{"api":"Draft parser changes"},"roles":{"api":"build"}}`. Omit roles for inference. Use saved authorization only. Report the role, provider, exact model, reason, selection, skipped work and remaining capacity. This preview starts nothing. Recheck before dispatch because readiness can change.

A role override takes priority. With one approved plan, its default covers every other role. With both defaults, build starts on Codex. Research, design, review, test and documentation start on Claude. Other ready tasks of the same role alternate between defaults within that batch. These defaults express preferences only. If a route fails, report the blocker and review authorization before switching models.

Before dispatch, a task’s role describes the planned work. A session type appears once Orbit has a matching session. Once dispatched, look for **Selected model** on the task's Kanban card or in its details. This is the route recorded for a matching worker session. A missing label means there is no confirmed selection to show. Check the session and task evidence separately to verify execution and completion.

### First use

Use the launcher and workspace from setup. Check the [Claude subscription requirements](claude-code.md) and [native session policy](native-sessions.md). Existing policy and configuration take precedence. For automatic delegation follow [worker setup](onboarding.md#automatic-workers-from-chat). For manual approval of a specific batch in an unconfigured macOS workspace, after explicit opt-in run `orbit --root WORKSPACE team --initialize`. Initialization alone saves no automatic model routes. Include `--claude-credits-off` only when enabling Claude with verified disabled Usage credits. This creates an approved-only workspace budget of 100 dispatches, 2 million estimated tokens, 12,000 wall seconds, 100 policy slots and zero monetary admission. Each turn estimates 20,000 tokens, 120 seconds and one slot. Actual subscription consumption can differ. Review governance limits when exhausted.

### Run and monitor a managed batch

Use this route after the user explicitly requests managed headless work. The agent should use existing task IDs or create scoped tasks with `task add`. From the selected project folder, supply JSON on stdin to `orbit team`. Replace the placeholder with an exact eligible model. Provide enough context for each worker to respond without checkout access.

```json
{
  "routes": {"codex": "EXACT_MODEL_ID"},
  "tasks": {
    "parser": "Propose a Python parser for unsigned decimal integers. Reject whitespace.",
    "tests": "Draft boundary tests for parse_uint(text), which rejects whitespace and negative numbers."
  }
}
```

Review the selected tasks, submitted text, routes and estimates. Within explicit authorization, send the same JSON to `orbit team --approve DIGEST --follow --results --confirm-user-approved-headless` from a verified interactive coordinator. The launcher registers a separate worker and a single-use grant per task. It reports session IDs and changes on stderr and returns a JSON summary on stdout. Omit `--results` for metadata only. Use the launcher's `link session SESSION_ID` for a specific session.

### Control the team queue

Automatic commands accept **tasks and optional roles only**. Use existing pending task IDs. Orbit reads the exact routes from the selected project's authorization. To preview the selection without launching, run this example after creating `parser` and `tests`.

```sh
batch='{"tasks":{"parser":"Propose a parser for unsigned decimal integers. Reject whitespace.","tests":"Draft boundary tests for parse_uint(text)."},"roles":{"parser":"build","tests":"test"}}'
printf '%s\n' "$batch" | python3 "$orbit_cli" --root "$workspace" team --recommend
python3 "$orbit_cli" --root "$workspace" team --queue-status
```

After explicit headless authorization and review of the selection and the whole queue, choose one dispatch mode from the verified interactive coordinator. Pipe the same `batch` to the chosen command in place of `--recommend`.

| Command | Effect |
| --- | --- |
| `team --start-now --confirm-user-approved-headless` | Queue the batch and wake the project consumer unless paused. Return immediately. |
| `team --enqueue --confirm-user-approved-headless` | Add the batch without starting a consumer. **An already running consumer can pick it up.** For a guaranteed hold, pause first or use `backlog plan` without starting. |
| `team --auto --results --confirm-user-approved-headless` | Run the selected ready work in the foreground and wait for candidates. This bypasses the background queue, so a queue pause does not hold it. |

Use `team --queue-pause` to hold new dispatches. Existing sessions continue. Inspect `team --queue-status` before the explicitly authorized `team --queue-resume --confirm-user-approved-headless`, which releases the entire project queue. The consumer can exit after ten idle minutes without progress and no active session. Completing a dependency with `orbit complete` wakes waiting work only when the queue is armed, unpaused and authorized.

To steer, send `{"brief":"replacement text"}` on stdin to `team --steer TASK`. A `replaced_queued` response keeps the same position. A `followup_queued` response identifies a separate task that waits for the earlier session. Neither response means a running worker received new instructions. Check the queue. In the interactive coordinator, pass `--confirm-user-approved-headless` with explicit user approval when steering creates a follow-up or when resuming its consumer.

After an interruption, check `monitor`, `team --status` and `team --queue-status`. Use `team --watch SESSION_ID OTHER_ID --results` with actual IDs to reconnect. A finished turn may leave its runtime idle. Inspect candidates privately, route authorized integration and checks separately, and record evidence. Reconcile uncertain turns before retrying. See [which process to monitor](operations.md#which-process-to-monitor).

## Backlog and milestones

For long work, ask in plain words: “plan this in milestones”, “add these to the backlog”, “start the ready work”, “what's the status and what needs review?”, “pause”, “resume” or “change the brief for [task]”. No dashboard is required. The chat keeps delegating, even small tasks, and stays free for you.

```sh
printf '%s\n' '{"tasks":[{"id":"api","title":"Add API","brief":"Implement ...","role":"build","scopes":["src/api"],"dependencies":[],"milestone":"M1","acceptance":"tests pass"}]}' \
  | python3 "$orbit_cli" --root "$workspace" backlog plan
python3 "$orbit_cli" --root "$workspace" backlog status
python3 "$orbit_cli" --root "$workspace" backlog start --confirm-user-approved-headless
python3 "$orbit_cli" --root "$workspace" backlog pause
python3 "$orbit_cli" --root "$workspace" backlog resume --confirm-user-approved-headless
```

Run each command separately with the installed launcher and `--root PROJECT`. Planning saves tasks without starting workers. For interactive work, open eligible visible sessions as tasks become ready. Use the flagged `start` or `resume` command only after explicit authorization for that managed headless action.

- Supply `id`, `title` and a self-contained `brief` per task. Add `role`, `scopes`, `dependencies`, `milestone` and `acceptance` as needed. A role omitted during planning is inferred. Keep briefs within 11,500 UTF-8 bytes each and requests within 1,000,000 bytes. Titles, milestones and acceptance text allow 200, 120 and 4,000 characters respectively.
- Plan up to 64 tasks per batch and 500 total. Put prerequisites in the same or an earlier batch or use existing ledger tasks. Identical submissions are safe to retry. A changed definition for an existing ID rejects the batch. Use steering for queued changes. The team queue has a separate 500-entry limit, including retained entries.
- `backlog status` reports ledger counts separately from phases. Inspect `waiting_on`, `scope_conflicts`, `integrity`, `session` and `next` before acting. If an interrupted plan has missing ledger records, retry the original batch. Resolve a changed plan or mismatched ledger before starting.
- Use `backlog status` to inspect progress. Use `backlog start` to queue the backlog under existing authorization, with the explicit headless flag in a verified coordinator. Add `--milestone M1` to either command to select one milestone. Check `waiting_outside_selection`, conflicts and deferred tasks. Dependents enter the queue up front and wait for completed prerequisites. Other approved work already in the queue can still run. If separate staged work blocks start, inspect the entire queue before authorizing its release. If workers are disabled, offer setup and wait for authorization.
- `backlog pause` and `backlog resume` control new dispatch across the whole project queue, including other milestones. Pause leaves dispatched sessions intact. Starting while paused preserves the hold. Steer queued work with `team --steer TASK`.
- A finished worker turn returns a candidate for review. Check the task and owner in `monitor`. Reuse its active `claim` or, for a ready unassigned task, take the claim from `assign TASK AGENT` with an eligible registered agent. Assignment alone starts nothing. Route integration and checks to authorized workers.
- Have the worker record the checked workspace file with `evidence TASK RELATIVE_PATH --claim CLAIM`. Review the evidence against acceptance criteria before `complete TASK --claim CLAIM`. Confirm completed status in `monitor` before reporting verified completion. An active queue can then dispatch eligible dependents.
- For a board link, use the dashboard URL verified for this workspace, preserve its project selection and replace the fragment with `#tasks/board`. Check the project ID and expected cards before sharing. Use `link task TASK` for a single item.

## Goals from chat

Tell your agent the outcome you want, for example “add input validation to the signup form and prove it with tests.” The agent reads status, tracks the chat and records scope and approvals, and routes all work, including configuration, to workers. It asks you only for what it cannot infer. That is usually the outcome, the file scope, exact models and limits, and your approvals.

1. **Scope.** The agent drafts a goal with files, acceptance check and quality profile, plus an optional short, non-sensitive title. It shows the draft under **Goals**.
2. **Plan.** It splits the goal into **Tasks** with dependencies and sends independent work to specialist **Sessions**.
3. **Approve.** You approve the exact digest, scope, routes and expiry (24 hours at most). Release review is a separate approval.
4. **Continue.** For a wake in this conversation, use [same-chat continuation](#continue-in-the-same-chat). For workflow-only continuation, after you approve and ask for automatic continuation, the agent runs `orbit --root WORKSPACE goal-wake start --background --confirm-user-enabled`. A wake only advances approved, unexpired goals that are ready. It never approves, releases or renews. Check `goal-wake status`.
5. **Pause or stop.** Ask the agent to `goal-wake pause`, `resume` or `stop`, or to pause or cancel one goal.
6. **Failures.** Held, uncertain or expired work lands in **Inbox**. The agent checks events, verifies what happened, then proposes a repair or a new plan. Renewal needs your new approval.
7. **Finish.** Workers run the checks and record evidence. The agent accepts it and shows it under **Results**. It stops the wake when the goals complete.

Team tasks from `team --auto`, `--start-now` and `--enqueue` and approved goal runs are separate. Team workers return candidates only and cannot write to your checkout. A goal run touches only its approved files. Neither lets an agent write arbitrary files or approves itself.

## Continue in the same chat

> Keep this chat coordinating the approved goal. Check every minute for worker results, advance the approved work and stop after verified final QA and merge. Pause for any missing permission or review.

This request permits recurring checks in this chat. It does not approve work, choose a subscription, enable paid usage or waive a release decision. Tracking a session alone schedules nothing. The agent can set this up from chat on a supported POSIX host without opening a dashboard.

1. Confirm the workspace, approved goal run and current chat. Run `orbit --root WORKSPACE team --track`. Save the returned Orbit `id` for `--session`. The native thread UUID identifies the chat to the provider and belongs only in a verified explicit tracking command if needed.
2. Prefer an available same-thread scheduler such as a Codex Desktop heartbeat or a Claude Code session `/loop`. Arm Orbit with `orbit --root WORKSPACE chat-wake start --session CHAT_ID --run RUN_ID --host-scheduled --confirm-user-enabled`. The current host must expose exactly one matching `CODEX_THREAD_ID` or `CLAUDE_CODE_SESSION_ID`. A manually tracked reference cannot supply a missing environment variable. Some Claude hosts need a trusted session-start hook to expose the current session ID. If it is missing, report the gap. Never guess from the newest transcript.
3. In the same chat, configure **one** recurring host instruction to run `orbit --root WORKSPACE chat-wake check` every minute, inspect the result and remove that recurring instruction when `enabled` is false or the check fails. Confirm scheduler creation and record its ID. Orbit does not create or delete the host timer itself. A check can advance one approved goal step when progress is available. It never sends another provider turn. Host invocations may still consume usage even when work is unchanged.
4. Verify `orbit --root WORKSPACE chat-wake status` and the first check. Report the state, reason, next decision and final evidence. A host schedule normally has `runner_active: false`. If the host cannot run commands or identify the session, report the limitation. See [local runner requirements and recovery](operations.md#same-chat-scheduling) before choosing a fallback. Never run both schedules for one goal.

For planned work outside a managed goal, substitute `--qa-task FINAL_QA_ID` for `--run RUN_ID`. Select an unfinished planned Test or Review task whose dependencies cover the intended work. The check observes only this set. The coordinator still needs to arrange authorized worker dispatch, review results, record evidence and complete tasks. Orbit ends this watch when all those tasks are complete and their recorded file hashes and claims verify. This checks the recorded evidence. It cannot determine whether an arbitrary report describes passing tests.

## Keep work visible in Sessions

From the project chat run `orbit --root WORKSPACE team --track` to register a reference. Orbit uses CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID when exactly one is set. If your host does not supply it, use `team --track claude=ID` or `team --track codex=ID` with a verified session ID. Repeating the command reuses the reference. It does not import messages or start background polling.

### Start a visible worker from chat

On interactive hosts, start each independent workstream in a fresh, visible top-level chat. Use subagents within those workstream chats. If the current host cannot create or verify a visible session, report the missing capability. Use the managed headless route only on explicit request.

Orbit checks the current host identity against the coordinator tracked in this workspace on every guarded command, including after a turn restart. Use the actual host-provided `CODEX_THREAD_ID` or `CLAUDE_CODE_SESSION_ID`. A recognizable interactive host with a missing, ambiguous, or untracked ID is held. Report the gap and leave the work ready. Do not set either identity variable yourself.

In a verified coordinator, add `--confirm-user-approved-headless` only after the user explicitly authorizes managed headless execution for that command. This applies to `team --approve`, `--auto`, `--start-now`, `--enqueue`, `--queue-resume`, and `backlog start` or `resume`. The flag attests the user's request for this invocation. Existing route, budget and approval checks still apply. Review the whole queue before releasing it. An attached task must be reconciled with its existing native session before any retry.

`team --steer` requires the same flag when it queues a new follow-up. Editing a brief already in the queue retains its existing authorization. Orbit guards its CLI worker routes. The optional [coordinator host hook](coordinator-host-guard.md) covers supported local native spawn calls for a tracked coordinator. Digest-approved goal execution and configured goal wakes use their separate approvals.

1. Track the coordinating chat and record the task, scope and prerequisites. Run `orbit --root WORKSPACE team --visible-plan TASK` with JSON on stdin containing `coordinator` (the Orbit ID from `--track`), `provider` (`codex` or `claude`), the exact `model`, and `brief`. You can set `role`. Codex also requires `host_project`, the ID of the Desktop project for this workspace. The preview returns the exact candidate-only instruction, its digest, and a bootstrap prompt that carries no task content.
2. Get approval for the exact brief, named host and model, and use the approved subscription route with included usage confirmed before opening a session. Creation sends a bootstrap turn, so obtain explicit permission to create the new host session. Keep the task out of the managed queue.
3. **Codex Desktop**. Capture the project's existing thread IDs with the native thread listing. Use Desktop's supported `create_thread` tool for a fresh local top-level thread in that project. Send the preview's `bootstrap` as the creation prompt. Inspect the returned ID with a fresh recents listing and `read_thread` for that exact ID and workspace. If the ID is missing or ambiguous, reconcile the creation before retrying.
4. **Claude Code**. Verify subscription authentication and disabled Usage credits. For a chat-driven launch, create one fresh named background agent from the approved workspace with the exact bootstrap as its prompt.

   ```sh
   claude --bg --name "$WORKER_NAME" --model "$APPROVED_MODEL" --permission-mode plan -- "$BOOTSTRAP" </dev/null
   claude agents --json --cwd "$WORKSPACE"
   ```

   Claude allocates the background agent's UUID. Match the ID returned at launch to its exact entry in `claude agents --json` and use that UUID in Orbit. Redirect stdin from `/dev/null` for programmatic launches. Claude can append the caller's stdin to the bootstrap, which causes Orbit to reject attachment. For an interactive start, run `claude --session-id UUID --model APPROVED_MODEL --permission-mode plan` with a fresh UUID, then enter the exact bootstrap as the first message. Wait for the transcript to persist before attaching in Orbit. Resolve an uncertain launch by inspecting the recorded ID before retrying.
5. Run `orbit --root WORKSPACE team --visible-attach TASK` with the original preview input under `request`, the preview `digest`, the native ID under `reference`, and `confirm_user_approved: true`. Set `observation` to an object with `before` (the pre-creation ID array), `sidebar` (the native recents result), and `detail` (the native exact-thread read result) for Codex. Pass only the thread identity fields needed for verification and omit turns. For Claude set `observation` to `{}`. Orbit checks the UUID and exact bootstrap in the local workspace transcript. Use first-party host results from the coordinator for verification.
6. After attachment succeeds, deliver the preview's `plan.instruction` through the same approved native session. Use the exact-thread delivery tool for Codex. For a Claude background agent, open its conversation with `claude attach UUID` and enter the instruction there. For an interactive worker, use its existing terminal. Use `dispatch-request TASK --claim CLAIM` to recover the binding and `team --status` to inspect `visible_workers`. The Orbit claim records the task assignment. The host establishes whether a turn arrived and completed. Review the resulting candidate before accepting evidence or integrating changes. Obtain separate approval for applying any changes.

### Verify a visible workstream

For an accepted parser specification, stage a build task with the parser scope and a QA task that depends on it. If applying the returned candidate requires a separate checkout operation, make that an integration task after build and point QA at the integrated candidate. Launch independent authorized workstreams when ready. Bind each one to its own approved native session using the procedure above. Keep the candidate, integration and QA verdict under their actual task claims.

When asked to keep watching through final QA, select the unfinished QA task whose dependencies cover the deliverable. Use `chat-wake start --session CHAT_ID --qa-task QA_TASK --host-scheduled --confirm-user-enabled` from the tracked coordinator after the user enables the watch. Prefix it with the installed launcher and `--root WORKSPACE`. Register the single same-thread timer and verify checks using [same-chat continuation](#continue-in-the-same-chat). Keep routing authorized work and reviewing evidence as it arrives. Once the watch reports completion, read the actual QA result against the accepted criteria and remove the timer. Use [operator recovery](operations.md#same-chat-scheduling) for a held or uncertain watch.

### Native acceptance

- **Codex Desktop.** The coordinating thread woke in place, opened a visible worker, verified final QA, and deleted its heartbeat.
- **Claude Code.** A disposable named background worker was created and bound using its allocated UUID, exact transcript bootstrap, and approved preview digest. It received the scoped instruction and returned the expected nonce. In a separate coordinator check, Claude `CronCreate` ran two same-session wake cycles and `CronDelete` removed the schedule.

Sessions shows project tasks, evidence counts, workflows and dedicated worker turns. Select **View worker** on a linked task to inspect a session. A worker returning a candidate leaves the task open for review. Local tasks can have no worker. Host chats outside the project and work that was never recorded are not imported.

To pass work to the next worker, declare the prerequisite on the receiving task. Review the candidate, save the accepted output within the prerequisite's task scope, record it as evidence on the active claim and complete the prerequisite. Orbit adds verified UTF-8 evidence from direct prerequisites to the receiving worker's brief where space permits, using excerpts and file hashes for larger material. It also includes approved project-visible decisions scoped to those tasks when their pinned sources match the accepted evidence and the receiving worker is allowed to read them. Queueing the receiving task in advance still works because Orbit builds this brief at dispatch.

Ask for a status update to see the [session type](native-sessions.md#session-types) alongside the selected model. For example, **Test · selected model MODEL_ID · candidate ready** means a worker returned checks for review. **Orchestrator · model unknown** identifies the tracked coordinating chat when its model is unavailable. **Unclassified** means Orbit has no confirmed type. Check the session state and task evidence separately.
