# Project OS playbook for Claude Code

## Set up or resume

1. Open the selected project root. Read its `CLAUDE.md`, `AGENTS.md`, and `CONTEXT.md` when present. Use the checkout's executable as `PROJECT_OS` in the commands below, or use the project's configured executable on PATH. When the toolkit lives elsewhere, use its absolute path.
2. Use `"$PROJECT_OS" --root "$workspace" init PROJECT_ID --scaffold` for a new project or `adopt PROJECT_ID --scaffold` for an existing one. For an initialized workspace, use `resume`. Review preserved scaffold collisions, and follow any instructions the existing files specify.
3. Inspect `monitor` and `service status` before acting. They show claims, dependencies, service mode, and stale observations. Check `queue list` or `mission list` for existing work. Use exact task and claim IDs from the CLI.
4. For manual work in this Claude Code session, stay within the claimed workspace and write scope. Verify the resulting files, capture evidence with `evidence TASK PATH --claim CLAIM`, then use `complete TASK --claim CLAIM` if the evidence satisfies acceptance.

## Use an approved Claude subscription worker

Use `claude-subscription` on an approved request or mission policy. The workspace service configuration must explicitly set `allow_subscription` and provide sufficient token, wall time, and slot limits. Use a first-party Claude Code CLI with an existing Claude Max login and the exact model the operator approved. Keep the request on that route if it becomes unavailable. Never substitute an API key, API credits, or a paid provider, switch to a fallback model, or change shared login settings to make a request pass.

A direct interactive coding session and a Project OS-managed provider run have different authorization boundaries. The Project OS adapter verifies the route before dispatch, and the service owns the approved digest, expiry, claim, and budgets. Do not substitute a direct `claude -p` invocation for a managed run. An installed CLI or selected model alone does not establish an eligible account route. Register the worker using `agent register WORKER --provider claude`. Add an explicit `--scope PATH` for the approved artifact area when setting up a mission worker. Queue and mission requests use `claude-subscription` as the execution provider.

1. Review the request or run `mission show ID` to inspect the frozen proposal. Confirm the provider, exact model, worker scope, expiry, acceptance checks, and repair bounds against the user's approval.
2. Use the approved queue or mission command. For a single authorized dispatch opportunity use `service tick --mode execute` against the approved workspace. A supervised execute runner needs its own explicit authorization and must own the workspace runner lock. Keep ordinary background monitoring in monitor mode.
3. Inspect the queue outcome, result evidence, and verified artifact digests. Keep private reviews and credentials local. After an ambiguous interruption, retain the original run identity and reservation, and reconcile from independently verified evidence before any new attempt.

## Discovery and optional hooks

From the project root, `claude --version` checks that Claude Code is installed. In an authorized local interactive Claude Code session, use `/skills` to identify `project-orchestrator`. Entering `/` and typing the skill name without submitting a prompt is also useful for checking discovery. Current Claude Code can prefer a same-named user or enterprise skill. Check its listed source if the command resolves unexpectedly. [Claude Code skill locations and precedence](https://code.claude.com/docs/en/skills)

Hooks are a separate opt-in project configuration. The skill and installer work on their own. Follow the repository's hook operator guide if the project owner authorizes those hooks.

## Testing with local tools

For browser testing, open `docs/browser-testing.md` in the active Project OS toolkit. For native iOS testing, open `docs/ios-simulator-testing.md`. Both guides contain copyable prompts and evidence requirements. Use the browser or Xcode Simulator access already available in this Claude Code session. If UI interaction requires the operator, give the operator the exact steps and record the resulting evidence or pending check.

Use `PROJECT-OS.md` or the setup receipt to locate the durable launcher and its parent installation directory. Read `current` there and open the guide in `releases/<current>/docs/`. In an extracted ZIP or toolkit checkout, open its root `docs/` directory. Run tests only against the authorized test target with synthetic data.
