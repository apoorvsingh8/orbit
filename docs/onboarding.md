# Set up Orbit in your existing project

Give your coding agent `Orbit-v1.9.zip` or the [public repository](https://github.com/apoorvsingh8/orbit) and paste the [setup prompt](../START-HERE.md).

The agent inspects the archive and extracts it into a fresh folder separate from your project. If the agent needs an extracted copy, give it both that folder and your actual project path. Use Python 3.10 or later. Windows uses a local NTFS install and a foreground dashboard. [Windows foreground instructions](../workstreams/OS02/PORTABILITY.md)

## Choose the workspace and coding tools

The extracted toolkit folder contains `START-HERE.md`, `setup.py`, and `project_os/`. Run setup there. The workspace is the project folder where your work, tasks, and evidence belong. It can be an existing source repository, an initialized Orbit workspace, or a new directory. The installer adopts existing work without replacing project files. If the workspace is already initialized, setup keeps its project ID and ledger. An existing worktree or repository should remain at its current path. Setup may add workspace-local agent guidance for selected tools. If existing files prevent that, follow the manual directions in the setup report.

An agent working from another folder should find the extracted toolkit before running commands. It can suggest the current project root if it recognizes one from the user's context or project markers. Ask for the exact path when more than one folder is plausible. Use a separate workspace if the current folder contains the extracted toolkit itself.

Select all coding tools or plans you already use.

| Selection | CLI ID | What to expect |
| --- | --- | --- |
| Codex | `codex` | Local Codex workflow. Approved subscription execution needs a compatible installed CLI, the supported first-party account route, and an exact model. |
| Claude Code | `claude` | Local Claude Code workflow. Approved subscription execution needs a compatible installed CLI, supported first-party Pro or Max authentication, and the workspace confirmation for disabled Usage credits. |
| Local Ollama or LM Studio | `local` | Local model workflow. Choose the actual server and exact installed model when preparing an execution request. |
| Other assistant or manual | `manual` | Follow the project instructions through your existing assistant or record assignments and evidence manually. |
| None | `none` | Use the Web UI and manual project tracking. This choice is exclusive. |

Select `local` once if you use both local servers. The optional `--preferred-worker` is one selected plan ID other than `none`. It suggests a starting choice and carries no execution authority. Omit it if you have no preference. Missing provider tools are reported as availability information. Setup can still finish and open the dashboard. See [Claude Code setup](claude-code.md) and [provider operations](operations.md#approve-work-and-recover-safely) for later execution prerequisites.

## Install, verify, and open

From the extracted toolkit, use the exact project path. This example selects Codex and Claude Code and suggests Codex first.

```sh
python3 setup.py --workspace "/absolute/project folder" --plans codex,claude --preferred-worker codex
```

For a dashboard-only install, use `--plans none`. If you need the installer to report the URL without opening a browser, add `--no-browser`. Use `--no-launch` to install and prepare the workspace without starting the Web UI.

Pass `--template general`, `--template software`, `--template research`, or `--template team` for a starter brief. The `team` template adds an advisory role file for ownership, implementation, and independent review. Existing workspace files are preserved. See [team templates](../workstreams/OS02/LIFECYCLE.md#team-and-project-templates) for creating and reusing your own.

The default per-user install is `$HOME/.local/share/project-os`. It has its own copy of the toolkit and launcher, so reopening does not depend on the ZIP or its extracted folder. No administrator access is needed. Use `--install-dir` if you intentionally want a separate installation and retain that exact path for reopen commands. Use `--project-id` only when you need to name a new workspace explicitly. An ID that conflicts with an existing workspace is rejected. Project files and runtime data remain under the selected workspace.

Setup prints JSON with `workspace`, `install_dir`, `project.project_id`, and the dashboard result. When the dashboard is running, open `dashboard.url` and confirm the page identifies the correct project. When `dashboard.browser_opened` is true, use the browser tab already opened by setup. If the field is false or omitted, use the reported URL. Use the URL the installer returns for that dashboard session. The installer prefers 8765 by default and can select an available loopback port. In the Web UI, review the plan list and suggested worker in settings. Use **Save** to persist preferences for the current workspace, or **Skip for now** to leave them unchanged. For an enrolled project's settings, open that workspace directly. A dashboard started with the standalone `./orbit dashboard` command displays settings read-only.

The dashboard's workspace settings save preferences only. To execute a queued review or mission, separately configure the provider, worker grant, workspace budgets and exact approved request. Dispatch requires explicit execute mode. Setup does not sign into an account, download models, install a background monitor, or substitute another provider. [Missions](missions.md) · [Operations](operations.md)

Follow the [first workflow](first-workflow.md) to assign a real task and record independent evidence with the installed launcher. Open **Goals** to draft a managed goal from the browser and follow the [command guide](commands-v1.md) for separate approval, scoped grants and verification.

## Guided setup

Use `--guided` to open the optional onboarding walkthrough in the selected workspace. The walkthrough confirms the project, tool choices and local checks, then offers a first goal. Finish records your preferences and at most one local draft. You can go back or skip and continue with your agent. Account sign-in, approving a plan, and dispatch are separate actions. An existing workspace opens normally on repeat setup unless you request the guide.

```sh
python3 setup.py --workspace "/absolute/path/to/project" --guided --no-browser
python3 "$install_dir/setup.py" dashboard open --workspace "$workspace" --guided --no-browser
```

Use the appropriate command for initial setup or for a toolkit you already installed. With `--no-browser`, use `onboarding.url` from the response when a dashboard is listening. With `--no-launch`, ask the agent to stay in the conversation and use the CLI. On Windows start the foreground dashboard from the terminal, then append `#onboarding` to the reported loopback URL. When you finish or skip the guide, return to the same agent conversation and ask it to re-read your selected workspace. An agent can inspect the guide checkpoint without changing it.

```sh
printf '%s\n' '{"action":"lifecycle.guide.status","request_id":"inspect-setup","payload":{}}' |
  python3 "$install_dir/orbit" --root "$workspace" command
```

## Reopen, check, or stop the Web UI

Set `workspace` to the same project path you used for setup. For a custom installation, set `installer` to that installation's `setup.py`.

```sh
workspace="/absolute/project folder"
installer="$HOME/.local/share/project-os/setup.py"
python3 "$installer" dashboard open --workspace "$workspace"
python3 "$installer" dashboard status --workspace "$workspace"
python3 "$installer" dashboard stop --workspace "$workspace"
```

Use `open` to start or reopen the installed dashboard, `status` to find its current URL, and `stop` when you want to end that dashboard process. These commands address the installer-managed Web UI for that workspace. They are separate from the monitor service, which has its own commands. Add `--no-browser` to `dashboard open` when you want to open the printed URL yourself. On a machine without a local browser, preview the loopback URL through your agent if supported. Keep it on loopback.

## Use the saved worker preferences

Ask your coding agent to read the workspace's `PROJECT-OS.md` and then read the current choices from the installed launcher.

```sh
python3 "$HOME/.local/share/project-os/setup.py" plans --workspace "/absolute/project folder"
```

Use the saved primary suggestion when planning implementation. Use the distinct reviewer suggestion for independent review when available. Check the selected tool, account, and model before assigning work. If the suggested primary is unavailable, ask the operator how to proceed. The suggestion carries no dispatch approval. Follow the same approval process for the reviewer if the review needs a managed model call.

After you save additional plans in the dashboard, run setup again with the same workspace and install paths to install the newly selected project-local skills.

## Test with the browser or iOS Simulator

Use the [browser testing guide](browser-testing.md) or [iOS Simulator testing guide](ios-simulator-testing.md) with Codex or Claude Code. Both guides include a prompt to copy, steps for using the tools already available on your machine, and an evidence checklist. Once the ZIP extraction is gone, locate the same guides inside `releases/<current>/docs/` under the durable `install_dir`. The `current` file in `install_dir` contains the active release directory name.

## Repeat setup or update safely

For an explicit update, verify the intended Orbit ZIP and keep both the archive and its extracted copy. Set the shell variables to the extracted toolkit, existing installation, intact archive, and reviewed SHA-256. Use the **extracted Orbit** setup script for the first switch from a pre-Orbit version. [Upgrade compatibility and path examples](compatibility.md)

```sh
python3 "$orbit_extract/setup.py" installation update \
  --install-dir "$existing_install" --archive "$orbit_zip" --sha256 "$reviewed_sha256"
```

For repeat setup on an existing Orbit release, keep the original installation and workspace paths. Omit `--plans` and `--preferred-worker` to preserve saved preferences. Repeat setup keeps the active toolkit release selected.

For local updates, place a trusted build's ZIP and `release.json` in a chosen folder. Confirm the archive SHA-256 through a trusted channel. Use the installed setup command to opt in and check the source.

```sh
setup="$HOME/.local/share/project-os/setup.py"
python3 "$setup" installation source --directory "/absolute/path/to/release folder"
python3 "$setup" installation check
```

Ask the user to review the returned candidate and exact archive hash before running the update. Use the installed setup path for their installation.

```sh
python3 "$setup" installation update --sha256 REVIEWED_ARCHIVE_SHA256
```

Keep the previous release identifier printed by update. Stop and reopen the dashboard when ready to use the new runtime. If you need to revert, run `installation rollback --release PREVIOUS_RELEASE_SHA256` through the same setup script and reopen the dashboard again. Checks during setup and dashboard open/status report availability in JSON. The user decides when to select a release. If an older installed setup script lacks these commands, run the trusted newer extracted setup script with `--install-dir` pointing to the existing installation. [Release preparation and verification](../workstreams/OS02/LIFECYCLE.md)

To let setup or `dashboard open` apply one approved archive automatically, run `installation auto --sha256 REVIEWED_ARCHIVE_SHA256` after configuring the local release source. The approval is bound to the active release. Setup reports `automatic_update` as `waiting`, `held`, `selected`, or `rolled_back` when applicable. A failed verification holds the existing release. If a managed dashboard fails to start during automatic selection, setup restores the verified previous release and tries to reopen it. A foreground start or `--no-launch` setup can be rolled back explicitly. `installation auto --disable`, changing the release folder, or rollback cancels the pending approval. This mode reads only the chosen local release folder.

## If setup needs attention

| Symptom | Recovery |
| --- | --- |
| `python3` is missing or older than 3.10 | Install and select a supported Python interpreter, then rerun the same command. |
| The agent opened the project instead of the ZIP | Keep the project as `--workspace` and run `setup.py` from the extracted toolkit. |
| Workspace or install path is rejected | Confirm the exact paths, workspace ownership, and write access. Choose a separate writable installation directory when necessary. |
| The browser did not open | Run `dashboard status` and paste its loopback URL into a browser on the same machine. If stopped, use `dashboard open`. |
| A selected tool is unavailable | Continue with the Web UI. Install or configure that tool separately only if you later want its execution route. |
| The dashboard shows the wrong project | Compare its project identity with the setup JSON and run `dashboard open` with the correct canonical workspace path. |
| You want to test setup without touching your normal install | Use a disposable workspace and a distinct `--install-dir`, add `--port 0 --no-browser`, and stop that dashboard when finished. |

See [troubleshooting](troubleshooting.md) for approval, agent, and verification issues.

## Remove the toolkit and keep your project

1. Record each workspace path and the specific `install_dir` you want to remove. If needed, create a private [workspace backup](../workstreams/OS02/LIFECYCLE.md#workspace-commands) and keep it outside the toolkit directory.
2. Stop each managed dashboard using `dashboard stop --workspace PATH`. On Windows, stop the foreground dashboard from its terminal with Ctrl-C. If you separately installed a macOS login monitor, use the [monitor manager to stop or uninstall it](operations.md#service-and-launchagent) before removing the toolkit.
3. Confirm the installation directory is the toolkit path from setup. Remove that directory through your file manager when ready. Keep your project directory, `.project-os`, and workspace instructions to resume later. When you install a fresh copy, point setup at the same workspace to retain its identity.
4. Optionally review the project-local Orbit skill directories and `PROJECT-OS.md` routing with the project owner. If they contain authored changes, keep or merge the relevant instructions before removing any files. Reinstall or reconfigure any commands that pointed at the removed toolkit.

## One dashboard for several projects

Use the same installed launcher for each project. For example, run `python3 setup.py --workspace SECOND --no-launch --plans codex` from your installation. Orbit adds the folder to a private installation catalog. Existing projects join when you rerun setup with the updated installer. No directory scan is needed. Use separate sibling folders and unique project IDs. Check the setup receipt for conflicts. Two unrelated projects find each other automatically, with no `--project-hub`, and setup of one never writes to the other.

Setup rejects, before writing anything, a new project folder that sits inside an existing Orbit workspace (including through a symlink) or that would enclose a registered project. The message names the overlapping project. Choose a sibling folder, or pass `--standalone` to nest on purpose. A standalone nested project stays out of automatic discovery. Repeat setup of an already initialized folder and explicit `--project-hub` links are unaffected.

Choose a project from the header or ask your agent for `orbit --root FIRST projects overview`. Connected dashboards can access each project's controls. Projects keep separate task records and worker permissions. Automatic discovery never schedules background monitoring. Use `--standalone` to stay outside automatic discovery, and `--discover` to rejoin. Explicit links made using `--project-hub` or `projects add` remain independent. To hide a project from one dashboard use `orbit --root FIRST projects remove ID`. To restore it use `orbit --root FIRST projects add ID SECOND`.

## Goals and automatic continuation

Setup does not enable background work. After onboarding, describe an outcome in chat. Your agent scopes a goal and plans tasks, and it delegates configuration, implementation and testing to workers instead of doing them itself. It asks you to approve the exact scope. Only after that approval, and your request for automatic continuation, it runs `orbit --root PROJECT goal-wake start --background --confirm-user-enabled`. The runner advances only approved, unexpired goals. Use `goal-wake status`, `pause`, `resume` and `stop` to control it. See [everyday work](everyday-work.md#goals-from-chat).

## Automatic workers from chat

Ask the agent to list available models and propose which should handle each kind of work. Use `orbit --root PROJECT team --models` on macOS to inspect local CLI catalogs and saved routes without sending a task prompt. Distinguish observed exact IDs, aliases, configured-only models and authorized routes. A catalog entry cannot confirm account access, quota or spending eligibility. If a probe times out or returns only aliases, verify the exact ID separately. At setup, use the observed exact IDs to propose a default and a task-by-task model split, even for a single provider. For example, consider a separate build model if two suitable IDs are verified. Explain the tradeoffs using the user's constraints and available evidence. Avoid guessing quality or spend from model names. Confirm the routes and limits together as part of workspace authorization. Keep existing approved routes until the operator explicitly changes them.

For automatic workers, agree on selected plans, exact IDs and a total allowance first. Repeat setup flags such as `--team-route codex=BASE_ID --team-route build@codex=BUILD_ID --team-turns 30`, substituting verified IDs. Each override needs its provider's base route. Use at most one override per role. Include `--claude-credits-off` only for a Claude route after verifying Usage credits are disabled. The 1–10,000 turn limit must match existing policy. Changing models requires explicit authorization. For both providers, select `--plans codex,claude` and also supply `--team-route claude=CLAUDE_ID` with the credits confirmation. The saved routes in this example are `{"codex":"BASE_ID","claude":"CLAUDE_ID","build@codex":"BUILD_ID"}`. Each turn reserves 20,000 tokens and 120 seconds. Actual usage varies.

A role override takes priority. With one approved plan, its default covers every other role. With both defaults, build starts on Codex. Research, design, review, test and documentation start on Claude. Other ready tasks of the same role alternate between defaults within that batch. These defaults express preferences only. If a route fails, report the blocker and review authorization before switching models.

For existing tasks, send up to 64 briefs on stdin to `orbit --root PROJECT team --recommend`, for example `{"tasks":{"api":"Draft parser changes"},"roles":{"api":"build"}}`. Omit roles for inference. Use saved authorization only. Report the role, provider, exact model, reason, selection, skipped work and remaining capacity. This preview starts nothing. Recheck before dispatch because readiness can change.

For routine interactive work use [visible workstream chats](everyday-work.md#start-a-visible-worker-from-chat). If you explicitly request the managed headless route for this dispatch, the verified interactive coordinator can run `orbit --root PROJECT team --start-now --confirm-user-approved-headless` within the approved limits. It returns without waiting, so the chat stays free. The coordinating agent does not configure or test the work itself. It supplies task IDs and self-contained briefs on stdin, for example `{"tasks":{"analysis":"Compare these approaches ...","qa":"Design tests for ..."}}`. Roles are inferred or specified in a parallel `roles` map. Review progress in chat or Sessions, or with `team --queue-status`. Use `team --status` to inspect permission and `team --disable` to stop future automatic launches. Already dispatched work can continue. Workers return candidates, and a separate worker tests them. The coordinating agent triages the results and accepts evidence. The subscription grant covers only these team tasks. It does not authorize the agent harness, checkout writes or background goal continuation, which each need their own approval. For an explicitly authorized foreground managed run in the interactive coordinator, use `team --auto --results --confirm-user-approved-headless`.
