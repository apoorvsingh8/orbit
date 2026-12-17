# Orbit playbook for Claude Code

## Set up or resume

1. Open the selected project in Claude Code. Read its `CLAUDE.md`, `AGENTS.md`, and `CONTEXT.md` where present. Use `PROJECT-OS.md` or the setup receipt to find the durable launcher. For first use from a ZIP or checkout, follow the toolkit's `START-HERE.md` and run setup against that project. Use the user's chosen plans and `--no-launch --no-browser` for a conversation-only start. Preserve project files and identity.
2. Open `workstreams/OS02/project-orchestrator/references/project-intake.md` for the shared pathway workflow and `workstreams/OS02/project-orchestrator/references/conversation.md` inside the active Orbit release for commands and payloads shared by the Codex and Claude workflows. As an installed user, find the active release via the launcher’s installation directory and its `current` file. In an extracted toolkit or checkout, use that directory directly.
3. Send `lifecycle.onboarding.status {}` through the trusted launcher’s `command` interface and verify the project ID. Read `workspace.list`, `resume`, and `monitor` as needed. Resume an existing task or review using its exact ID and state.
4. The coordinator scopes and routes work, then reviews returned candidates. Use the active toolkit's `docs/everyday-work.md` for native launch and attachment. Apply candidate changes only under explicit authority for the checkout and scope. Request evidence from the authorized worker using `evidence TASK PATH --claim CLAIM`, and complete after the agreed check passes. For optional visual review, use Orbit's exact validated link and then reread the item here.

## Use an approved Claude subscription worker

Use `claude-subscription` on an approved request or mission policy. The workspace service configuration must explicitly set `allow_subscription` and provide sufficient token, wall time, and slot limits. Use a first-party Claude Code CLI with an existing Claude Max login and the exact model the operator approved. Keep the request on that route if it becomes unavailable. Never substitute an API key, API credits, or a paid provider, switch to a fallback model, or change shared login settings to make a request pass.

A direct interactive coding session and a Orbit-managed provider run have different authorization boundaries. The Orbit adapter verifies the route before dispatch, and the service owns the approved digest, expiry, claim, and budgets. Do not substitute a direct `claude -p` invocation for a managed run. An installed CLI or selected model alone does not establish an eligible account route. Register the worker using `agent register WORKER --provider claude`. Add an explicit `--scope PATH` for the approved artifact area when setting up a mission worker. Queue and mission requests use `claude-subscription` as the execution provider.

1. Review the request or run `mission show ID` to inspect the frozen proposal. Confirm the provider, exact model, worker scope, expiry, acceptance checks, and repair bounds against the user's approval.
2. Use the approved queue or mission command. For a single authorized dispatch opportunity use `service tick --mode execute` against the approved workspace. A supervised execute runner needs its own explicit authorization and must own the workspace runner lock. Keep ordinary background monitoring in monitor mode.
3. Inspect the queue outcome, result evidence, and verified artifact digests. Keep private reviews and credentials local. After an ambiguous interruption, retain the original run identity and reservation, and reconcile from independently verified evidence before any new attempt.

## Discovery and optional hooks

From the project root, `claude --version` checks that Claude Code is installed. In an authorized local interactive Claude Code session, use `/skills` to identify `project-orchestrator`. Entering `/` and typing the skill name without submitting a prompt is also useful for checking discovery. Current Claude Code can prefer a same-named user or enterprise skill. Check its listed source if the command resolves unexpectedly. [Claude Code skill locations and precedence](https://code.claude.com/docs/en/skills)

Hooks are a separate opt-in project configuration. Open `docs/coordinator-host-guard.md` in the active toolkit for the supported setup and trust procedure. Use the exact tracked coordinator, chosen root, and workspace-local settings. After resume or compaction, reread project guidance and inspect the current route, tasks and permissions.

## Testing with local tools

For browser testing, open `docs/browser-testing.md` in the active Orbit toolkit. For native iOS testing, open `docs/ios-simulator-testing.md`. Both guides contain copyable prompts and evidence requirements. Use the browser or Xcode Simulator access already available in this Claude Code session. If UI interaction requires the operator, give the operator the exact steps and record the resulting evidence or pending check.

Use `PROJECT-OS.md` or the setup receipt to locate the durable launcher and its parent installation directory. Read `current` there and open the guide in `releases/<current>/docs/`. In an extracted ZIP or toolkit checkout, open its root `docs/` directory. Run tests only against the authorized test target with synthetic data.
