# Install the Orbit coordinator host guard

Use this optional project-level guard on macOS or Linux for a local Codex Desktop, Codex CLI or Claude Code coordinator. Run setup from a stable Orbit installation or source checkout containing `project_os/` with Python 3.10 or later. Set `PROJECT` to the absolute root of the initialized Orbit workspace. The hook command uses that exact root and the Python interpreter and Orbit code used for setup.

## Preview and apply

Run the preview for each host you use. It prints the target file and proposed entries.

```sh
orbit --root "$PROJECT" coordinator-guard setup --provider codex
orbit --root "$PROJECT" coordinator-guard setup --provider claude
```

Review the paths and commands. Inspect any prior Orbit coordinator hooks in the host before applying, including Codex inline hooks and Claude's shared project settings. Keep one definition per event for the guard.

Apply the reviewed merge for each chosen host.

```sh
orbit --root "$PROJECT" coordinator-guard setup --provider codex --apply
orbit --root "$PROJECT" coordinator-guard setup --provider claude --apply
```

Codex uses `.codex/hooks.json`. Claude uses `.claude/settings.local.json`, the machine-local settings for this project. Apply appends the two groups and atomically writes the merged file when needed. Existing settings, hook groups and file mode are preserved, and JSON formatting may change on that write. Rerunning the same setup leaves the file untouched. Setup stops on malformed or ambiguous JSON and linked settings paths. Keep these files local because the generated commands contain absolute machine paths. Setup itself leaves Git settings and all host trust decisions to the operator. [Codex hook locations](https://learn.chatgpt.com/docs/hooks#where-codex-looks-for-hooks) · [Claude Code hook locations](https://code.claude.com/docs/en/hooks#hook-locations)

## Upgrade the hook command

The generated command points to the resolved release used during setup. Moving an Orbit release pointer leaves that command on the reviewed release. Before removing the old release or Python interpreter, rerun preview from the new release. If it reports `review-required`, compare `proposed_replacements` with the entries in the hook browser. Replace only the old Orbit groups in the indicated file, preserving any other handlers that share a group. For old definitions in another settings file, remove those entries there and apply the previewed merge to the new target. Review the new definitions in the host. In Codex, trust them again before relying on the guard. [Codex hook trust](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks)

## Review in each host

- **Codex** requires trust for the project and for each current hook definition. Open the exact project in Desktop and go to **Settings > Hooks**, or open `/hooks` in the CLI. Review and trust the Orbit `PreToolUse` and `SessionStart` entries. If absent, reopen the project and check its trust, effective hooks feature and managed policy. A changed definition can require a fresh review. [Codex hook trust](https://learn.chatgpt.com/docs/hooks#review-and-trust-hooks)
- **Claude Code** requires workspace trust for interactive sessions. Open the exact project and review its workspace trust dialog. In `/hooks`, check for both entries from project-local settings. If absent, check the settings sources and effective hook policy. Claude Code treats the workspace as trusted for print mode and SDK runs, so review project hooks before using those modes. [Claude Code workspace trust](https://code.claude.com/docs/en/hooks#workspace-trust) · [Claude Code hook browser](https://code.claude.com/docs/en/hooks#the-hooks-menu)

If the host needs a refresh, reopen only the coordinator session at a suitable pause. Setup does not stop or attach to any open chat, ask the provider to start a turn, or change the Orbit queue.

## Register and use the coordinator

From the coordinating chat, run `orbit --root "$PROJECT" team --track` when Orbit can identify the native chat. Otherwise verify the exact ID in the host and use `team --track codex=THREAD_ID` or `team --track claude=SESSION_ID` with the same Orbit root. Track only the coordinating chat. Ordinary adoption and visible worker attachment do not grant the coordinator role. [Orbit session roles](native-sessions.md#session-types)

The guard matches the native host ID and provider against an adopted session with the exact `orchestrator` role. It also checks the resolved working directory against the bound project. An independently initialized Orbit workspace nested inside that project has its own scope.

- When a matching coordinator resumes or compacts, `SessionStart` adds a reminder to reread project policy and the skill, check Orbit resume and monitor, and preserve held work. The reminder leaves queue state and approvals to the existing Orbit workflow. [Codex SessionStart](https://learn.chatgpt.com/docs/hooks#sessionstart) · [Claude Code SessionStart](https://code.claude.com/docs/en/hooks#sessionstart)
- When that coordinator tries to spawn a native agent, `PreToolUse` returns a denial for Codex `spawn_agent` or Claude `Agent`, including their supported aliases. Use the authorized Orbit workflow to route the assignment. Regular and background user chats and independent workers keep their host permissions. Identified subagents also inherit their host permissions. Codex may report only a parent session ID on a child tool call. If that ID is the coordinator and the payload has no child identity, the same denial applies. Launch worker workstreams in distinct native sessions so their nesting stays outside the coordinator registration. [Codex tool coverage and inputs](https://learn.chatgpt.com/docs/hooks#tool-coverage) · [Claude Code hook inputs](https://code.claude.com/docs/en/hooks#common-input-fields)

The guard covers local tools that reach these hooks. A skipped hook, an unknown session, or an unreadable registration leaves the action to the host. To remove the guard, delete the two Orbit groups from the setup target while keeping other hooks and settings in place.

## Verify locally

Run `python3 -B -m unittest discover -s tests -p test_coordinator_hook.py` from the checkout. It uses temporary settings and synthetic native event payloads to check the generated commands, role and project matching, worker nesting, resume and compaction, and settings preservation. Use a disposable workspace and isolated host state for any native host test. A successful synthetic response confirms the hook command's output. Native dispatch, denial and model context delivery depend on the host build and trust state.
