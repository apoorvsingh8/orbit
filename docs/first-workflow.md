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

## Review a managed plan

Use your existing coding-agent conversation to propose a goal. Give the agent the intended deliverable, allowed paths, acceptance checks, and a stopping point before execution. Open the resulting plan in the dashboard when you need to inspect its scope or give a decision.

```mermaid
flowchart LR
    A[Describe the goal] --> B[Review the exact plan]
    B --> C[Approve plan and scoped execution separately]
    C --> D[Authorized worker stages a candidate]
    D --> E[Verify evidence and resume in chat]
```

The following rehearsal uses the same shell and disposable workspace as the [quickstart](quickstart.md#reproduce-the-basics-in-a-disposable-workspace). It drafts a plan with the offline fixture route. The CLI prints the exact digest to review. Each command response has an `ok` field and a `result` or `error`. If a request fails, inspect the error before sending another mutation.

```sh
orbit_command() { python3 "$orbit_cli" --root "$workspace" command; }
draft="$(printf '%s\n' '{"action":"planning.draft","request_id":"draft-rehearsal","payload":{"id":"rehearsal-plan","goal":"Write a Markdown report at reports/sample.md counting two fictional inventory items.","artifact":"reports/sample.md","provider":"fixture"}}' | orbit_command)"
printf '%s\n' "$draft" | python3 -m json.tool
```

Read the plan before running the next block. Confirm its artifact path, fixture route, and checks. The command below approves the exact returned digest for 15 minutes. It records a plan decision and leaves the execution grant unset.

```sh
digest="$(printf '%s\n' "$draft" | python3 -c 'import json,sys; print(json.load(sys.stdin)["result"]["digest"])')"
expires="$(python3 -c 'from datetime import datetime,timedelta,timezone; print((datetime.now(timezone.utc)+timedelta(minutes=15)).isoformat(timespec="seconds").replace("+00:00","Z"))')"
printf '{"action":"planning.approve","request_id":"approve-rehearsal","payload":{"id":"rehearsal-plan","digest":"%s","expires":"%s"}}\n' \
  "$digest" "$expires" | orbit_command
printf '%s\n' '{"action":"planning.show","request_id":"show-rehearsal","payload":{"id":"rehearsal-plan"}}' \
  | orbit_command
```

The plan record now contains the approved digest and expiry. No worker ran. To use a real provider, follow the [grant, execution, and verification sequence](commands-v1.md#review-and-run) and the [coding-agent guide](coding-agents.md). A revised goal, worker route, or artifact scope needs its own review. For guarded repository edits and independent tests, see [repository operations](v17-repository.md) and [quality checks](v17-quality.md).

## Try a full offline run

From the extracted toolkit, run `python3 -B examples/offline_mission.py`. Use `--provider claude` to exercise a scripted Claude route; the default uses a scripted Codex route. The sample first fails a check, repairs the candidate within its approval, and verifies the dependent brief. It needs no provider account. Pass `--keep` to retain the disposable trace and published artifacts.

For optional features, use the bundled [integrations](integrations.md), [native sessions](native-sessions.md), [project intelligence](../workstreams/OS05/INTELLIGENCE-v17.md), [repository](v17-repository.md), and [quality](v17-quality.md) guides.
