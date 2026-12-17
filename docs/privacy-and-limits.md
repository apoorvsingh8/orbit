# Privacy, approval, and platform limits

Orbit keeps the toolkit separate from the project. The dashboard binds to loopback. Treat anyone with access to your local account, workspace files, or an authenticated dashboard session as within the workspace trust boundary. Keep that interface local and use the separately documented [read-only mobile monitor](remote-monitor.md) if you need remote monitoring.

## What stays on disk

| Record | Where to look | What it can contain |
| --- | --- | --- |
| Installed toolkit and dashboard process records | The `install_dir` from setup | The selected release, installed files, dashboard metadata, and local update settings. |
| Durable project history | `.project-os/` under the workspace | Task and assignment events, approvals, scoped requests and receipts, and service state. A request can include instructions you supplied. Keep this directory private. |
| Backlog and team queue | `.project-os/backlog/plan.json` and `.project-os/team-queue/queue.json` | Private briefs, including steered replacements in the queue. Task titles, milestones, scopes and acceptance text also appear in project records and can appear on the dashboard. |
| Worker permission | `~/.orbit-team/` under the operator account | Workspace-specific authorization for selected defaults and role overrides. Check `team --status` on macOS. Use `team --disable` to remove automatic permission for that project. |
| Candidate and verification evidence | Workspace files and `.project-os/` service records | Artifact bytes or digests, accepted verification evidence, private worker results, and inspected execution state. |
| Rebuildable views | Workspace state and dashboard caches | Projections used for local display. The underlying records are the source for replay. |
| Provider homes and sign-in | The chosen provider’s existing CLI or app | Provider account and authentication state. Use the provider’s supported sign-in flow. |

Use a redacted [lifecycle handoff](../workstreams/OS02/LIFECYCLE.md#workspace-commands) or a bounded summary when sharing progress. Private backups can contain approved requests, results, registration details, and evidence. Treat the exported ZIP as sensitive. Follow the [backup and recovery scope](../workstreams/OS02/LIFECYCLE.md#workspace-commands) and preserve separate copies of source files outside that scope.

## What can leave the workspace

The public installation ZIP can be downloaded over the network. After installation, workspace status, guide steps, and local task management run on local project state. A managed provider run can transmit the reviewed instruction and permitted context to its selected provider. Opt-in integrations and notification delivery have their own destination and authority. Read the action's exact data scope before approving it. Quota refresh may contact the selected provider to read capacity; it is distinct from model execution.

`team --track` saves a local reference to the verified coordinating chat. It does not import the transcript. Keep manual `team` previews private because they include instructions. `team --recommend`, `team --queue-status` and `backlog status` omit brief text. Model catalog inspection can invoke provider CLIs without sending a task prompt. [Worker selection and controls](everyday-work.md#parallel-sessions)

Managed continuity requires a reviewed alternate provider and bounded checkpoint consent. The v1.8 continuity mechanism carries task context described in the [continuity guide](v18-workspace.md#work-across-subscriptions). Native session transcripts, workspace files, and unrelated private context stay outside that automatic checkpoint path.

## What an approval means

An approval applies to the exact revision or request displayed. A grant bounds the actual action, resources and target. A worker still needs a supported provider route and available workspace budget. A local dashboard link does not exercise that authority merely by opening. Reconcile an uncertain action from verified evidence before another attempt or provider switch. [Review and run](commands-v1.md#review-and-run)

## Platform and provider scope

| Use | Availability |
| --- | --- |
| Install Orbit and use local manual tasks | Python 3.10+ on macOS, Linux and Windows. Use local NTFS for the Windows installation and workspace. |
| Start the local dashboard | macOS and Linux have installed dashboard controls. Windows uses a foreground terminal. |
| Run a login monitor | Per-user macOS launchd. Enable it separately for the selected project. |
| Run isolated managed workers | Depends on the executor, operating system, and its platform guard. Native subscription routes require the documented macOS isolation support. |
| Observe a provider session or quota | Depends on a supported source, current observation, and user configuration. A missing or old measurement stays unknown or stale. |

See the [portability guide](../workstreams/OS02/PORTABILITY.md), [native usage guide](native-subscription-usage.md), and [subscription data guide](v18-workspace.md#interpret-subscription-data). The local budget limits Orbit's admission decisions. Provider charges, account credits and usage are governed by the provider's settings and reported evidence.
