# Set up Project OS from the ZIP

Give your coding agent the unopened ZIP and paste:

> Set up Project OS from this ZIP for my project.

The agent inspects the archive and extracts it into a fresh folder separate from your project. If your agent cannot access the ZIP, extract it yourself and open the extracted folder in the agent. You can also run the same setup command yourself. Python 3.10 or later on macOS or Linux is the only prerequisite for installation and the Web UI.

## Choose the workspace and coding tools

The extracted toolkit folder contains `START-HERE.md`, `setup.py`, and `project_os/`. Run setup there. The workspace is the project folder where your work, tasks, and evidence belong. It can be an existing source repository, an initialized Project OS workspace, or a new directory. The installer adopts existing work without replacing project files. If the workspace is already initialized, setup keeps its project ID and ledger. An existing worktree or repository should remain at its current path. Setup may add workspace-local agent guidance for selected tools. If existing files prevent that, follow the manual directions in the setup report.

An agent working from another folder should find the extracted toolkit before running commands. It can suggest the current project root if it recognizes one from the user's context or project markers. Ask for the exact path when more than one folder is plausible. Use a separate workspace if the current folder contains the extracted toolkit itself.

Select all coding tools or plans you already use.

| Selection | CLI ID | What to expect |
| --- | --- | --- |
| Codex | `codex` | Local Codex workflow. Approved subscription execution needs a compatible installed CLI, the supported first-party account route, and an exact model. |
| Claude Code | `claude` | Local Claude Code workflow. Approved subscription execution needs a compatible installed CLI, supported Max authentication, and the workspace confirmation for disabled Usage credits. |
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

The default per-user install is `$HOME/.local/share/project-os`. It has its own copy of the toolkit and launcher, so reopening does not depend on the ZIP or its extracted folder. No administrator access is needed. Use `--install-dir` if you intentionally want a separate installation and retain that exact path for reopen commands. Use `--project-id` only when you need to name a new workspace explicitly. An ID that conflicts with an existing workspace is rejected. Project files and runtime data remain under the selected workspace.

Setup prints JSON with `workspace`, `install_dir`, `project.project_id`, and the dashboard result. When the dashboard is running, open `dashboard.url` and confirm the page identifies the correct project. When `dashboard.browser_opened` is true, use the browser tab already opened by setup. If the field is false or omitted, use the reported URL. Use the URL the installer returns for that dashboard session. The installer prefers 8765 by default and can select an available loopback port. In the Web UI, review the plan list and suggested worker in settings. Use **Save** to persist preferences for the current workspace, or **Skip for now** to leave them unchanged. For an enrolled project's settings, open that workspace directly. A dashboard started with the standalone `project-os dashboard` command displays settings read-only.

The dashboard's workspace settings save preferences only. To execute a queued review or mission, separately configure the provider, worker grant, workspace budgets and exact approved request. Dispatch requires explicit execute mode. Setup does not sign into an account, download models, install a background monitor, or substitute another provider. [Missions](missions.md) · [Operations](operations.md)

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

## Repeat setup or update safely

When you have a new trusted Project OS ZIP, extract it into a fresh toolkit folder. Stop the installer-managed dashboard for the selected workspace with the installed command above. Run the newer ZIP's setup with the same workspace and install paths. Omit `--plans` and `--preferred-worker` to preserve the existing preferences. The same command can repair or repeat an installation without starting a new project.

```sh
python3 setup.py --workspace "/absolute/project folder"
```

Check the returned status and use `dashboard status` to verify the reopened instance. A newly selected project starts with `none` if you omit `--plans`. To change preferences explicitly, use Web UI settings or pass the new plan list. Keep a copy of the prior ZIP if you need its toolkit version later. Preserve the workspace and its `.project-os` data when troubleshooting installer or UI problems.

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
