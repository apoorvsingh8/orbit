# Orbit commands v1

Send one JSON object to `./orbit --root WORKSPACE command` on stdin or to the installed loopback dashboard's `POST /api/commands`. From an installation, use the explicit `orbit` launcher path under its `install_dir`.

```json
{"action":"planning.draft","request_id":"example-1","payload":{"goal":"Summarize the synthetic inventory"}}
```

The envelope accepts optional `schema_version: 1`. Actions are explicit lowercase names. Request IDs are caller-generated unique identifiers. For enrolled workspace routing, use `payload._project` with the enrolled project ID. The command router removes this reserved field before invoking a handler. Caller-supplied filesystem paths cannot select the target of a command. Use `GET /api/console?project=ID` for the console for an enrolled workspace and `GET /api/console` for the server's root. Read-only dashboard instances allow console reads. Browser writes require the installed dashboard, exact loopback origin, and the `X-Project-OS-CSRF` token from its console.

Success replies use `{schema_version, request_id, action, project_id, ok: true, result}`. Rejections use `{schema_version, request_id, action, project_id, ok: false, error: {code, message}}`. Browser transport adds HTTP status codes. Commands use the same validators and service boundaries across CLI and browser. Retrying an identical completed request returns its recorded reply. Reusing its ID with a different body is a conflict. A request interrupted after recording intent is held for reconciliation.

Explicit read actions return current state without storing request or result bodies. To inspect a mutating request's recorded status without replaying it, use `console.receipt` with `{"id":"request-to-inspect"}`. The reply omits the original body. A recorded storage or transport failure yields an `uncertain` receipt. Replaying the request returns the recorded error without invoking the action again. Inspect workspace evidence before submitting a new request ID. For read-only monitoring, the loopback server accepts a separately enabled bearer on `GET /api/monitor`. Its response is limited to governance status and counts. The bearer grants no browser command rights.

Console snapshots include `project_id`, `selected_project`, `projects`, `status` (existing dashboard projection), `planning` (the `planning.list` result), `capabilities`, `governance` (inbox), `parallel` (status), `notifications` (delivery state and counts) and `memory` (record metadata). These projections are read-only. An unavailable command view returns `{"available":false}`. Browser snapshots add `writable` and `csrf_token`. CLI and agents can read the same project snapshot via `console.status`. This action does not write a receipt.

## Fixture slice coordination

OS03 owns the current plan and private candidate staging. Its `execution_plan` returns a dict with the selected job and approved digest. OS06 must adapt its worker request to that shape, reserve an exact OS07 grant before running, and stage bytes through `planning.record_candidate`. The browser and CLI verify via `planning.verify` before showing a confirmed artifact. Never mark a worker-written file verified from status alone. Reserve or verify outside the plan/service journal's writer lock to avoid nested writer deadlocks. OS01 and OS08 should use `planning.draft`, `planning.approve`, `parallel.execute`, `planning.verify`, and `planning.artifact`. OS06 should publish exact grant and worker result bindings in scratch for UI and QA.

An explicitly selected offline fixture is independent of provider-backed work. For provider-backed planning and execution, bind the reviewed exact provider, model and worker and use OS04's guarded adapter. The planning provider call itself needs authorization before it can run. Record provider evidence without transcripts and preserve uncertain usage and outcomes. Test the real adapter call path with a recording transport.

## Review and run

