# Use Orbit with Codex or Claude Code

Open the project you intend to work on in your existing coding-agent session. Tell the agent the project path if you have several folders open. Give it the Orbit ZIP or [public repository](https://github.com/apoorvsingh8/orbit) and ask it to start with `START-HERE.md`. See the [first ten minutes](quickstart.md) for copyable prompts.

| In your session | During setup | After setup |
| --- | --- | --- |
| Codex | Select `codex`. Orbit can add a workspace-local skill in `.agents/skills/project-orchestrator/`. | Ask Codex to use `$project-orchestrator` in this workspace and read `PROJECT-OS.md` or the saved setup result. |
| Claude Code | Select `claude`. Orbit can add a workspace-local skill in `.claude/skills/project-orchestrator/`. | Open `/project-orchestrator` in Claude Code, or ask it to read the project-local skill if needed. |
| Both | Select `codex,claude`. Optionally set `--preferred-worker codex` or `--preferred-worker claude`. | Use the agent that owns the current conversation. Pass an explicit handoff when the next agent needs the result. The saved preference is a suggestion for later work. |
| Manual or another tool | Select `manual` or `none`. | Give the agent the explicit installed launcher and workspace root. Use Orbit to record work and review evidence. |

Existing workspace-local files may be reported as preserved or blocked. Keep your authored instructions and review the packaged skill before merging changes. Setup records the tools you selected and whether it can find a local executable. Read provider and account readiness separately.

## What to say after setup

> Resume this Orbit workspace using its installed launcher. Read its local instructions, locate my last task or workflow, and summarize what is ready, what needs my review, and what evidence exists. Show one local link when there is a specific decision or result to inspect. Ask before changing the scope or starting a managed worker.

When the agent needs to clarify what you meant, give the answer in the same conversation. Ask it to reload the durable task or workflow after a dashboard decision so it can continue from the approved revision. If your old chat is unavailable, start in the same project folder and give the new agent the workspace ID, the task or workflow ID, and the last evidence path. See [item and approval links](dashboard-links.md).

## Delegate work from chat

> Track this conversation for the current project. Plan the documentation change and its independent review as two tasks. Show the milestone, worker routes and evidence needed. Wait for my decision.

Ask the agent to use `team --track` with a verified chat reference and `backlog plan` for new tasks. Verify the project ID and [Kanban cards](v18-workspace.md#read-a-kanban-card). On macOS, `team --models` inspects catalogs and `team --recommend` previews the route for existing tasks under saved authorization. See [automatic setup](onboarding.md#automatic-workers-from-chat). A saved preference alone does not authorize a worker.

After you agree to start, the coordinator can queue the approved milestone and stay available in chat. Ask for the task, actual session ID, type, model, state and remaining check. Subscription workers receive self-contained briefs and return candidates. Route checkout work to a separately authorized worker. See [how to pause, steer or reconnect](everyday-work.md#control-the-team-queue).

## Ask Orbit to run a managed worker

Your current agent conversation and an Orbit-managed worker have separate boundaries. To run a managed worker, review the exact supported provider, full model ID, permitted paths, resource limits, and evidence expected. Register an eligible worker, then authorize the exact reviewed action. Choose an expiry suited to the task. Review candidate output and independent verification before publication.

The native subscription worker routes use your existing first-party Codex or Claude Code CLI login on a supported host. Provider CLI installation, account readiness, and available included quota are separate checks. Use the [native session guide](native-sessions.md), [Claude setup](claude-code.md), and [native subscription usage](native-subscription-usage.md) for the provider-specific checks. Never use a copied credential or paid fallback to unblock a subscription route.

The local fixture route can demonstrate the approval and verification workflow without a provider account. Local Ollama or LM Studio requires the corresponding local server and model separately. Where a managed route is unavailable, you can still use the current conversation for manually scoped work and record its evidence.

## Move work to another agent

For a manual handoff, share the reviewed task, the intended scope and check, and an exact artifact or evidence reference. A managed alternate provider is a separate, reviewed continuity policy with its own scoped route, quota checks, and checkpoint consent. An uncertain submission holds for review. See [provider continuity](v18-workspace.md#work-across-subscriptions) and [privacy and limits](privacy-and-limits.md).
