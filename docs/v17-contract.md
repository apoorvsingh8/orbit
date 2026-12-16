# Project OS 1.7 command integration

Use the existing commands/v1 envelope through `project-os --root WORKSPACE command` or the loopback `POST /api/commands`. Browser reads use `GET /api/console`. The router resolves the enrolled `payload._project` before stripping that field. Every action uses the resolved project root and returns a JSON object. Resource identifiers are workspace-local. Reuse an identical request ID to replay a mutation. New effects default to unavailable until the module has registered an explicit workflow and its enforcement has been tested.

## Initial vertical slice

| Owner | Module and list action | First write or execution contract |
| --- | --- | --- |
| OS02 | `project_os.lifecycle`, `lifecycle.projects.list {}` | Extend established `lifecycle.*` commands for native setup, workspace lifecycle, and recoverable upgrades. Use the existing local lifecycle authority for path selection. |
| OS03 | `project_os.integrations`, `integrations.list {}` | Publish preview, authorization, exact bounded request, receipt, and revocation actions for implemented connectors. Discovery and reads carry no authority to send or mutate. |
| OS04 | `project_os.sessions`, `sessions.list {}` | Adopt explicitly selected session references and normalize metadata with provider, source, observed time, freshness, and capability. Keep host attention and verified task state independent. |
| OS05 | `project_os.intelligence`, `intelligence.list {}` | Produce grounded advice with source references. Bind any promoted action to an exact reviewed input and the existing project approval. |
| OS06 | `project_os.orchestrator`, `orchestrator.list {}` | `orchestrator.plan {goal, repository_id}` drafts a real repository workflow. `orchestrator.show {id}` exposes state. Provide explicit reviewed start and resume that persist component receipts and stop at an unavailable or uncertain step. |
| OS07 | `project_os.portfolio`, `portfolio.list {}` | Read enrolled projects by explicit identity. A routed action stays bound to one checked workspace and its local approval. |
| OS09 | `project_os.repository`, `repository.list {}` | Publish inspect, proposed diff, approved edit, apply receipt, and safe rollback actions. Scope the edit to a supplied repository and exact reviewed baseline. Stage and commit operations, if implemented, operate only under explicit project authorization. |
| OS10 | `project_os.quality`, `quality.list {}` | Publish scoped check configuration, preview, reviewed run, and independent verdict actions. A verdict must bind the check, approved source, measured outcome, and evidence SHA-256. |
| OS08 | Independent acceptance | Run the approved flow from goal through repository edit, configured check, and independent verdict in disposable fixtures. Cover refusals, repeated requests, recoverable failure, and CLI/browser parity. |

Each new list action takes an empty object, performs a live read, and returns `{"items":[...]}`. Add keys as required while keeping existing keys stable. The console uses the namespace as the top-level section. Put the exact payload, response, backing module, action effect, and platform dependencies in `.scratch/OSXX-v17.md`. OS00 will wire reviewed read actions into the live-read registry and publish final cross-workstream names here. The goal intake, scope, edit, verification, and result must work as one command-line and browser workflow. Independent acceptance should use a real bounded file edit and local check inside a disposable repository.

## Authority and storage

- Keep CLI and browser on the same module handlers, validation, authorization, receipt journal, and workspace selection. UI visibility never grants authority. Keep the current loopback Host, Origin and CSRF checks.
- Prepare and preview from verified project data. An approved side effect binds the command, target project, resource scope, input or patch digest, expiry, and any required resource limits. Recheck exact bindings before starting. A receipt, generated output, or local process exit alone cannot establish independent acceptance.
- Use explicit allowlisted inputs. Never accept a raw shell command, arbitrary path, arbitrary endpoint, secret, or provider transcript in a shared command. Keep paths workspace-relative except for the existing setup path-selection boundaries. Keep secrets behind documented local references.
- Mutations use the existing intent journal. Modules own atomic effects, concurrency protection, and recovery. Uncertain outcomes hold for review. Browser projections expose bounded, redacted results. External actions, host calls, and model runs are opt-in and require supported authority. Tests use isolated synthetic inputs without paid calls.
- Preserve older public commands and their existing schemas. Avoid new required dependencies and use Python 3.10-compatible standard-library code. Retain clear unavailable states for unsupported platforms and integrations.

## Console and resumable events

The console includes `integrations`, `sessions`, `intelligence`, `orchestrator`, `portfolio`, `repository` and `quality` when corresponding handlers are available. An unavailable section returns `{"available":false}`. Older sections and the existing `writable` and `csrf_token` fields remain available. The console does not start workers, discover network credentials, or perform pending commands.

