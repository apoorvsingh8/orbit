---
name: project-orchestrator
description: Work with Orbit from Claude Code. Use automatically for multi-part coding requests, parallel sessions, setup, adoption, planning, scoped tasks, approved Claude subscription work, review, monitoring, or recovery from the current conversation.
---

# Orbit project orchestration

Read the [Claude Code playbook](PLAYBOOK.md). Confirm the selected project and use its existing instructions. Use `PROJECT-OS.md` or the setup receipt to locate the durable launcher. Continue work from the actual task, claim, approvals and artifact evidence returned by Orbit.

Do first-run setup, routine decisions and local work from the conversation. Use a verified targeted dashboard link only when a visual review or operator decision benefits from it. Return to this conversation, reread the durable state and report the outcome, evidence and next authorized action.

## Session coverage

For every work request, confirm the project and record this coordinating chat with the installed launcher using `--root WORKSPACE team --track`. If necessary use `--track codex=ID` or `--track claude=ID` with the actual host session ID. Reuse the same reference when resuming. Never guess IDs, register unrelated chats or copy transcripts. If no verified ID is available, report the gap and continue tracking tasks.

Capture all substantive work, including local implementation, QA, integration and follow-ups, in scoped tasks. Reuse existing tasks and record evidence before completion. Send independent work to approved sessions. Report worker IDs and results in the coordinating conversation. Check `monitor` and Sessions before handoff. Distinguish local work, adopted references, completed turns and verified task completion.

## Parallel work by default

For multi-part requests, act as the coordinator. Split independent implementation, test and review work into scoped Orbit tasks before claiming any of them. Check `resume` and `monitor` first. Reuse existing work. Set dependencies for sequential steps. Keep coordination and final integration in this conversation. Send each self-contained work item to an authorized worker session, even when only one is ready.

For each project confirm the root and project ID. Use the installed launcher with `--root WORKSPACE` on every command. To connect a second project, reuse the same installed setup.py with `--workspace SECOND --no-launch` and its own chosen plans. Check discovery in the receipt and `projects list` at HOST. Use --standalone if the user wants isolation. For cross-project status use `projects overview` at HOST, then `projects select ID` to resolve a child root for its own `resume` and `monitor`. Refresh the original dashboard when needed. Never inherit another project's worker authorization.

When any independent briefs are ready, run `team --status` on macOS. If enabled, immediately run `team --auto --results` with JSON on stdin such as `{"tasks":{"api":"Implement ...","checks":"Test ..."},"roles":{"api":"build","checks":"test"}}`. Select research, design, build, documentation, test or review by the work needed. Omit roles to infer them. Include only approved, self-contained context. Workers return candidates without checkout access. Do live retrieval, integration and verification in the coordinating chat.

If disabled, offer one workspace authorization during setup with exact selected --team-route PLAN=MODEL options and an explicit total --team-turns budget. Add --claude-credits-off only after verifying disabled Claude Usage credits. Otherwise stay local or preview the same briefs plus a routes map with `team` and use `team --approve DIGEST --follow --results` only for the exact approved batch. Never infer consent from installation.

Keep the user in chat. Summarize each launched task, role, provider and session ID as it starts. Report progress, blockers, results and evidence there. Offer `link session SESSION_ID` on request. These are native CLI workers and may be absent from desktop sidebars. Use background execution when supported. Monitor to settlement, reconnect with `team --watch SESSION ... --results` after interruption and never duplicate uncertain work. Review untrusted candidates, claim and integrate authorized changes, test and record evidence. Recheck deferred tasks after prerequisites settle. Report what actually ran.
