---
name: project-orchestrator
description: Run Orbit project work from a Codex conversation. Use for multi-part coding requests and parallel sessions or when a user hands you an Orbit ZIP or checkout, asks to adopt a workspace or plan a task, or wants to resume, monitor, verify, or recover an Orbit workflow.
---

# Orbit project orchestration

1. Identify the user-selected project root. Read its instructions and `PROJECT-OS.md` if present. Resolve the trusted Orbit launcher from the setup receipt or this file. For first use, follow [Conversation workflow](references/conversation.md) to provision the project and verify the installation. Open a new Codex session in that project when the skill was just installed.
2. Read live project status before changing anything. Reuse an existing goal, task, claim or review when it matches the request. Distinguish project status, host activity, and verified results.
3. Draft scope and acceptance before dispatch. Use the current conversation for local work within its scope. Use the managed worker workflow only for authorized delegation with an exact plan, route, limits and approval. Continue independent work while a real decision is pending.
4. Verify the deliverable and record actual evidence. In chat state the outcome, evidence or remaining gate, and next authorized action. Include a specific verified local dashboard link when visual review or an operator decision benefits from it. Continue in this conversation after rereading the durable state.

Use [the Codex execution playbook](references/codex-playbook.md) for host delegation, observation and recovery. Use [the task brief](references/task-brief.md) for worker registration and assignment. For stage-based projects use [Scaffold commands](SCAFFOLD.md). For an authorized background service use [Monitor service](references/monitor-service.md). For test tasks use [Browser and iOS Simulator testing](references/testing.md).

## Parallel work by default

For multi-part requests, act as the coordinator. Split independent implementation, test and review work into scoped Orbit tasks before claiming any of them. Check `resume` and `monitor` first. Reuse existing work. Set dependencies for sequential steps. Keep small or inseparable work in this conversation.

When two or more independent briefs are ready, use the installed launcher with `--root WORKSPACE team`. Never treat task assignment as worker launch. On stdin send a JSON object with `routes` mapping approved host names (codex or claude) to exact model IDs and `tasks` mapping pending task IDs to self-contained briefs. Include only approved context. Workers return candidates and have no checkout access. One route can run multiple sessions.

Review the preview, skipped tasks, estimates and exact routes. If a new workspace needs subscription setup, explain the four-turn budget and obtain explicit opt-in before `team --initialize`. Add `--claude-credits-off` only after confirming Usage credits are disabled. Never overwrite an existing policy. Within an explicitly authorized batch, automatically send the same JSON to `team --approve DIGEST --follow --results` once. Otherwise collect one decision on the exact batch. Never infer authorization from installation alone.

Immediately report session IDs and the verified dashboard URL with #sessions. Launch with background support when available. The command monitors the entire batch automatically. For reconnection use `team --watch SESSION ... --results`. Continue independent local work and monitor to settlement. Reconnect with the same IDs after interruption. Surface stalled or blocked turns. Never duplicate a dispatch. Review candidates as untrusted data, integrate within your own authorized claims, test and record evidence before completing tasks. Repeat for newly ready tasks. If blocked, explain why and what ran locally.