Use same-origin `GET /api/events` or `GET /api/events?project=ENROLLMENT_ID` with `EventSource`. The stream uses named SSE events. A new stream sends `event: ready` with an opaque cursor and a JSON body `{"schema_version":1,"project_id":"PROJECT","cursor":"CURSOR"}`. A completed or uncertain command can emit `event: update` with the same fields plus `action`, `state`, and `status`. Refresh the selected console snapshot when an update arrives. Cursor resumes use the standard `Last-Event-ID` header or the `after` query parameter when reopening an EventSource. A cursor that is stale, ahead, or from a different workspace is an invalidation boundary. The stream emits `event: reset` with the latest cursor so the client can refresh. The stream uses short-lived connections and heartbeats and has a bounded replay window. No event includes a request body, result, prompt, credential, session output, or absolute path. Event delivery never grants or repeats an effect.

The command journal and subsystem stores are the sources of truth. The stream is a resumable invalidation channel for completed command replies, not a worker log. A reset or a reconnection can always reread authoritative project state. OS06's exact activity and conversation events remain readable through the orchestrator commands. UI clients may watch for command updates and periodically refresh explicitly authorized session or run metadata when an operation completes outside the request transport.

## Confirmed ownership boundaries

OS02 owns the lifecycle onboarding report and reusable templates. OS03 owns integration discovery and guarded tool calls. OS04 owns native session turns and result bytes. OS06 owns the durable workflow and its conversation, checkpoint and control state. OS07 owns portfolio routing and grants. OS09 owns repository proposals, reviews, merge and Git effects. OS10 owns check definitions, guarded verification and evidence. A native session can return candidate bytes to the repository bridge. The verifier binds checks to the exact candidate. Repository writes and independently verified release effects continue to require their own authority.

## Run an approved repository workflow

1. Open Orchestrator and send a goal, or use `orchestrator.plan {goal,repository_id:"root"}`. Supply the reviewed policy through the open clarification. Use `orchestrator.suggest {id}` for editable repository and worker recommendations. The policy must identify a clean Git baseline, permitted files, exact registered provider routes, checks, and a repair limit.
2. Authorize the reviewed digest with `orchestrator.start {id,digest,expires}`. Advance it explicitly with `orchestrator.tick {id,steps}`, or run the existing POSIX service with `project-os --root WORKSPACE service run --mode execute` to advance approved workflows automatically. The default monitor mode leaves workflow effects idle. Use `orchestrator.show {id,conversation:true}` for the conversation and current receipts.
3. Worker results become a private proposal. The verifier checks that exact proposal before release. A failed, verified check can trigger a different candidate and fresh check within the approved repair allowance. Use `orchestrator.release {id,digest,reviewer,expires}` to authorize the exact passing candidate when no release reviewer was included in the previously approved policy.
4. The controller applies the verified proposal locally. A private bare Git mirror and hosted GitHub publication are separate operator effects. Local delivery uses `repository.push` with the exact reviewed id and digest and confirmation `push`.

For a [direct quality check](v17-quality.md), obtain `quality.preview`, then use its exact scope and estimate to request and approve a single-use grant. `quality.run` binds that grant to the preview revision and the caller's stable run ID. A proposal-backed check takes `proposal:{id,digest}`. `quality.gate {run_id}` revalidates scoped files and evidence. The optional rendered check uses `profile:"web-smoke"` with `browser:{entry,steps}`, a configured pinned headless Chromium binary, and explicit bounded text or test-ID actions. Without a rendered check in the request, the web profile validates static sources and links. The acceptance gate records only projected evidence and a screenshot digest when a rendered check was requested.

## Hosted Git and private management

`repository.publish`, `repository.github`, `repository.github_review`, and `repository.github_merge` are explicit operator commands for a reviewed proposal and its pinned private HTTPS GitHub origin. Review the confirmation literals in the [repository guide](v17-repository.md) before each step. The remote review check observes current independent approval and passing checks. The protected merge requires fresh review evidence and the same head SHA. Hosted effects use separate operator actions. The disposable acceptance path uses the local bare mirror and mocked hosted transport.

[Portfolio management](../workstreams/OS07/PORTFOLIO.md) uses the dedicated private TLS mode in the [remote guide](remote-monitor.md). The mobile monitor bearer is read-only. The separate management bearer binds enrolled projects and narrow actions. The management API exposes only those scoped actions.