1. Use `planning.draft` with a goal and optional exact artifact path, provider, model and registered worker. Review the resulting checks and dependency graph with `planning.show`. Use `planning.approve` with the exact plan ID, digest and future expiry.
2. For a provider-assisted refinement, authorize one `goal-planner` execution grant for that digest, model, registered planning specialist and target `planning/PLAN_ID.json`. Run `planning.expand` with `id`, `digest`, `grant_id` and `run_id`. The constrained provider reply may refine requirements tied to original goal excerpts and checks. The returned revision needs fresh approval.
3. Use `parallel.preview` with `plan_id` to read exact per-job scopes and estimates. Review policy and limits with `governance.status`. Set a policy deliberately, submit `governance.request` per job, then approve each fingerprint with `governance.approve` and a future expiry.
4. Pass the job-ID-to-grant-ID map to `parallel.execute` as `grants`, with the `plan_id` and a bounded `workers` value. A staged candidate is private. Use `parallel.verify` with `plan_id` and `job_id` for independent checks and guarded publication.
5. Use `planning.artifact` with `id` and `job_id` to read the verification receipt and bounded preview. Inspect `parallel.status` after an interrupted request. An unsettled outcome requires review before another run.

Resource estimates reserve workspace capacity before dispatch. Subscription CLIs may include substantial prompt overhead and can report usage above the reservation. Review the recorded actual usage and the effect on remaining workspace capacity before authorizing more work.

Use `memory.workflow-preview` to review an exact worker checkpoint before attaching it to a plan or mission. Supply `workflow`, `plan_id`, `artifact`, `agent_id` and `checkpoint_id`, with `task` when required by the workflow. This read returns the descriptor and digest while keeping checkpoint content in the workspace.

Use `parallel.notifications.configure` to save a delivery setting for the selected workspace. Enabling takes `enabled: true`, `endpoint`, `start_at` and `kinds`, with optional `timezone`, `max_attempts` and `bearer_env`. Disabling takes `{"enabled":false}`. Configuration returns delivery status. An enabled service sends future deliveries using the saved setting.

Choose `execution`, `daily_summary`, or both in `kinds`. Use an HTTPS receiver URL with a path. An HTTP receiver is available for literal loopback tests. Supply `start_at` as a UTC timestamp. Set `bearer_env` to the name of the dedicated credential variable in the service environment when the receiver requires one. Each delivery includes an `Idempotency-Key` header. The receiver should deduplicate on that key and return a 2xx status after committing the delivery. An unsuccessful attempt retries with the same key and body.

Local operators share the workspace trust boundary. The dashboard's origin and CSRF checks guard browser requests. The scoped plan approvals, grants and worker checks govern dispatch. A browser token is neither a model credential nor a separate user identity.

## Module boundary

These modules expose `handle(root, action, payload) -> dict`. The action is the full dotted name. `root` is the resolved initialized workspace. Each module owns validation, permissions, persistence and safe public output for its actions. Unknown actions raise `ValueError`. Do not return raw transcripts, credentials, log streams or unrestricted file content. Independently gate worker execution and verification, including when called outside HTTP.

| Owner | Namespace | Module | Initial responsibilities |
| --- | --- | --- | --- |
| OS02 | `lifecycle.*` | `project_os.lifecycle` | Project setup, durable install, enrollment, backup, restore and upgrade controls |
| OS03 | `planning.*` | `project_os.planning` | Draft goal, retrieve/list plan, digest and expiry-bound approval, dependency and artifact checks |
| OS03 | `tools.*` | `project_os.tools_runtime` | Inspect and execute bundled tools with approval bound to validated arguments and tool identity |
| OS04 | `capabilities.*` | `project_os.capabilities` | Available execution routes and explicit capability checks without automatic provider calls |
| OS05 | `memory.*` | `project_os.memory` | Project-local notes, opt-in conversation history and reviewed decisions |
| OS06 | `parallel.*` | `project_os.parallel` | Explicit execution, isolated fixture worker, worker bounds and recovery |
| OS07 | `governance.*` | `project_os.governance` | Authority, approval, independent evidence review, budgets and audit |

Publish exact action names and payload/result fields in each workstream's scratch handoff and this contract through OS00. The first browser slice needs a goal draft, review, explicit approval, isolated execution, independent verification and verified artifact view. Browser selection must keep the chosen enrolled workspace explicit on every mutation. Free-text input proposes work. It carries no approval, budget or execution authority.
