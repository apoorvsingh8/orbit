# Unified workspace and provider continuity

Open **Workspace** after setup. Check the project selector in the header, especially before approving work. The catalog brings together managed workflows, worker sessions, tasks, and attention items. A settled task and a provider’s observed activity have different meanings. Check the source, timestamp, and freshness before using presence as evidence of progress.

## Dashboard map

Use the sidebar on a wide screen or **Menu** on smaller screens. A link to a nested page opens its section. Collapsing the section keeps the current page visible. Use Tab to move, Enter or Space to toggle a section, and Escape to close the expanded section on desktop or dismiss the mobile menu.

| Section | Destinations |
| --- | --- |
| Work | **Workspace** shows decisions, current work, next tasks and evidence. **Inbox** collects decisions. **Tasks** opens the list, **Kanban** the board and **Sessions** the recorded chats and workers. Use **Goals** for repository workflows and **Results** for outputs. |
| Review & insights | **Review** for repository proposals and independent checks, **Evidence** for task artifacts and release receipts, **Metrics** for counts and detailed status, **Portfolio** for enrolled projects and shared capacity. |
| Operations | **Missions**, **Queue**, **Automation**, **Agent activity**, **Desktop sync**, **Blockers**, **Recovery** and **Budgets**. The dispatch queue here is separate from the team worker queue. |
| Resources | **Agents**, **Capabilities**, **Marketplace** and **Knowledge**. |
| Manage | **Projects** for the project directory and **Settings** for workspace preferences, subscriptions and setup. |

### Read a Kanban card

Switch between **List**, **Kanban** and **Dependencies** in Tasks. Search by title, task ID, agent, milestone, role, worker session, provider or model. Status filters narrow the view. The board reads recorded state. There is no drag-to-complete action.

| Column | What to check |
| --- | --- |
| Backlog / Waiting | Check the named prerequisites and open task details for dependencies in other milestones. |
| Ready | A task can be ready, queued or paused. Check whether a worker has actually received a turn. |
| In progress | Inspect the assignment, heartbeat or session. A dispatch or an assignment alone cannot verify current execution. |
| Review | Inspect the candidate or failure and any independent checks. Resolve uncertain effects before retrying. |
| Done | The ledger records completion. Open task details to inspect the evidence. |

A planned role can appear before dispatch. In **Sessions**, filter by recorded type and compare the selected model with any observed result. A tracked coordinating chat has type **Orchestrator**. See [session types](native-sessions.md#session-types) and [the team queue controls](everyday-work.md#control-the-team-queue).

## Workspace commands

The command line uses the same workspace selection and approval rules as the dashboard. Commands take a JSON object on standard input. For example, this lists attention items in the selected root.

```sh
printf '%s\n' '{"action":"workspace.list","request_id":"attention-1","payload":{"filter":"attention"}}' \
  | ./orbit --root WORKSPACE command
```

- `workspace.list` lists workspace activity. Use `query` for a metadata search and `filter` for views such as `active`, `attention`, `pinned`, and `snoozed`.
- `workspace.show` takes a catalog `id` and returns the thread, its relationships, and a bounded timeline. The catalog keeps conversation text and provider result bytes in their original authorized workflows.
- `workspace.update` renames a catalog item or records a pin, snooze, settlement, or reactivation for the current project. Rename changes the display title without changing the thread ID. These actions organize the catalog and carry no worker authority. Use a new request ID for each intentional change.
- `subscriptions.list` shows the saved capacity projection. `subscriptions.history` and `subscriptions.route` read recorded observations or evaluate explicitly supplied candidates. They do not contact providers or grant execution approval.

For a dashboard or agent that manages more than one project, pass the enrolled project ID as `payload._project`. `GET /api/console?project=ID` includes `workspace` and `subscriptions` for the same project. A workspace ID, thread ID, and subscription alias each identify resources in their own scope.

## Work across subscriptions

Add a fallback when reviewing an exact managed-workflow plan. Choose the primary worker and an eligible registered worker on the other subscription, then review the requested model, quota account labels, resource limits, and checkpoint consent in the plan. Existing workflows keep their previous behavior until an operator reviews and approves a continuity policy. See the [managed continuity guide](../workstreams/OS06/CONTINUITY-v18.md) for the exact policy and refresh controls.

By default, the controller switches an approved task after fresh observations verify primary quota exhaustion and alternate capacity. Approve near-limit switching on a fallback entry to include reserved headroom and insufficient estimated capacity. The controller still checks the selected route, budget, and grant at dispatch. The shared checkpoint carries bounded workflow context for that task. It excludes native transcripts, workspace files, and unrelated private context. A workflow using a verified existing-file basis or a separate context or integration attachment needs a new plan without those inputs to use this form of continuity. A missing or stale reading leaves the controller waiting. An uncertain submission stays held for reconciliation. An approved workflow can advance when fresh capacity returns and its authority remains valid.

## Interpret subscription data

An account label is a local alias. Associate the quota windows with the account that actually supplies the route. Read observation times and reset estimates separately. A known zero and a missing value are distinct. Provider quota is an observation, and manual snapshots and routing estimates have separate provenance. An unknown reset stays unknown. See the [subscription command reference](subscription-intelligence.md) for account aliasing, quota reserves, and capacity estimates.

Use an explicit subscription refresh or record a supported manual snapshot to update the saved view. For automatic metadata refresh after a quota wait, opt in separately in Subscriptions and run the authorized workflow in execute mode. Native refresh requires supported macOS credential isolation and a recognized provider response. An unfamiliar Claude slash menu or quota panel leaves fields unknown. Strict routing uses the provider’s supported included-usage evidence. Codex auto-reload remains unknown in the native projection. Opening Workspace, reading the console, and computing a routing advisory use only local state. Provider execution still needs a scoped approval. See [native subscription usage](native-subscription-usage.md) for the refresh command and provider details.

For browser and iOS test handoffs, use the [browser testing instructions](browser-testing.md) or the [iOS Simulator testing instructions](ios-simulator-testing.md) bundled in the installed toolkit.
