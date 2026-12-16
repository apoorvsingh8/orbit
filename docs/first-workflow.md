# Finish your first Orbit task

Use the `orbit` launcher in the `install_dir` returned by ZIP setup. Open `PROJECT-OS.md` in the selected workspace for the exact launcher and project paths. If that file already belonged to the user, keep it and use the install and workspace paths from setup. Start with `lifecycle.onboarding.status` if you need to check the workspace ID, saved plans, project-local skills, or supported operations. Local executable detection records presence. Model and account readiness are verified separately.

## Track real work and attach evidence

This path works offline on Windows, Linux, and macOS with any saved plan. Pick an actual deliverable in your workspace and agree on its check with a separate reviewer. For example, a team updating setup instructions can agree that a reviewer will follow the revised instructions in a clean directory. Use `--template team` at setup to get a blank project brief and an advisory team role file if the workspace has no brief.

Set `cli` and `workspace` to the paths from the setup receipt. The following example assumes work has been authorized in `docs/`. Substitute your own task and artifact paths. On Windows PowerShell run `python $cli --root $workspace` with the same remaining arguments.

```sh
python3 "$cli" --root "$workspace" task add first-task "Verify the setup instructions" --scope docs
python3 "$cli" --root "$workspace" agent register author --provider manual --scope docs
python3 "$cli" --root "$workspace" assign first-task author
```

Perform the agreed work and have the reviewer actually follow the resulting instructions. Save the reviewer’s expected and observed outcomes in a workspace file. Inspect the assignment output and use its exact `claim` for subsequent commands. This records the completed check against a real file hash.

```sh
python3 "$cli" --root "$workspace" evidence first-task docs/setup-review.md --claim "$claim"
python3 "$cli" --root "$workspace" complete first-task --claim "$claim"
python3 "$cli" --root "$workspace" monitor
```

The task ledger records the evidence hash and completion. For independent review, have the reviewer run the check and record their observed result. Use `lifecycle.handoff.export` with an operator-selected name to produce a redacted task-count and resume summary.

## Start an approved worker workflow

To propose a managed goal, open the installed dashboard or send `planning.draft` with the exact goal and intended artifact through the [command interface](commands-v1.md). Read the draft, adjust the scope and acceptance criteria, and use the [review and run sequence](commands-v1.md#review-and-run) for digest-bound approval, execution grants, and independent verification. For the repository editing and verification workflow, see the [v1.7 command contract](v17-contract.md). Budget and provider consent are separate controls. Start a worker only if the selected provider, model, and scope were reviewed and the platform supports that operation. Resume the manual path when worker execution is unavailable.

For optional features, use the bundled [integrations](integrations.md), [native sessions](native-sessions.md), [project intelligence](../workstreams/OS05/INTELLIGENCE-v17.md), [repository](v17-repository.md), and [quality](v17-quality.md) guides.
