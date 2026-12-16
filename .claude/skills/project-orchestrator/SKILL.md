---
name: project-orchestrator
description: Work with Project OS from Claude Code. Use for workspace adoption, project status, scoped tasks, approved Claude subscription execution, evidence review, and recovery.
disable-model-invocation: true
---

# Project Orchestrator

Read the [Claude Code playbook](PLAYBOOK.md) before acting. Use the workspace selected by the user and follow its local instructions. Establish the actual task, claim, approvals, and artifact evidence from the local Project OS CLI.

For setup and status, use the local project CLI without starting a provider. For execution, use the Project OS queue or mission workflow and its exact approval. Keep work in its granted scope, inspect verification results, and leave a handoff with the claim and observable outcome. Treat uncertainty as a reconciliation task.

In an adopted workspace, read `PROJECT-OS.md` to locate the durable launcher. Use `lifecycle.onboarding.status` with that launcher to inspect the saved plans and project-local skill. When the user asks for a first task without provider dispatch, follow `docs/first-workflow.md` in the installed toolkit and record their deliverable and review evidence.

For test-only work, follow [Testing with local tools](PLAYBOOK.md#testing-with-local-tools) to open the installed browser and iOS Simulator guides.
