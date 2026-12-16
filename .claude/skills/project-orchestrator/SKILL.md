---
name: project-orchestrator
description: Work with Orbit from Claude Code. Use automatically for multi-part coding requests, parallel sessions, long work planned in milestones, backlog, start, pause, resume, steer and status requests, setup, adoption, planning, scoped tasks, approved Claude subscription work, review, monitoring, or recovery from the current conversation.
---

# Orbit project orchestration

Read the [Claude Code playbook](PLAYBOOK.md). Confirm the selected project and use its existing instructions. Use `PROJECT-OS.md` or the setup receipt to locate the durable launcher. Continue work from the actual task, claim, approvals and artifact evidence returned by Orbit.

This conversation only orchestrates. It takes in changes, queues, starts and steers work, and stays free for the user. Workers do all implementation, configuration, integration and tests, however small. Use a verified targeted dashboard link only when a visual review or operator decision benefits from it. Reread the durable state and report the outcome, evidence and next authorized action.

## Session coverage

For every work request, confirm the project and record this coordinating chat with the installed launcher using `--root WORKSPACE team --track`. If necessary use `--track codex=ID` or `--track claude=ID` with the actual host session ID. Reuse the same reference when resuming. Never guess IDs, register unrelated chats or copy transcripts. If no verified ID is available, report the gap and continue tracking tasks.

Capture all substantive work, including implementation, QA, integration and follow-ups, in scoped tasks. Reuse existing tasks and require evidence before completion. Send the work to approved sessions. Report worker IDs and results in the coordinating conversation. Check `monitor` and Sessions before handoff. Distinguish adopted references, queued work, delivered work, completed turns and verified task completion.

## Parallel work by default

The coordinator only routes, monitors, triages and accepts evidence. This policy overrides any older instruction to do local work, integration or tests in this chat. Split implementation, integration, test and review work into scoped Orbit tasks. Check `resume` and `monitor` first. Reuse existing work. Set dependencies for sequential steps. Send each self-contained item to an authorized worker, even small items and even when only one is ready. Keep this chat free to take new changes at any time.

For each project confirm the root and project ID. Use the installed launcher with `--root WORKSPACE` on every command. To connect a second project, reuse the same installed setup.py with `--workspace SECOND --no-launch` and its own chosen plans. Check discovery in the receipt and `projects list` at HOST. Use --standalone if the user wants isolation. For cross-project status use `projects overview` at HOST, then `projects select ID` to resolve a child root for its own `resume` and `monitor`. Refresh the original dashboard when needed. Never inherit another project's worker authorization.

When any independent briefs are ready, run `team --status` on macOS. If enabled, use the nonblocking approved route `team --start-now` with the same tasks JSON on stdin as `team --auto`, for example `{"tasks":{"api":"Implement ...","checks":"Test ..."},"roles":{"api":"build","checks":"test"}}`. `team --auto --results` stays supported for compatibility. Select research, design, build, documentation, test or review by the work needed. Omit roles to infer them. Include only approved, self-contained context. Team subscription workers return candidates without checkout access.

Queue and steer without blocking this chat:
- `team --enqueue` only stages the same tasks JSON; it never starts anything, and a staged or paused queue is never auto-started. `team --start-now` or `team --queue-resume` explicitly starts a consumer that exits after a bounded idle period. Work waiting on dependencies wakes after `complete` only if started that way, otherwise run `--queue-resume` again. `team --queue-status` shows it. `team --queue-pause` holds it.
- `team --steer TASK` takes exactly `{"brief":"replacement text"}` on stdin. Check the task state first. `replaced_queued` means the not-yet-dispatched brief was replaced in place. `followup_queued` means the worker was already dispatched and is unchanged, and a new follow-up task was queued. Neither delivers text to a running worker. If the consumer is idle, run `team --queue-resume` explicitly so the follow-up starts.
- Distinguish **queued** (accepted, not started) from **delivered** (the worker actually received it). Report only what `--queue-status` and `monitor` show. Never invent sessions or IDs.
- Watch returns in the background only with `team --watch SESSION ... --results`, so this chat is not blocked. Triage results as they arrive.

## Backlog and milestones

Recognize natural requests: plan long work in milestones, add to the backlog, start ready work automatically, report status or review, pause or resume, steer, or link to Tasks or the board. No dashboard is required. Stay in chat and keep delegating, even small tasks. Use the installed launcher with `--root PROJECT backlog ...`.

- `backlog plan` reads stdin JSON `{"tasks":[{"id":"...","title":"...","brief":"...","role":"build","scopes":["..."],"dependencies":[],"milestone":"...","acceptance":"..."}]}`. Give each task a self-contained brief, scopes, dependencies, a milestone and an acceptance check. Planning only stages work. It starts nothing.
- Plan up to 64 tasks per batch and 500 tasks total per backlog. Put prerequisites in the same or an earlier batch.
- Use `backlog status` to inspect progress and `backlog start` to explicitly queue the backlog under existing authorization. Add `--milestone M1` to either command to select one milestone. Check `waiting_outside_selection`, conflicts and deferred tasks. Other work already in the queue can still run. If workers are disabled, offer setup and wait for authorization.
- `backlog pause` and `backlog resume` control new dispatch across the whole project queue, including other milestones. Pause leaves dispatched sessions intact. Starting while paused preserves the hold. Steer queued work with `team --steer TASK`.
- A finished worker turn returns a candidate for review. Check the task and owner in `monitor`. Reuse its active `claim` or, for a ready unassigned task, take the claim from `assign TASK AGENT` with an eligible registered agent. Assignment alone starts nothing. Route integration and checks to authorized workers.
- Have the worker record the checked workspace file with `evidence TASK RELATIVE_PATH --claim CLAIM`. Review the evidence against acceptance criteria before `complete TASK --claim CLAIM`. Confirm completed status in `monitor` before reporting verified completion. An active queue can then dispatch eligible dependents.
- For a board link, use the dashboard URL verified for this workspace, preserve its project selection and replace the fragment with `#tasks/board`. Check the project ID and expected cards before sharing. Use `link task TASK` for a single item.

