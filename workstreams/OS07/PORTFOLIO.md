# Portfolio governance

Run portfolio commands against an initialized anchor workspace. Enroll each member with `project-os --root WORKSPACE projects add MEMBER_ID MEMBER_WORKSPACE`. The anchor pins the identity of each member. Portfolio commands use enrolled IDs and exact plan references. Member data stays in its workspace.

Use the existing command envelope with `project-os --root WORKSPACE command` or the local dashboard's `POST /api/commands`. Each node reference contains `project`, `plan`, `job` and the exact plan `digest`.

| Action | Payload and purpose |
| --- | --- |
| `portfolio.list`, `portfolio.status` | `{}` returns member governance usage, pending approval counts, shared-budget enrollment and lease usage. |
| `portfolio.policy` | `{limits}` sets the shared ceiling in `cost_microusd`, `tokens`, `wall_seconds` and `slots`. |
| `portfolio.member` | `{project,enabled}` opts an enrolled workspace into shared limits for ordinary governed dispatch. Resolve active runs before changing membership. |
| `portfolio.dependency` | `{downstream,upstream,sha256?}` binds a job to a verified predecessor, optionally with an exact expected artifact digest. |
| `portfolio.readiness` | `{node}` returns outstanding verified-evidence requirements. Published evidence is rechecked when queried and before dispatch. |
| `portfolio.route` | `{node,candidates,required?}` evaluates reviewed alternatives and required capabilities. |
| `portfolio.reserve` | `{id,node,candidates,required?}` acquires a durable shared lease. Only a reply with `new: true` is a fresh lease. |
| `portfolio.reconcile` | `{id}` reconciles usage from the selected workspace's matching governed run. |
| `portfolio.rule`, `portfolio.answer` | Register `{id,project,question_sha256,answer,expires}`, then apply with `{rule_id,question_id}`. The digest is SHA-256 of the canonical JSON question string. |

Each routing candidate includes `node`, `grant_id`, `observed_at` (UTC ISO time), `availability`, `capabilities`, and optionally `latency_ms`. A route needs an available observation at most five minutes old, the same reviewed work, an exact live grant, a registered worker for provider-backed execution, and headroom under both budgets. Ranking uses latency and estimated tokens for eligible zero-cost routes. Supply availability observations from a trusted local scheduler. Portfolio commands do not probe providers.

For an opted-in member, ordinary parallel workers, native session turns, and other governed effects acquire a shared lease through the existing workspace dispatch gate. A start needs both budgets. The anchor reads the exact workspace governance settlement to release the slot and charge measured usage. Uncertain runs retain their slots across restarts. Workspaces that have only been registered continue to use their local budgets. Disable shared membership before removing a member from the registry.

For explicit route selection, use the routed lease ID as the local governance run ID. An opted-in member's ordinary dispatch gate validates and adopts that lease. A scheduler working with a member that has not opted in calls `portfolio.check_dispatch(root, lease_id)` before its guarded worker start and proceeds on `new: true`. A trusted scheduler can record an independently observed terminal quota or availability outcome with `portfolio.settle` before reconsidering another separately approved route.

## Private remote management

The existing monitor remains read-only by default. To add scoped actions, set `portfolio.remote` from the local command transport with `enabled: true`, a separate high-entropy bearer SHA-256 as `token_digest`, a future `expires`, explicit `projects`, and the allowed subset of `actions`. Keep the bearer itself in the trusted client. Start a separate listener with a certificate trusted by that client and the explicit private addresses of the listening interface and allowed peers.

```sh
project-os remote-monitor serve --portfolio-actions --root WORKSPACE \
  --bind PRIVATE_IP --peer TRUSTED_CLIENT_IP --port 8943 --cert CERT_FILE --key KEY_FILE
```

Send the bearer in the Authorization header. `GET /api/portfolio` returns scoped inbox metadata. `POST /api/portfolio/<action>` takes `{project,request_id,payload}`. The actions and exact payloads are:

| Action | Payload |
| --- | --- |
| `approve` | `{id,fingerprint,expires}` for an eligible pending approval. Review the scope locally and compare the fingerprint before approving. |
| `answer` | `{id,question_sha256,answer}` for a known unanswered question. |
| `acknowledge` | `{id}` for an observed notification in that project. |

The action API carries no shell, provider dispatch, general command, prompt text, or file endpoint. Replaying a completed identical action returns the original receipt. A request interrupted after recording intent stays held for review. Disable the bearer with `portfolio.remote {enabled:false}`.

## Verification

From the repository root, run the disposable suite with `PROJECT_OS_TEST_PORTFOLIO_TLS=1 PROJECT_OS_TEST_REMOTE_TLS=1 python3 -B -m unittest discover -s workstreams/OS07 -q`. The optional non-loopback interface case also takes `PROJECT_OS_TEST_REMOTE_PRIVATE_BIND` with an address on the test host. The tests use generated certificates, isolated workspaces, and synthetic providers.
