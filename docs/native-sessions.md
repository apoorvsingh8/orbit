# Governed native worker sessions

Orbit can run a private Codex App Server thread or a Claude Code streaming session. Each starts in an empty runtime directory with the configured model and native personal subscription login. These workers return candidate text for review. Repository application and independent verification require their own workflow and approval.

The native credential guards currently require macOS. Adopted metadata references and standalone Orbit console reads use the normal foreground platform scope. Session commands use the workspace selected by the existing command router.

## Session types

In `sessions.list`, `sessions.show` and `sessions.status`, read the optional `session_type` alongside `model`. A team session keeps the role from its first recorded worker turn. A planned task role can appear before a session exists.

| Label | Recorded value | Purpose |
| --- | --- | --- |
| Research | `research` | Assess evidence and identify open questions. |
| Design | `design` | Propose interactions, states and accessibility details. |
| Build | `build` | Produce an implementation candidate. |
| Test | `test` | Propose independent checks and boundary cases. |
| Review | `review` | Inspect the supplied work for defects and risks. |
| Documentation | `documentation` | Draft instructions or reference material. |
| Orchestrator | `orchestrator` | Coordinate work from the chat registered with `team --track`. |
| Unclassified | Missing or unknown | No confirmed session type is available. |

A generic adopted reference can remain Unclassified. Never assign a type from a session name, ID prefix or provider. Show **model unknown** when the session has no selected model. The selected model identifies the configured route. Check a turn’s `observed_model` separately for provider evidence. A type or model tag alone proves neither execution nor task acceptance.

## Approve and open a session

Register the chosen provider's worker with the `session-worker` capability and a workspace scope covering `sessions/SESSION_ID`. Enable subscription use in this workspace. For Claude, attest its actual Usage credits-off setting. For Codex, the broker checks fresh personal ChatGPT plan metadata, included quota and absence of reported credits before each native turn. Server billing telemetry is unavailable. Exact requested IDs stay bound to the grant. The Codex client confirms the configured model and rejects a reported reroute. Ordinary completion lacks a positively observed model ID. Claude requires a matching sole model in its completion metadata. [Codex App Server](https://learn.chatgpt.com/docs/app-server) [Claude Code CLI](https://code.claude.com/docs/en/cli-reference)

Send commands through `./orbit --root WORKSPACE command` using the [shared JSON command envelope](commands-v1.md). Every prompt or amendment has its own single-use grant.

1. Send `sessions.preview` with `operation:"start"`, a workspace-local `id`, `provider`, `model`, `worker`, `instruction`, and `estimate`. The estimate has zero monetary admission, one slot, positive tokens, and a wall budget of 1–120 seconds. Reported token usage can exceed the estimate because the provider counts its own context.
2. Allow `session-turn` in the governance policy and reserve enough workspace capacity. Use `governance.request` with the returned exact scope and estimate and `max_runs:1`. Use `governance.approve` for the returned fingerprint and an expiry.
3. Send `sessions.start` with the same inputs, leaving out `operation` and adding `grant_id`. Poll `sessions.status {id}` for the exact run ID. Once completed, `sessions.result {id,run_id}` returns a hash and length. Authorized local controller code can read exact verified bytes with `project_os.sessions.result_bytes(root,id,run_id)`.

## Continue, steer, cancel or hand off

- Use `sessions.resume` with `{id,turn_id,instruction,estimate,grant_id}` to continue an idle native thread. Preview the exact operation before issuing the grant. Choose a new `turn_id` for each message. The managed subprocess holds native context between messages and closes after 90 seconds without a queued turn.
- Preview and approve `sessions.steer` with the same fields. Codex targets the exact active native turn. The provider bills that turn as one unit and the steering receipt accounts to its parent. The grant budget still needs a separate slot for the amendment. Claude puts the approved message next in the same streaming session. The active Claude output remains independently receipted.
- `sessions.cancel {id}` fences candidate delivery and requests native interruption. Interrupted usage or delivery that cannot be proved remains uncertain. `sessions.recover {id}` can close an orphaned controller checkpoint after its process lock is released. A restarted toolkit opens a new authorized session when the old provider process has exited.
- For `sessions.handoff`, preview and approve `{id,target,source_run_id,candidate_sha256,provider,model,worker,instruction,estimate}`. The target is a new session ID on a different provider. Only the exact bounded prior candidate and the approved new instruction enter the isolated thread. The source transcript and user-local context stay outside the handoff.
- `sessions.adopt {id,provider,reference}` selects an existing host reference for local observation. `sessions.list {}` and `sessions.status {id}` read the cached, workspace-filtered observation and show freshness or unknown. Host attention is distinct from verified candidate state. Adoption grants no native turn or cancellation authority.

A missing or ambiguous provider reply holds the approved attempt for reconciliation. A duplicate start or resume reads the existing receipt. Raw provider events are processed in memory. The private service runtime retains pending instructions until consumption, redacted run metadata, and final candidate bytes.
