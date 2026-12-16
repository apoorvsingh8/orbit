---
name: project-orchestrator
description: Set up, adopt, or resume a Project OS workspace with file-based routing, stage checks, and evidence. Use when starting a managed project, adding orchestration to an existing directory, or locating the next authorized stage.
---

# Project Orchestrator

## Set up

1. Establish the project directory and its existing instructions. For a new project use `project-os init`; for an existing project use `project-os adopt`. Use the installed CLI help to find the arguments. If the CLI is outside the current directory, use the skill's launcher. The bundled scaffold can also run independently. See [Scaffold commands](SCAFFOLD.md).
2. Read the setup report. Preserve existing files. If the existing router needs a link to the stage index, propose the smallest edit and follow the project's authorization rules.
3. Open the workspace's `AGENTS.md`, then `CONTEXT.md`, then the current stage contract. Start with the branch of the tree named by that contract.
4. Copy the blank project brief from `_templates/brief.md` to `stages/01_frame/brief.md`. Fill it with the agreed outcome, scope and acceptance criteria. Record open questions in the brief.

## Execute or resume

1. Read the stage's listed inputs. When a working input is missing, return to the stage that owns it. Keep references and per-run artifacts in their designated locations.
2. Carry out the stage process within the authorized scope. Save the output and record the check where the contract specifies it. A failed or missing check holds the stage. If an input or output is revised, repeat the affected checks before advancing.
3. Use the Project OS task and evidence interfaces for assignment, progress, and release. Treat session references as pointers. Record claims about completed work with evidence and record any unresolved conditions.
4. Leave a handoff that names the next stage, its exact inputs, the latest verdict, and any decision needed. A collaborator should be able to resume from the workspace files.

The scaffold needs Python 3.10+ and uses files as its interface. To use it with another agent, give that agent the workspace's `AGENTS.md` as its entry point. [Third-party notice](THIRD-PARTY-LICENSE.txt).

For Codex coordination, use the [execution playbook](references/codex-playbook.md) for mode selection, authorized dispatch, polling, recovery, and independent release review. Copy the [task brief](references/task-brief.md) for each delegated assignment.

For an authorized macOS background monitor, follow the [per-user service workflow](references/monitor-service.md) to install, verify fresh ticks, upgrade, roll back, stop, or uninstall.

For v0.3 projects, see [federated monitoring and opt-in automation](references/v3-workflow.md) for registry operations, supported host observations, plan approval, and isolated execution.

For v0.4, use [mission intake and continuous background sync](references/v4-workflow.md) to compile one founder instruction, supervise approved work, and verify the source during service startup or upgrade.

For v0.5, use the [host telemetry workflow](references/v5-workflow.md) to verify scheduled persisted activity and native Desktop continuity separately, including restart and rollback of the user monitor.

For a workspace created by ZIP setup, read its `PROJECT-OS.md` for the installed launcher and saved plan preferences.
Use `lifecycle.onboarding.status` through the installed command interface to confirm the workspace, selected plans and platform capabilities. Open `docs/first-workflow.md` inside the selected toolkit release for the first task and evidence flow. A team template supplies advisory roles. Register and authorize actual workers separately.

For test-only work, use [browser and iOS Simulator testing](references/testing.md) to open the installed guides and collect evidence with tools already available to the current session.
