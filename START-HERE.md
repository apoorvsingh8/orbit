> Set up Project OS from this ZIP for my project.

Give the unopened ZIP and this prompt to your coding agent. If it cannot access archives, extract the ZIP, open the extracted folder in the agent, and use the same prompt.

Project OS installs under your user account. It keeps the selected project and its data in a separate workspace. A Python 3.10+ installation is enough to open the local dashboard. Windows uses the foreground launcher. [Setup details](docs/onboarding.md) · [Platform instructions](workstreams/OS02/PORTABILITY.md)

## For the coding agent

1. If the ZIP is unopened, inspect its entries and extract it into a new folder separate from the user's project. Reject absolute paths, parent-directory traversal, and archive symlinks. Find this file next to `setup.py`, then read [the onboarding guide](docs/onboarding.md) and check for Python 3.10+. Use the extracted toolkit only as the installer source.
2. Ask the user these questions together. Reuse answers they already gave.
   - **Where is your project?** Use an existing folder or an exact path for a new project. If the current folder looks like their project, offer that path. The extracted toolkit is a separate folder.
   - **Which coding tools or plans do you already use?** Select any of Codex, Claude Code, local Ollama, local LM Studio, or other/manual. Choose none by itself for dashboard and manual task tracking.
   - **Optional when more than one backend is selected.** Which worker should Project OS suggest first? Leave the preference empty if the user has none.
3. Confirm the intended workspace when the path is ambiguous. Run the documented setup command with their explicit choices. If the workspace already has Project OS data, retain its identity and records. Reuse the installed toolkit on repeat setup.
4. Check the installer result and verify the dashboard is serving on loopback. If setup already opened the browser, leave that page open. Otherwise open the reported URL if you can, or give it to the user. Share the workspace path, how to reopen the dashboard, and any selected tool that needs attention.
5. If the user asks to start work, follow [the first workflow](docs/first-workflow.md) with their actual task and agreed evidence. For a new project that needs a reusable starting brief, use `--template general`, `software`, `research`, or `team` when running setup.

For testing with Codex or Claude Code, use the [browser guide](docs/browser-testing.md) or [iOS Simulator guide](docs/ios-simulator-testing.md). Each includes a prompt to copy and instructions for recording evidence.

The installer records worker preferences for the selected project. A subscription, model server, or credentials are unnecessary for setup. Provider execution is a separate approved operation. See [onboarding](docs/onboarding.md) for verification, manual choices, updates, and recovery.
