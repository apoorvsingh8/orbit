# Work through the coding-agent conversation

## First use and resume

- Use the project root selected by the user. An Orbit ZIP or checkout is the toolkit, and the project is a separate directory. Ask for the root only when the active project and the request do not identify it. Read that project's instructions before making changes.
- From an extracted toolkit or checkout, read its `START-HERE.md` and run `setup.py --help`. Provision the selected project using the existing setup command, `--workspace`, and the host plans the user chose. Use `--no-launch --no-browser` for a conversation-only first run. Report `project.project_id`, the durable launcher, skill status, and any preserved collisions from the setup receipt. Preserve existing files and project identity. A collision or a deliberately customized skill is a decision to review, not permission to replace it.
- On subsequent runs use the installed path from `PROJECT-OS.md` or a known setup receipt. Use the PATH alias only after establishing that it belongs to this Orbit installation. On Windows run the reported Python launcher with `python`; use `python3` where an executable path is unavailable on POSIX.
- Read `lifecycle.onboarding.status {}` for verified project identity and the selected tools. `workspace.list {}` and `workspace.show {id}` expose durable thread summaries. `resume` reads recorded tasks and claims, and `monitor` reports project progress and pending decisions. Check the current request against existing IDs and artifacts instead of issuing a second plan or claim.
- Treat tool presence, a preferred plan, and host activity as observations. Worker account eligibility, model selection, execution authority, and verification require their own evidence.

## Send an Orbit command

Run one envelope through the trusted launcher with the workspace bound explicitly. Use a fresh request ID for a new mutation and the same envelope for an intentional replay when the response was lost.

```sh
"$orbit_cli" --root "$workspace" command <<'JSON'
{"request_id":"read-orbit-status","action":"lifecycle.onboarding.status","payload":{}}
JSON
```

The response contains `ok`, `project_id` when scoped, and either `result` or an `error`. Verify the returned project matches the intended workspace. After a timeout or uncertain effect, inspect the exact command receipt or source record before any new mutating request. Use `console.receipt {id:REQUEST_ID}` for a known request ID and consult the domain record for the actual result. Never widen the project selector to get an otherwise unavailable item.

## Decide what the user is authorizing

| User intent | Action and next gate |
| --- | --- |
| Assess or plan | Read existing tasks and evidence. Draft a project workflow with `orchestrator.plan {goal,repository_id:"root"}` for repository work, or use `planning.draft {goal,artifact}` when the requested output and supported checks fit that workflow. A draft can request clarification. |
| Plan a backlog | Use `backlog plan` with tasks, scopes, dependencies and checks. Read `backlog status`. Start only the agreed selection under existing permission. |
| Coordinate in the current conversation | Reuse scoped tasks and claims. Route implementation and checks to authorized workers. Track the verified coordinating reference with `team --track`. |
| Choose or monitor workers | Compare `team --models` with `team --status`. Use `team --recommend` on existing tasks before dispatch, then check `team --queue-status` and `sessions.list`. Report recorded session type, selected model, ID and outcome separately. |
| Delegate or dispatch | Read the relevant provider playbook. For a reviewed repository workflow, inspect `orchestrator.show {id}` and its exact `approval_digest` before `orchestrator.start {id,digest,expires}`. Use `orchestrator.tick {id}` for a bounded authorized advance and check status before advancing again. Existing planning, mission, queue and native-session flows retain their own approval and grant requirements. |
| Review | Inspect the actual source or artifact and the current verification receipt. Prefer an independent reviewer for release acceptance. A session status or worker statement cannot verify the requested result. |
| Monitor or resume | Reopen by durable project and item ID. Summarize eligible work, open decisions, and evidence from current records. Set background monitoring or execution only under the corresponding explicit authority. |
| Recover | Inspect the exact reservation, claim, last observation and durable output; keep uncertain dispatches held for reconciliation. For a stale claim, verify the original writer is quiescent before an approved claim transfer. Keep still-valid evidence. |

## Record work and resume

For manual tasks, run `task add TASK TITLE --scope PATH`, `agent register WORKER --provider manual --scope PATH` when needed, and `assign TASK WORKER` within the selected project. For a managed worker, verify its native provider and required capability first. A task’s write scope and a worker’s registration provide no provider grant. Use `evidence TASK PATH --claim CLAIM` after actually checking the workspace-relative file, then `complete TASK --claim CLAIM` only when its acceptance conditions are met.

Leave a durable next action with the workspace, item ID, actual checks, evidence path or digest, and the decision required if any. Keep temporary observations and private outputs local. A restart starts from those records.

## Use links as optional navigation

Ask Orbit for the link to the exact item. Use `--no-start` during routine conversation work. If a dashboard view is needed and the user authorizes starting its local service, omit that flag. Orbit verifies the project, item, and managed loopback instance.

```sh
"$orbit_cli" --root "$workspace" link task TASK_ID --no-start --json
"$orbit_cli" --root "$workspace" link deliverable JOB_ID --parent PLAN_ID --no-start --json
```

Use the returned `markdown` for a verified link matching the intended `project_id`. For scope changes use only an explicitly enrolled `--project` selected by the user. For a grant use `link approval GRANT_ID`, and use `link decision QUESTION_ID --parent WORKFLOW_ID` for a workflow decision. The returned link grants navigation only. If Orbit cannot validate a link, continue with the scoped CLI. After a review or edit in the browser, return to this conversation and reread the durable item before acting.

If the operator chooses the visual setup walkthrough, use `setup.py --guided --workspace PATH` according to the installed help. The optional guided view saves a draft and reports when a further approval is needed.

Finish the turn with the observed result, concise evidence or unresolved gate, and one concrete next action when work remains. Include an exact command or labeled link only if it helps the user act.
