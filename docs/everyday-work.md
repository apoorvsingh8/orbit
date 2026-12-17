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

Ask your coding agent to “split this into independent tasks, run the approved work in parallel and monitor the results.” The installed Codex and Claude Code skills coordinate the work from your current chat. That chat only orchestrates. It takes in changes, queues, starts and steers work, even small changes, and stays free for you. Workers do the implementation, integration and tests. The chat routes, monitors, triages and accepts recorded evidence. On a Mac, open **Sessions** in the local Orbit dashboard to follow each worker. They run as isolated CLI processes. Your desktop chat sidebar can stay unchanged.

Orbit checks pending tasks, completed dependencies, overlapping paths, current assignments and previous worker sessions. It fills available CPU slots with ready, independent tasks within the workspace budget. You can use one approved subscription for multiple workers, or distribute tasks across both. Include only routes you approve. A task assignment on its own never starts a subscription turn.

### Ask which model would handle each task

> Show me the approved models for the parser and its tests, explain each choice and flag anything blocked. Wait to start.

Use `orbit --root PROJECT team --models` on macOS to inspect local CLI catalogs and saved routes without sending a task prompt. Distinguish observed exact IDs, aliases, configured-only models and authorized routes. A catalog entry cannot confirm account access, quota or spending eligibility. If a probe times out or returns only aliases, verify the exact ID separately. At setup, use the observed exact IDs to propose a default and a task-by-task model split, even for a single provider. For example, consider a separate build model if two suitable IDs are verified. Explain the tradeoffs using the user's constraints and available evidence. Avoid guessing quality or spend from model names. Confirm the routes and limits together as part of workspace authorization. Keep existing approved routes until the operator explicitly changes them. See [automatic worker setup](onboarding.md#automatic-workers-from-chat) for exact IDs, `--team-route build@codex=BUILD_ID` overrides and turn limits.

For existing tasks, send up to 64 briefs on stdin to `orbit --root PROJECT team --recommend`, for example `{"tasks":{"api":"Draft parser changes"},"roles":{"api":"build"}}`. Omit roles for inference. Use saved authorization only. Report the role, provider, exact model, reason, selection, skipped work and remaining capacity. This preview starts nothing. Recheck before dispatch because readiness can change.

A role override takes priority. With one approved plan, its default covers every other role. With both defaults, build starts on Codex. Research, design, review, test and documentation start on Claude. Other ready tasks of the same role alternate between defaults within that batch. These defaults express preferences only. If a route fails, report the blocker and review authorization before switching models.

Before dispatch, a task’s role describes the planned work. A session type appears once Orbit has a matching session. Once dispatched, look for **Selected model** on the task's Kanban card or in its details. This is the route recorded for a matching worker session. A missing label means there is no confirmed selection to show. Check the session and task evidence separately to verify execution and completion.

### First use