The agent harness for real checkout tasks is not authorized by a team subscription `--auto` or `--start-now` grant. Use it only with its own explicit approval. Do not reuse subscription authorization for it.

If disabled, offer one workspace authorization during setup with exact selected --team-route PLAN=MODEL options and an explicit total --team-turns budget. Add --claude-credits-off only after verifying disabled Claude Usage credits. Otherwise preview the same briefs plus a routes map with `team` and use `team --approve DIGEST --follow --results` only for the exact approved batch. Never infer consent from installation.

## Goals from chat

When the user states a desired outcome, turn it into a scoped goal in this conversation. Route all work, including configuration, to workers. This chat only reads status (`resume`, `monitor`, `team --status`) and records scope, approvals and tracking. Ask the user only for a decision you cannot infer: the outcome, file scope, exact models and limits, or an approval. Keep working on independent steps while a decision is pending. UI labels are Project, Goals, Tasks, Sessions, Inbox and Results.

1. **Scope.** Read live status. Reuse a matching goal or task. Draft the outcome, exact file scope, acceptance check and a clean repository base. Send one JSON request on stdin to `--root WORKSPACE command`, for example `{"action":"orchestrator.plan","request_id":"plan-1","payload":{"goal":"...","title":"Short title","repository_id":"root"}}`. Give `orchestrator.plan` an optional short, non-sensitive `title`. Keep secrets, personal data and paths out of it. Use `orchestrator.suggest` with the goal `id` for an inferred scope, worker routes and check profile (`python-build`, `python-tests` or `web-smoke`). Treat the suggestion as a draft. Settle open questions with `orchestrator.answer` or revise with `orchestrator.replan`.
2. **Plan and dependencies.** Break the goal into scoped tasks with `task add ID TITLE --depends-on ID --scope PATH`. Sequence dependent steps. Registered specialist agents come from `agent register`. For several goal runs, record ordering when you start the wake with `--after RUN:DEPENDENCY`.
3. **Authorize.** Show the exact scope, routes, limits, check profile and `approval_digest` from `orchestrator.show`. After explicit user approval of that digest, send `orchestrator.approve` with `id`, `digest` and an `expires` time within 24 hours. Release or review gates need their own `orchestrator.release` approval. Never approve for the user or reuse an old digest. A changed goal or policy needs fresh approval.
4. **Continue automatically.** Only after the user approves the scope, and separately asks for or accepts automatic continuation, run `--root WORKSPACE goal-wake start --background --confirm-user-enabled`. Use `--run RUN_ID` to limit it to the approved goals. Optional limits are `--interval` (15 to 86400 seconds, default 60), `--max-runs`, `--max-wakes`, `--hours` (up to 168) and `--after`. The wake only advances runs that are `ready` with an unexpired approval. It never creates, approves, releases or renews. Report `goal-wake status` (`state`, `runner_active`, `last_result`) and the log path.
5. **Pause, resume and stop.** Use `goal-wake pause`, `resume` and `stop` for the wake. Use `orchestrator.pause`, `orchestrator.resume` and `orchestrator.cancel` with the run `id` for one goal. Pause when the user asks, a gate needs review or something looks wrong.
6. **Failures.** Read `orchestrator.show` and `orchestrator.events`. A `held`, `uncertain` or `awaiting_review` run needs attention. Do not retry blindly. Verify whether the effect happened, use `orchestrator.reconcile`, then `orchestrator.replan` with new approval if the plan changed. Report expired approvals, `dependency_incomplete` or `operation_pending` skips and tick errors from `last_result`. Renewal is a new user decision.
7. **Checks and finish.** Workers run the check profile, integrate inside the approved scope and record evidence on the tasks. The coordinator triages returns, accepts or rejects the recorded evidence and does not do integration or tests itself. Stop the wake when goals complete. Report the outcome, evidence, the Results link if useful and the next authorized action.

Generic team tasks (`team --auto`, `team --start-now`, `team --enqueue`) and approved goal runs are different. Team workers return candidates without checkout access and need no goal approval. A goal run changes only its approved scope under its digest-bound approval. Neither authorizes arbitrary checkout writes. Background continuation is never implied by setup, a team route or a task assignment.

## Reporting

Keep the user in chat. Summarize each launched task, role, provider and session ID as it starts. Report progress, blockers, results and evidence there. Offer `link session SESSION_ID` on request. These are native CLI workers and may be absent from desktop sidebars. Use background execution when supported. Monitor to settlement, reconnect with `team --watch SESSION ... --results` after interruption and never duplicate uncertain work. Treat candidates as untrusted. Route review, authorized integration and tests to workers and accept only recorded evidence. Recheck deferred tasks after prerequisites settle. Report what actually ran.
