# Your first ten minutes with Orbit

Start in the coding-agent session you already have open for your project. Use Python 3.10 or newer. Orbit keeps the toolkit installation and project workspace at separate paths.

## Minutes 0–3 · Add Orbit to an existing project

Give the agent your Orbit ZIP or the [public repository](https://github.com/apoorvsingh8/orbit). Paste this with your own path.

> Set up Orbit for the project I already have open at [path]. Read START-HERE.md from the ZIP I provide or the public repository. Ask which coding tools I use. Preserve my project files, existing Orbit records, and local agent instructions. Open the workspace dashboard and show me the workspace ID and how to reopen it. Keep this to setup.

Choose `codex`, `claude`, `local`, `manual`, or `none`. You can select multiple tools. Use `none` by itself for manual tracking. A preferred worker is an optional suggestion. See [setup choices and platform notes](onboarding.md).

If you are setting up by hand, run from the extracted toolkit. Omit `--plans` when reopening an existing workspace whose preferences should stay as saved.

```sh
python3 setup.py --workspace "/absolute/path/to/my-project" --plans codex,claude
```

On Windows, use `python` and run the foreground dashboard command printed by setup. On a successful managed setup, open the reported `dashboard.url`. Save the `workspace`, `install_dir`, and `project.project_id` from the result. The setup process adds Orbit state and may add missing workspace-local guidance. Provider sign-in and execution are separate steps.

## Minutes 3–6 · Give the agent a useful, bounded task

> Read this project's Orbit workspace and existing instructions. Pick one unfinished task or propose a small next task. Show me its scope, what success looks like, and where the evidence will go. Pause for a decision before running a managed worker or making the proposed change.

Open **Workspace** to see tasks, workflows, sessions, and decisions for the selected project. Check the project name before acting. If the dashboard is empty, have the agent record the agreed task and its scope. Use **Tasks** to inspect its assignment and evidence, **Kanban** to follow dependencies and **Sessions** for worker status. See the [dashboard map](v18-workspace.md#dashboard-map). Start with [everyday prompts and examples](everyday-work.md).

## Minutes 6–10 · Review the next action and save a handoff

Read the task or proposed plan and check the exact files or outputs, worker and model if applicable, limits, and acceptance checks. Approve only the reviewed revision. For managed execution Orbit checks a separate scoped grant and sufficient budget. After a run, review its verification before treating an artifact as ready. If the outcome is uncertain, review the receipt before starting a retry.

> Summarize this workspace's next decision, the result we already verified, and the evidence I can reopen. Include the exact task or workflow ID and a dashboard link if Orbit supplies one.

[Approval and verification walkthrough](first-workflow.md#review-a-managed-plan) · [Handoffs and item links](everyday-work.md#handoff-and-links) · [Safety and privacy](privacy-and-limits.md)

## Reproduce the basics in a disposable workspace

Use these commands from the extracted toolkit in a POSIX shell. They install into a new temporary directory, create and complete one locally authored task, and save an evidence file. Keep the same shell open. No provider is needed.

```sh
orbit_demo="$(mktemp -d)"
workspace="$orbit_demo/project"
install_dir="$orbit_demo/toolkit"
python3 setup.py --workspace "$workspace" --install-dir "$install_dir" \
  --project-id quickstart-demo --plans none --no-launch --no-browser

orbit_cli="$install_dir/orbit"
python3 "$orbit_cli" --root "$workspace" task add draft "Write the project brief"
python3 "$orbit_cli" --root "$workspace" agent register local-author --provider manual
claim="$(python3 "$orbit_cli" --root "$workspace" assign draft local-author |
  python3 -c 'import json, sys; print(json.load(sys.stdin)["claim"])')"
printf '# Project brief\n\nA small local example.\n' > "$workspace/brief.md"
python3 "$orbit_cli" --root "$workspace" evidence draft brief.md --claim "$claim"
python3 "$orbit_cli" --root "$workspace" complete draft --claim "$claim"
python3 "$orbit_cli" --root "$workspace" monitor
```

The monitor shows `draft` completed, with the artifact digest in `resume`. To try planning without launching workers, use the same shell.

```sh
printf '%s\n' '{"tasks":[{"id":"review","title":"Review brief","brief":"Check the brief against the agreed scope.","dependencies":["draft"],"milestone":"M1","role":"review","acceptance":"A reviewer records a verdict."}]}' \
  | python3 "$orbit_cli" --root "$workspace" backlog plan
python3 "$orbit_cli" --root "$workspace" backlog status --milestone M1
```

On macOS or Linux, open the dashboard below. Visit **Kanban** to compare the completed draft with the ready review. This example uses `--plans none`, so no subscription worker is enabled.

```sh
python3 "$install_dir/setup.py" dashboard open --workspace "$workspace" --port 0 --no-browser
```

When you finish inspecting it, stop that dashboard.

```sh
python3 "$install_dir/setup.py" dashboard stop --workspace "$workspace"
```

For Windows use the [foreground instructions](../workstreams/OS02/PORTABILITY.md). For a complete scripted mission with a failed check, an authorized repair and dependent output, run [the offline inventory example](first-workflow.md#try-a-full-offline-run).

## Run the full mission offline

From the extracted toolkit run `python3 -B examples/offline_mission.py`. The demonstration uses a scripted provider in a temporary workspace and verifies the digests of both published artifacts. Use `--provider claude` for the scripted Claude adapter path or `--keep` to inspect the temporary records. See [the full workflow guide](first-workflow.md#try-a-full-offline-run).