Use the launcher and workspace from setup. Check the [Claude subscription requirements](claude-code.md) and [native session policy](native-sessions.md). Existing policy and configuration take precedence. For automatic delegation follow [worker setup](onboarding.md#automatic-workers-from-chat). For manual approval of a specific batch in an unconfigured macOS workspace, after explicit opt-in run `orbit --root WORKSPACE team --initialize`. Initialization alone saves no automatic model routes. Include `--claude-credits-off` only when enabling Claude with verified disabled Usage credits. This creates an approved-only workspace budget of 100 dispatches, 2 million estimated tokens, 12,000 wall seconds, 100 policy slots and zero monetary admission. Each turn estimates 20,000 tokens, 120 seconds and one slot. Actual subscription consumption can differ. Review governance limits when exhausted.

### Run and monitor

The agent should use existing task IDs or create scoped tasks with `task add`. From the selected project folder, supply JSON on stdin to `orbit team`. Replace the placeholder with an exact eligible model. Provide enough context for each worker to respond without checkout access.

```json
{
  "routes": {"codex": "EXACT_MODEL_ID"},
  "tasks": {
    "parser": "Propose a Python parser for unsigned decimal integers. Reject whitespace.",
    "tests": "Draft boundary tests for parse_uint(text), which rejects whitespace and negative numbers."
  }
}
```

Review the selected tasks, submitted text, routes and estimates. Within explicit authorization, send the same JSON to `orbit team --approve DIGEST --follow --results`. The launcher registers a separate worker and a single-use grant per task. It reports session IDs and changes on stderr and returns a JSON summary on stdout. Omit `--results` for metadata only. Use the launcher's `link session SESSION_ID` for a specific session.

### Control the team queue

Automatic commands accept **tasks and optional roles only**. Use existing pending task IDs. Orbit reads the exact routes from the selected project's authorization. To preview the selection without launching, run this example after creating `parser` and `tests`.

```sh
batch='{"tasks":{"parser":"Propose a parser for unsigned decimal integers. Reject whitespace.","tests":"Draft boundary tests for parse_uint(text)."},"roles":{"parser":"build","tests":"test"}}'
printf '%s\n' "$batch" | python3 "$orbit_cli" --root "$workspace" team --recommend
python3 "$orbit_cli" --root "$workspace" team --queue-status
```

After reviewing the selection and the whole queue, choose one dispatch mode. Pipe the same `batch` to the chosen command in place of `--recommend`.

| Command | Effect |
| --- | --- |
| `team --start-now` | Queue the batch and wake the project consumer unless paused. Return immediately. |
| `team --enqueue` | Add the batch without starting a consumer. **An already running consumer can pick it up.** For a guaranteed hold, pause first or use `backlog plan` without starting. |
| `team --auto --results` | Run the selected ready work in the foreground and wait for candidates. This bypasses the background queue, so a queue pause does not hold it. |

Use `team --queue-pause` to hold new dispatches. Existing sessions continue. Inspect `team --queue-status` before `team --queue-resume`, which releases the entire project queue. The consumer can exit after ten idle minutes without progress and no active session. Completing a dependency with `orbit complete` wakes waiting work only when the queue is armed, unpaused and authorized.

To steer, send `{"brief":"replacement text"}` on stdin to `team --steer TASK`. A `replaced_queued` response keeps the same position. A `followup_queued` response identifies a separate task that waits for the earlier session. Neither response means a running worker received new instructions. Check the queue and explicitly resume if needed.

After an interruption, check `monitor`, `team --status` and `team --queue-status`. Use `team --watch SESSION_ID OTHER_ID --results` with actual IDs to reconnect. A finished turn may leave its runtime idle. Inspect candidates privately, route authorized integration and checks separately, and record evidence. Reconcile uncertain turns before retrying. See [which process to monitor](operations.md#which-process-to-monitor).

## Backlog and milestones

For long work, ask in plain words: “plan this in milestones”, “add these to the backlog”, “start the ready work”, “what's the status and what needs review?”, “pause”, “resume” or “change the brief for [task]”. No dashboard is required. The chat keeps delegating, even small tasks, and stays free for you.

```sh
printf '%s\n' '{"tasks":[{"id":"api","title":"Add API","brief":"Implement ...","role":"build","scopes":["src/api"],"dependencies":[],"milestone":"M1","acceptance":"tests pass"}]}' \
  | python3 "$orbit_cli" --root "$workspace" backlog plan
python3 "$orbit_cli" --root "$workspace" backlog status
python3 "$orbit_cli" --root "$workspace" backlog start
python3 "$orbit_cli" --root "$workspace" backlog pause
python3 "$orbit_cli" --root "$workspace" backlog resume
```

Run each command separately with the installed launcher and `--root PROJECT`. Planning saves tasks without starting workers.

- Supply `id`, `title` and a self-contained `brief` per task. Add `role`, `scopes`, `dependencies`, `milestone` and `acceptance` as needed. A role omitted during planning is inferred. Keep briefs within 11,500 UTF-8 bytes each and requests within 1,000,000 bytes. Titles, milestones and acceptance text allow 200, 120 and 4,000 characters respectively.
- Plan up to 64 tasks per batch and 500 total. Put prerequisites in the same or an earlier batch or use existing ledger tasks. Identical submissions are safe to retry. A changed definition for an existing ID rejects the batch. Use steering for queued changes. The team queue has a separate 500-entry limit, including retained entries.
- `backlog status` reports ledger counts separately from phases. Inspect `waiting_on`, `scope_conflicts`, `integrity`, `session` and `next` before acting. If an interrupted plan has missing ledger records, retry the original batch. Resolve a changed plan or mismatched ledger before starting.
- Use `backlog status` to inspect progress and `backlog start` to explicitly queue the backlog under existing authorization. Add `--milestone M1` to either command to select one milestone. Check `waiting_outside_selection`, conflicts and deferred tasks. Dependents enter the queue up front and wait for completed prerequisites. Other approved work already in the queue can still run. If separate staged work blocks start, inspect the entire queue before authorizing its release. If workers are disabled, offer setup and wait for authorization.
- `backlog pause` and `backlog resume` control new dispatch across the whole project queue, including other milestones. Pause leaves dispatched sessions intact. Starting while paused preserves the hold. Steer queued work with `team --steer TASK`.
- A finished worker turn returns a candidate for review. Check the task and owner in `monitor`. Reuse its active `claim` or, for a ready unassigned task, take the claim from `assign TASK AGENT` with an eligible registered agent. Assignment alone starts nothing. Route integration and checks to authorized workers.
- Have the worker record the checked workspace file with `evidence TASK RELATIVE_PATH --claim CLAIM`. Review the evidence against acceptance criteria before `complete TASK --claim CLAIM`. Confirm completed status in `monitor` before reporting verified completion. An active queue can then dispatch eligible dependents.
- For a board link, use the dashboard URL verified for this workspace, preserve its project selection and replace the fragment with `#tasks/board`. Check the project ID and expected cards before sharing. Use `link task TASK` for a single item.

## Goals from chat

Tell your agent the outcome you want, for example “add input validation to the signup form and prove it with tests.” The agent reads status, tracks the chat and records scope and approvals, and routes all work, including configuration, to workers. It asks you only for what it cannot infer. That is usually the outcome, the file scope, exact models and limits, and your approvals.

1. **Scope.** The agent drafts a goal with files, acceptance check and quality profile, plus an optional short, non-sensitive title. It shows the draft under **Goals**.
2. **Plan.** It splits the goal into **Tasks** with dependencies and sends independent work to specialist **Sessions**.
3. **Approve.** You approve the exact digest, scope, routes and expiry (24 hours at most). Release review is a separate approval.
4. **Continue.** After you approve and ask for automatic continuation, the agent runs `orbit --root WORKSPACE goal-wake start --background --confirm-user-enabled`. A wake only advances approved, unexpired goals that are ready. It never approves, releases or renews. Check `goal-wake status`.
5. **Pause or stop.** Ask the agent to `goal-wake pause`, `resume` or `stop`, or to pause or cancel one goal.
6. **Failures.** Held, uncertain or expired work lands in **Inbox**. The agent checks events, verifies what happened, then proposes a repair or a new plan. Renewal needs your new approval.
7. **Finish.** Workers run the checks and record evidence. The agent accepts it and shows it under **Results**. It stops the wake when the goals complete.

Team tasks from `team --auto`, `--start-now` and `--enqueue` and approved goal runs are separate. Team workers return candidates only and cannot write to your checkout. A goal run touches only its approved files. Neither lets an agent write arbitrary files or approves itself.

## Keep work visible in Sessions

From the project chat run `orbit --root WORKSPACE team --track` to register a reference. Orbit uses CODEX_THREAD_ID or CLAUDE_CODE_SESSION_ID when exactly one is set. If your host does not supply it, use `team --track claude=ID` or `team --track codex=ID` with a verified session ID. Repeating the command reuses the reference. It does not import messages or start background polling.

Sessions shows project tasks, evidence counts, workflows and dedicated worker turns. Select **View worker** on a linked task to inspect a session. A worker returning a candidate leaves the task open for review. Local tasks can have no worker. Host chats outside the project and work that was never recorded are not imported.

Ask for a status update to see the [session type](native-sessions.md#session-types) alongside the selected model. For example, **Test · selected model MODEL_ID · candidate ready** means a worker returned checks for review. **Orchestrator · model unknown** identifies the tracked coordinating chat when its model is unavailable. **Unclassified** means Orbit has no confirmed type. Check the session state and task evidence separately.
