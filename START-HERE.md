# Start with Orbit by Keel Labs

> Set up Orbit from this ZIP for my project.

Give the Orbit ZIP you received and this prompt to your coding agent. If it cannot access archives, extract the ZIP into a fresh folder separate from your project, open that folder in the agent, and use the same prompt.

Orbit installs under your user account. The selected project and its data stay in a separate workspace. Use Python 3.10 or later to open the local dashboard. Windows uses the foreground launcher. [Setup details](docs/onboarding.md) · [Platform instructions](workstreams/OS02/PORTABILITY.md)

## For the coding agent

1. If the ZIP is unopened, inspect its entries and extract it into a new folder separate from the user's project. Reject absolute paths, parent-directory traversal, and archive symlinks. Find this file next to `setup.py`, then read [the onboarding guide](docs/onboarding.md) and check for Python 3.10+. Use the extracted toolkit only as the installer source.
2. Ask the user these questions together. Reuse answers they already gave.
   - **Where is your project?** Use an existing folder or an exact path for a new project. If the current folder looks like their project, offer that path. The extracted toolkit is a separate folder.
   - **Which coding tools or plans do you already use?** Select any of Codex, Claude Code, local Ollama, local LM Studio, or other/manual. Choose none by itself for dashboard and manual task tracking.
   - **Optional when more than one backend is selected.** Which worker should Orbit suggest first? Leave the preference empty if the user has none.
3. Confirm the intended workspace when the path is ambiguous. Run `python3 setup.py --workspace PATH --plans CHOICES` with the explicit choices, or use `python` on Windows. Reuse the installed toolkit when one already exists. For an explicitly requested upgrade, use the [upgrade commands](#upgrade-an-existing-installation) to select the reviewed archive and preserve the workspace identity and records.
4. Check the installer result and verify the dashboard is serving on loopback. If setup already opened the browser, leave that page open. Otherwise open the reported URL if you can, or give it to the user. Share the workspace path, how to reopen the dashboard, and any selected tool that needs attention.
5. If the user asks to start work, follow [the first workflow](docs/first-workflow.md) with their actual task and agreed evidence. For a new project that needs a reusable starting brief, use `--template general`, `software`, `research`, or `team` when running setup.

For testing with Codex or Claude Code, use the [browser guide](docs/browser-testing.md) or [iOS Simulator guide](docs/ios-simulator-testing.md). Each includes a prompt to copy and instructions for recording evidence.

## Upgrade an existing installation

For the first move from Project OS to Orbit, use `setup.py` from your reviewed Orbit ZIP. Set `orbit_extract` to the extraction directory, `orbit_zip` to the intact local ZIP, `existing_install` to the currently installed toolkit directory, and `reviewed_sha256` to the archive checksum obtained through your trusted distribution channel. In Windows PowerShell use `python` and the corresponding quoted paths.

```sh
python3 "$orbit_extract/setup.py" installation update --install-dir "$existing_install" \
  --archive "$orbit_zip" --sha256 "$reviewed_sha256"
```

Keep the `previous` release digest from the update receipt so you can restore that version with `installation rollback --release DIGEST`. Then reopen the dashboard using the installed setup script and the same workspace path. Ordinary setup preserves the selected release. Keep `PROJECT-OS.md` as the workspace routing filename and use its recorded launcher if you have existing automation. Use the installed `orbit` path for new commands. The `project-os` launcher remains available for existing workflows. For skill updates, see [Orbit skill and scaffold compatibility](workstreams/OS02/project-orchestrator/SCAFFOLD.md#upgrade-existing-workspace-guidance).

The installer records worker preferences for the selected project. A subscription, model server, or credentials are unnecessary for setup. Provider execution is a separate approved operation. See [onboarding](docs/onboarding.md) for verification, manual choices, updates, and recovery.
