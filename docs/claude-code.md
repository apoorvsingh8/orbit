# Use Claude Code with Project OS

Use `claude-subscription` to run a bounded Project OS job through the first-party Claude Code CLI installed on the same machine. This route is for a local operator who already signs in to Claude Code with their own Claude Pro or Max account. Project OS runs the installed CLI and leaves authentication to Claude Code. Keep the route local to that user. Do not offer it as a hosted sign-in or forward another user's session. [Claude Code authentication terms](https://code.claude.com/docs/en/legal-and-compliance)

## Check the local CLI

Claude dispatch currently requires macOS and the system process isolation used by the Claude adapter. An unavailable isolation guard or managed configuration that can change routing blocks dispatch. The general Project OS offline suite does not require a Claude-capable host.

Install Claude Code using Anthropic's instructions, then sign in through its own terminal flow if you need to establish your subscription login. Use the same user and environment that will run Project OS. Keep the account output private. [Claude Code setup](https://code.claude.com/docs/en/setup)

```sh
command -v claude
claude --version
claude auth status --text
```

These diagnostics do not request a model turn. Confirm the CLI reports your first-party subscription login. Project OS requires a verified Pro or Max route before dispatch. API keys, externally supplied OAuth tokens, Anthropic Console billing, and third-party provider credentials do not qualify. Do not add an API key to make the route work. Use a full model ID supported by your account and installed CLI. Model-family aliases can move between versions. [Claude Code CLI reference](https://code.claude.com/docs/en/cli-reference) · [Model configuration](https://code.claude.com/docs/en/model-config)

Confirm that **Usage credits are disabled** in the Claude account's Settings → Usage. Claude can automatically switch to paid credits after included quota is exhausted when this setting is enabled. The workspace's zero monetary budget is a local admission setting. It does not control the account's billing. Project OS requires explicit confirmation that paid credits are disabled before dispatch. [Claude Help Center on Usage credits](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans)

From the checkout, first run the offline suite for the installed Project OS code. These checks use fixtures and do not need a Claude account or a running service.

```sh
sh scripts/test-offline.sh
```

To exercise mission approval, a failed candidate and its repair, and a verified dependent artifact through the scripted Claude route, run:

```sh
python3 -B examples/offline_mission.py --provider claude
```

This mode substitutes a local fixture for the installed Claude executable and uses temporary workspace state. It verifies the Project OS workflow and adapter contract. The native login, operating-system guard, and provider availability are separate live checks.

For just the Claude adapter and hook fixtures, run:

```sh
python3 -B -m unittest discover -s workstreams/OS04 -p 'test_claude_adapter.py' -v
python3 -B -m unittest discover -s workstreams/OS05 -p 'test_claude_events.py' -v
```

The adapter fixtures test rejected authentication routes, exact-model handling, private candidate staging, and uncertain results with a scripted binary. Hook fixtures exercise registration, metadata filtering, freshness, and ignored events.

## Prepare an isolated workspace

The shell commands below create a new workspace and prepare a synthetic mission. They leave the existing monitor and user settings alone. Use a concrete ID for the model you have approved. The example grants a single worker access to the `reports/` scope.

```sh
toolkit="$PWD"
workspace="$(mktemp -d)"
model='REPLACE_WITH_EXACT_CLAUDE_MODEL_ID'

"$toolkit/project-os" --root "$workspace" init claude-demo
"$toolkit/project-os" --root "$workspace" agent register claude-worker \
  --provider claude --capability reporting --scope reports
mkdir -p "$workspace/reports" "$workspace/.project-os/service"

cat > "$workspace/.project-os/service/config.json" <<'JSON'
{
  "schema_version": 1,
  "allow_subscription": true,
  "claude_usage_credits_disabled": true,
  "limits": {
    "cost_microusd": 0,
    "tokens": 2048,
    "wall_seconds": 60,
    "slots": 1
  }
}
JSON

python3 -B - "$workspace" "$model" <<'PY'
import json
from pathlib import Path
import sys

workspace, model = Path(sys.argv[1]), sys.argv[2]
if model.startswith("REPLACE_"):
    raise SystemExit("Set the exact approved Claude model ID first")
policy = {
    "schema_version": 1,
    "provider": "claude-subscription",
    "model": model,
    "agent": "claude-worker",
    "capabilities": ["reporting"],
    "timeout_seconds": 60,
    "estimate": {"cost_microusd": 0, "tokens": 2048, "wall_seconds": 60, "slots": 1},
    "max_repairs": 0,
    "artifact": "reports/check.json",
    "acceptance": {
        "type": "json",
        "required": {"status": "string"},
        "outcome": {"field": "status", "equals": "ready"},
    },
}
(workspace / "policy.json").write_text(json.dumps(policy, indent=2) + "\n", encoding="utf-8")
PY

"$toolkit/project-os" --root "$workspace" mission policy add check "$workspace/policy.json"
"$toolkit/project-os" --root "$workspace" mission start claude-check --policy check \
  'Return a synthetic JSON status report with the status field set to ready.'
"$toolkit/project-os" --root "$workspace" mission show claude-check
```

Review the worker, exact provider and model, output path, acceptance rule, timeout, resource estimate, and repair limit. `allow_subscription` enables the route only for this workspace. Set `claude_usage_credits_disabled` to `true` only after verifying the actual Claude account setting. It records your confirmation and does not change the account. Dispatch still requires a valid approval and explicit execute mode. Approval binds the frozen proposal digest, so a different provider or model needs a newly reviewed proposal.

## Approve, execute, and verify

The command marked `--mode execute` can consume Claude subscription quota. Run it only when you intend to send the approved synthetic request through the installed CLI. Substitute the digest returned by `mission show` and a future UTC expiry.

```sh
"$toolkit/project-os" --root "$workspace" mission approve claude-check \
  --digest "$digest" --expires "$expires"
"$toolkit/project-os" --root "$workspace" service tick
"$toolkit/project-os" --root "$workspace" mission list
"$toolkit/project-os" --root "$workspace" service tick --mode execute
"$toolkit/project-os" --root "$workspace" mission list
```

A plain tick stays in monitor mode. Once the mission is complete, inspect `reports/check.json` and the publication receipt in `mission list`. The JSON contains a string `status` with value `ready`. Its formatting may vary. The receipt binds the actual published bytes to the approved job and run. The [missions tutorial](missions.md) also covers acceptance checks, dependencies, and bounded repairs.

For the queue and automation interfaces, select `claude-subscription` and the exact model in the request before approval. The same allow flag, budget, and claim checks apply. Queue results are private local artifacts. View a completed review with `queue result ID`. See [operations](operations.md) for approval and reconciliation.

## Execution boundaries

- Claude Code uses the operator's native login. Project OS rejects unverified authentication and alternate routes. It does not extract or store login tokens, automate sign-in, request extra paid capacity, or select a fallback model. A result that reports a different model is held for reconciliation.
- A dispatched worker receives approved prompt data in a bounded working directory, with tools, MCP, hooks, user and project settings, and session persistence restricted for the dispatched turn. Supply authorized task inputs in the prompt or through verified dependency output. Project OS stages the result privately. Only the controller can publish a passing mission candidate at its approved path.
- Resource settings govern local admission and accounting. Zero monetary admission leaves Claude subscription quota and availability under provider control. Check the recorded usage basis before interpreting token totals. Missing provider usage is unknown.
- The repository's optional project skill and Claude hook telemetry are separate from the worker. A hook observation is metadata. It grants neither a claim nor an approval and cannot establish Desktop status or attention.

## Observe an interactive session with workspace-local hooks

Interactive hook monitoring is optional and separate from execution. Use `--provider claude` for the worker registration and add `--session-ref SESSION_ID` when observing a registered interactive session. The local recorder keeps a registered session reference, a normalized event, and its receipt time. Hook telemetry does not convey live Desktop status or authority to act. Follow the [project-local hook setup](claude-monitoring.md).

The optional [Claude Code project skill](../.claude/skills/project-orchestrator/SKILL.md) describes how to work with the same Project OS CLI from an interactive session.

## Troubleshoot a held run

| Symptom | Check |
| --- | --- |
| Claude executable unavailable | Confirm `command -v claude` from the account and environment launching Project OS. |
| Isolation or managed configuration rejected | Use a supported macOS host and keep administrative policy intact. A blocked isolation or policy check prevents dispatch. |
| Subscription preflight rejected | Check native `claude auth status` locally, the subscription account, whether Usage credits are disabled, and whether a credential helper or alternate route is selected. An interactive login check can succeed while the isolated preflight still rejects the route. Use only your established first-party account. |
| Mission remains queued | Check `allow_subscription`, the exact approval digest and expiry, worker grant, dependency status, budget, and whether the service was run in execute mode. |
| Provider outcome uncertain | Keep the original run ID and reservation. Inspect queue status and reconcile only with independent evidence of that run's outcome. |
| Candidate check failed | Inspect the failed check and the approved repair allowance. The sample policy has zero repairs. Use a new proposal if the requested output, acceptance rule, or provider needs to change. |

Keep prompts, private outputs, CLI diagnostics containing account details, and workspace runtime records out of commits and shared reports.
