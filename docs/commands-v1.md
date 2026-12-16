# Orbit commands v1

Send one JSON object to `./orbit --root WORKSPACE command` on stdin or to the installed loopback dashboard's `POST /api/commands`. From an installation, use the explicit `orbit` launcher path under its `install_dir`.

```json
{"action":"planning.draft","request_id":"example-1","payload":{"goal":"Summarize the synthetic inventory"}}
```

The envelope accepts optional `schema_version: 1`. Actions are explicit lowercase names. Request IDs are caller-generated unique identifiers. For enrolled workspace routing, use `payload._project` with the enrolled project ID. The command router removes this reserved field before invoking a handler. Caller-supplied filesystem paths cannot select the target of a command. Use `GET /api/console?project=ID` for the console for an enrolled workspace and `GET /api/console` for the server's root. Read-only dashboard instances allow console reads. Browser writes require the installed dashboard, exact loopback origin, and the `X-Project-OS-CSRF` token from its console.

Success replies use `{schema_version, request_id, action, project_id, ok: true, result}`. Rejections use `{schema_version, request_id, action, project_id, ok: false, error: {code, message}}`. Browser transport adds HTTP status codes. Commands use the same validators and service boundaries across CLI and browser. Retrying an identical completed request returns its recorded reply. Reusing its ID with a different body is a conflict. A request interrupted after recording intent is held for reconciliation.

Explicit read actions return current state without storing request or result bodies. To inspect a mutating request's recorded status without replaying it, use `console.receipt` with `{"id":"request-to-inspect"}`. The reply omits the original body. A recorded storage or transport failure yields an `uncertain` receipt. Replaying the request returns the recorded error without invoking the action again. Inspect workspace evidence before submitting a new request ID. For read-only monitoring, the loopback server accepts a separately enabled bearer on `GET /api/monitor`. Its response is limited to governance status and counts. The bearer grants no browser command rights.

Console snapshots include `project_id`, `selected_project`, `projects`, `status` (existing dashboard projection), `planning` (the `planning.list` result), `capabilities`, `governance` (inbox), `parallel` (status), `notifications` (delivery state and counts) and `memory` (record metadata). These projections are read-only. An unavailable command view returns `{"available":false}`. Browser snapshots add `writable` and `csrf_token`. CLI and agents can read the same project snapshot via `console.status`. This action does not write a receipt.

## Read setup status and open an item

Use `lifecycle.guide.status` with `{}` to read the selected workspace's guide checkpoint. The response reports `status`, `step`, and `revision`. To open the walkthrough for a workspace, use the [guided setup commands](onboarding.md#guided-setup). Finish can save preferences and a goal draft. A separate review authorizes any subsequent work.

Use the CLI's [`link` command](dashboard-links.md) to return a task, approval, decision, or verified result to the author's conversation as Markdown. Link creation resolves the exact item and can start the managed dashboard. The dashboard checks scope and record revision when following the link. Approval and execution commands still require their own explicit inputs.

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

## Module reference

These modules expose `handle(root, action, payload) -> dict`. The action is the full dotted name. `root` is the resolved initialized workspace. Each module owns validation, permissions, persistence and safe public output for its actions. Unknown actions raise `ValueError`. Do not return raw transcripts, credentials, log streams or unrestricted file content. Independently gate worker execution and verification, including when called outside HTTP.

| Namespace | Module | Responsibilities |
| --- | --- | --- |
| `lifecycle.*` | `project_os.lifecycle` | Project setup, durable install, enrollment, backup, restore and upgrade controls |
| `planning.*` | `project_os.planning` | Draft goal, retrieve/list plan, digest and expiry-bound approval, dependency and artifact checks |
| `tools.*` | `project_os.tools_runtime` | Inspect and execute bundled tools with approval bound to validated arguments and tool identity |
| `capabilities.*` | `project_os.capabilities` | Available execution routes and explicit capability checks without automatic provider calls |
| `memory.*` | `project_os.memory` | Project-local notes, opt-in conversation history and reviewed decisions |
| `parallel.*` | `project_os.parallel` | Explicit execution, isolated fixture worker, worker bounds and recovery |
| `governance.*` | `project_os.governance` | Authority, approval, independent evidence review, budgets and audit |

Browser commands must supply the selected enrolled workspace on every mutation. Free-text goals propose work. Review, approval, budgeting, and execution each enforce their own authorization.
