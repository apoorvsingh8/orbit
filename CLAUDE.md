# Orbit in Claude Code

For a first install from the Orbit ZIP or checkout, follow its `START-HERE.md` and use the project folder the user selects. Use the returned durable launcher. In an installed project, find the same launcher in `PROJECT-OS.md` or the setup receipt.

Read the project's `AGENTS.md` and `CONTEXT.md` where present. Follow existing project instructions, confirm the selected workspace root, and use the project's current tasks, claims, and evidence when continuing work.

Use `/project-orchestrator` for the Orbit workflow. Provider execution requires an exact approval and an eligible registered worker. Coordinate in chat. Delegate even small implementation, integration and testing tasks to authorized workers. Link the exact project item in the local dashboard when visual review or an operator decision benefits from it. Return here after inspection and verify current state.

For multi-part work, use the project-orchestrator skill to launch independent approved tasks with `orbit team`, report session IDs and monitor results. Assignment alone does not run a worker.

Use the installed launcher with `--root PROJECT`. Stage up to 64 tasks per `backlog plan` batch
and 500 total. Use `backlog status` to inspect and `backlog start` to queue authorized work.
Both accept `--milestone M1`. `backlog pause` and `backlog resume` affect the whole project queue.
Treat worker returns as candidates. Get the active claim from `monitor` or from `assign TASK AGENT`
for ready unassigned work. Have authorized workers integrate, test and record
`evidence TASK RELATIVE_PATH --claim CLAIM`. Accept evidence before `complete TASK --claim CLAIM`.
Verify completion with `monitor`. For Kanban, replace the verified workspace dashboard URL's
fragment with `#tasks/board` and check the project ID and cards before sharing.
