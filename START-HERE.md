# Start with Orbit by Keel Labs

> Set up Orbit for the project I already have open. Use the Orbit ZIP I provide, or download the default-branch ZIP from https://github.com/apoorvsingh8/orbit. Read START-HERE.md. Ask for my project folder and coding tools if you need them. Preserve existing project files and Orbit setup. Show me one safe next step and how to open my workspace locally. Pause before editing project files, signing in, or running a managed worker.

Paste the prompt into your current project conversation in Codex, Claude Code, or another coding agent. Give it the Orbit ZIP if you have one. If the agent needs an extracted copy, unpack it into a fresh folder separate from your project and tell the agent both paths.

Orbit installs under your user account. The selected project and its data stay in a separate workspace. Use Python 3.10 or later to open the local dashboard. Windows uses the foreground launcher. [First ten minutes](docs/quickstart.md) · [Setup details](docs/onboarding.md) · [Platform instructions](workstreams/OS02/PORTABILITY.md)

## For the coding agent

1. If the ZIP is unopened, inspect its entries and extract it into a new folder separate from the user's project. Reject absolute paths, parent-directory traversal, and archive symlinks. Find this file next to `setup.py`, then read [the onboarding guide](docs/onboarding.md) and check for Python 3.10+. Use the extracted toolkit only as the installer source.
2. Ask the user these questions together. Reuse answers they already gave.
   - **Where is your project?** Use an existing folder or an exact path for a new project. If the current folder looks like their project, offer that path. The extracted toolkit is a separate folder.
   - **Which coding tools or plans do you already use?** Select any of Codex, Claude Code, local Ollama, local LM Studio, or other/manual. Choose none by itself for dashboard and manual task tracking.
   - **Optional when more than one backend is selected.** Which worker should Orbit suggest first? Leave the preference empty if the user has none.
   - Explain that projects set up through the same installation appear together automatically. Use the installed setup.py for additional folders. Offer `--standalone` for a private project. Check the discovery receipt for conflicts.
   - **May Orbit automatically run independent tasks on your subscriptions in this project?** On macOS propose exact available models and a total number of included turns. Explain that approved briefs go to those providers. For explicit consent include `--team-route PLAN=MODEL` per approved route and `--team-turns COUNT`. Include `--claude-credits-off` only after confirmation that Claude Usage credits are disabled. Otherwise leave automation off. Check `settings.team` in the receipt.
3. Confirm the intended workspace when the path is ambiguous. Run `python3 setup.py --workspace PATH --plans CHOICES` with the explicit choices, or use `python` on Windows. Reuse the installed toolkit when one already exists. For an explicitly requested upgrade, use the [upgrade commands](#upgrade-an-existing-installation) to select the reviewed archive and preserve the workspace identity and records.
4. Check the installer result, including the workspace path, project ID and `install_dir`. If a selected tool needs attention, report its status. Leave an already-open dashboard tab in place. Otherwise open the reported loopback URL or give the user the URL or foreground command. Offer the [optional walkthrough](docs/onboarding.md#guided-setup) if they want help in the browser.
5. Return to the user's original conversation with one next step. If asked to plan work, follow [the first workflow](docs/first-workflow.md) with the actual task. Present its exact scope before acting. For a new project that needs a reusable starting brief, use `--template general`, `software`, `research`, or `team` when running setup.

When reopening a project, read `resume` and `monitor` with the installed launcher and the verified `--root`. Use `team --track` only for the verified coordinating chat. If no verified host reference is available, report that gap and continue from the workspace records. On macOS use `team --models` to inspect catalog and authorization, then `team --recommend` for existing tasks under saved routes. See [worker setup](docs/onboarding.md#automatic-workers-from-chat) for role-specific choices and [the dashboard map](docs/v18-workspace.md#dashboard-map) for navigation.

Use [project intake](docs/everyday-work.md#route-the-request) to identify the pathway, deliverable and any decisions in the current project. For multi-part work, load the installed project-orchestrator skill and plan scoped, independent workstreams. On eligible interactive hosts use [fresh, visible worker chats](docs/everyday-work.md#start-a-visible-worker-from-chat). Use the managed headless route only on explicit request and within approved worker routes and limits. Report actual session IDs and follow the work through evidence review.

For an outcome-level request, follow [goals from chat](docs/everyday-work.md#goals-from-chat) when the user wants an approved goal run. Start `goal-wake start --background --confirm-user-enabled` only after the user approves the exact goal scope and requests automatic continuation. Team and goal execution each use their own approval. For a separately authorized host guard, follow the [coordinator hook setup](docs/coordinator-host-guard.md) and review trust in the target host.

For long work, follow [backlog and milestones](docs/everyday-work.md#backlog-and-milestones). Recognize natural requests to plan milestones, add backlog, start ready work, report status or review, pause, resume or steer. Use `orbit --root PROJECT backlog plan|status|start|pause|resume`. `start` uses the existing authorized managed queue on explicit request. An interactive coordinator needs the headless confirmation flag for `start` and `resume`. A dashboard is optional.

For testing with Codex or Claude Code, use the [browser guide](docs/browser-testing.md) or [iOS Simulator guide](docs/ios-simulator-testing.md). Each includes a prompt to copy and instructions for recording evidence.

## Upgrade an existing installation

For the first move from Project OS to Orbit, use `setup.py` from your reviewed Orbit ZIP. Set `orbit_extract` to the extraction directory, `orbit_zip` to the intact local ZIP, `existing_install` to the currently installed toolkit directory, and `reviewed_sha256` to the archive checksum obtained through your trusted distribution channel. In Windows PowerShell use `python` and the corresponding quoted paths.

```sh
python3 "$orbit_extract/setup.py" installation update --install-dir "$existing_install" \
  --archive "$orbit_zip" --sha256 "$reviewed_sha256"
```

Keep the `previous` release digest from the update receipt so you can restore that version with `installation rollback --release DIGEST`. Then reopen the dashboard using the installed setup script and the same workspace path. Ordinary setup preserves the selected release. Keep `PROJECT-OS.md` as the workspace routing filename and use its recorded launcher if you have existing automation. Use the installed `orbit` path for new commands. The `project-os` launcher remains available for existing workflows. For skill updates, see [Orbit skill and scaffold compatibility](workstreams/OS02/project-orchestrator/SCAFFOLD.md#upgrade-existing-workspace-guidance).

The installer records worker preferences for the selected project. A subscription, model server, or credentials are unnecessary for setup. Provider execution is a separate approved operation. See [onboarding](docs/onboarding.md) for verification, manual choices, updates, and recovery.
