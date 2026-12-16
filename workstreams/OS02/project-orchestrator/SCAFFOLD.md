# Scaffold commands

Use Python 3.10 or later and pass the target workspace path to the scaffold script. Keep `scaffold.py` alongside this skill and its templates.

    python3 path/to/project-orchestrator/scaffold.py init /path/to/new-project
    python3 path/to/project-orchestrator/scaffold.py adopt /path/to/existing-project --dry-run
    python3 path/to/project-orchestrator/scaffold.py adopt /path/to/existing-project
    python3 path/to/project-orchestrator/scaffold.py walk /path/to/existing-project

`init` installs the managed template files, accepting matching files on repeat calls and aborting preflight if a managed destination differs. `adopt` requires an existing directory and preserves different regular files at managed destinations while installing the missing files. Both report paths relative to the target. A symlink, ambiguous spelling, nonregular file, or file/directory obstruction on a managed path blocks setup. Dry run returns the same preflight findings plus the files eligible for creation.

If an adopted `AGENTS.md` or `CONTEXT.md` has different content, review the reported collision and use that project's authorization rules for updating its routing. The walk checks the entry-to-stage route and reports the first stage that needs attention. Newly scaffolded workspaces should pass the structural walk with the frame stage waiting for inputs.

The scaffold installs the workspace routing and templates. The Orbit runtime owns the project identifier, task and event records, writer lock, and SQLite projection. Stage verdict files document local checks. Release requires the runtime's evidence and approval flow.

## Runtime CLI from another directory

The installed skill has a `runtime.py` launcher. It keeps the caller's working directory, so the runtime's default workspace is the current directory.

    python3 -B "$workspace/.agents/skills/project-orchestrator/runtime.py" --root "$workspace" resume

Set `PROJECT_OS_CLI` to the installed `orbit` launcher's exact path, or set `PROJECT_OS_ROOT` to a trusted checkout that contains the `project_os` package. The explicit executable takes priority. When using a checkout, the launcher imports the package from that checkout. With neither variable set, the bridge uses its existing `project-os` lookup on PATH. Other tools can use the name `orbit`, so use the full launcher path for an installed copy and `./orbit` from a checkout.

## Upgrade existing workspace guidance

Upgrade the toolkit through the reviewed ZIP using the upgrade section in its `START-HERE.md`. A project-local copy of this skill can find those same instructions in the active toolkit release identified by `PROJECT-OS.md` or the saved setup receipt. Keep the existing workspace, its `.project-os` state, and any authored routing or stage files. The existing `project-os` launcher continues to use the installed toolkit after upgrade or rollback.

To refresh an existing managed Codex skill in this workspace, confirm that its `.agents/skills` directory and its parent are ordinary local directories inside the project. Use the active release's `workstreams/OS02/install_skill.py` with `--skills-dir "$workspace/.agents/skills" --upgrade`. The installer updates files it previously recorded when their bytes still match and reports edited files for you to merge manually. For Claude Code, preview with `--claude-project "$workspace" --upgrade --dry-run`. Remove `--dry-run` when ready to refresh unchanged, managed skill files. The installer preserves authored skill files, `CLAUDE.md`, and settings. Use the installed launcher to resume the project after reviewing the result.
