# Working on Orbit

When a user gives you this ZIP or checkout to set up Orbit, begin with [START-HERE.md](START-HERE.md) and use the selected project folder. Return the stable launcher and workspace identity in the conversation. Resume installed work with the project-local `$project-orchestrator` skill in Codex or `/project-orchestrator` in Claude Code. Coordinate in chat, delegate even small implementation and test tasks to approved workers and use an exact Orbit link when visual review or a user decision needs it.

Read [CONTEXT.md](CONTEXT.md) for the code layout and test entry points. Keep the checkout usable with Python 3.10 or later and the standard library.

Use disposable workspaces and synthetic IDs, prompts, and provider receipts for tests. Keep local workspace state, host observations, credentials and private outputs out of repository commits. The regular test suite runs without an installed Codex CLI, a remote repository, or a background service. Tests that need an external process or a persistent monitor must use explicit opt-in and an isolated fixture.

Treat saved project and service records as versioned interfaces. Update the relevant operator documentation when changing commands, event formats, approval, execution, or monitor behavior.

For multi-part work, use the project-orchestrator skill to launch independent approved tasks with `orbit team`, report session IDs and monitor results. Assignment alone does not run a worker.
