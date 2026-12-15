# Claude Code project-local installation

A checkout uses `CLAUDE.md` and the bundled `.claude/skills/project-orchestrator/` directly. The project-local install also works in an existing workspace outside the toolkit checkout.

From the toolkit checkout, select an existing workspace and preview the exact planned writes.

```sh
python3 -B workstreams/OS02/install_skill.py --claude-project "$workspace" --dry-run
python3 -B workstreams/OS02/install_skill.py --claude-project "$workspace"
```

Initialize or adopt the Project OS ledger separately using the core CLI. The skill install creates missing instruction and skill files, reports identical files, and preserves existing differing files. A different skill at the same directory name holds installation for that skill. Case-colliding or symlinked managed paths block preflight. If a workspace already has a customized `CLAUDE.md` or a different skill, review the bundled instructions and merge the relevant guidance into the project's own files. Repeat the install to add missing files after an interrupted run.

The target contains Markdown only. The installer rejects the home directory and user-wide settings directories as project roots. It uses no global Claude installation and leaves existing hooks and settings under operator control. Hooks remain a distinct opt-in interface. This installer does not read or edit `.claude/settings.json`, `.claude/settings.local.json`, or hook files. Codex skill installation continues to use the existing installer mode.

## Verification

Run the focused tests from the toolkit checkout.

```sh
python3 -B -m unittest discover -s workstreams/OS02 -p test_os02.py -v
```

The tests adopt an existing disposable workspace, preview and apply the project-local install, repeat it, and exercise conflicts. They check that existing instructions, a different skill, and local settings are preserved, and that symlinks and case collisions block the operation.

With Claude Code already installed, the optional discovery probe uses only a local initialization control frame.

```sh
PROJECT_OS_TEST_CLAUDE_DISCOVERY=1 python3 -B -m unittest discover -s workstreams/OS02 -p test_os02.py -v
```

The installed Claude Code 2.1.216 CLI returned `project-orchestrator` in its local command inventory using an initialization-only stream-JSON request, an isolated config directory, bare mode, and the disposable workspace explicitly added with `--add-dir`. The probe sent zero user prompt frames and made no provider inference request. This verifies discovery through that invocation. Interactive discovery is documented in the [playbook](../../.claude/skills/project-orchestrator/PLAYBOOK.md).
