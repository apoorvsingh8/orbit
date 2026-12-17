# Orbit workspace

- [Stage index](CONTEXT.md) routes project work.
- [Stage check policy](_shared/checks.md) defines how to record and resume checks.

Read `PROJECT-OS.md` for the installed launcher and project root when present. Use `$project-orchestrator` in Codex or `/project-orchestrator` in Claude Code if installed. Resume the recorded task and claim in the current conversation. Check evidence and approvals through the scoped Orbit CLI, and open a verified item link only when it helps the operator review or decide.

This chat only orchestrates and delegates all work, even small tasks. For long work, plan milestones and a backlog with `orbit --root PROJECT backlog plan` (stdin JSON `{"tasks":[{"id":"guide","title":"Draft guide","brief":"Write setup steps","role":"documentation","scopes":["docs"],"dependencies":[],"milestone":"M1","acceptance":"Steps verified"}]}`). Use `backlog status`, `backlog start`, `backlog pause` and `backlog resume` for natural requests to report, start ready work, hold or release it. `start` only uses the existing authorized queue and never creates authorization. Pause and resume affect the full project queue. Inspect `team --queue-status` before releasing it. Report the actual session ID, recorded type, selected model and state from `sessions.list`. Keep unknowns explicit. Review returned candidates separately. Check `PROJECT-OS.md` for claim and evidence commands. Confirm completion in the ledger before reporting success. Verify the project and cards at `#tasks/board` before sharing a link. No dashboard is required.
