# Open a task, approval, or result from chat

Ask Orbit for a link when you want to inspect a particular item in the dashboard. For example, “Open the pending approval for this request, then wait for my decision.” The returned link opens the selected project and the resolved record. Use the dashboard's separate action to approve, verify or edit. Opening the link gives no execution authority.

## Get a local link

Use the full installed launcher path and the workspace path from setup. For a custom toolkit, add `--install-dir "$install_dir"`. Use `projects list` from the current root and pass `--project ID` to `link` for a connected peer. Verify the project and target before sharing. Avoid composing links from a path, runtime URL, or display title. Use the exact ID returned by Orbit.

```sh
python3 "$orbit_cli" --root "$workspace" link task draft --install-dir "$install_dir"
```

If you completed the [disposable quickstart](quickstart.md#reproduce-the-basics-in-a-disposable-workspace), `draft` already exists. The command prints a Markdown link using the actual loopback port. It can start the target workspace's installer-managed dashboard when needed. Open the returned link yourself. Add `--no-start` to require a dashboard that is already available, or `--json` to get structured `kind`, `id`, `project_id`, `url`, and `markdown` fields for an agent integration. Run `link --help` for the full argument list. This command needs the managed dashboard. If your platform only supports the [foreground dashboard](../workstreams/OS02/PORTABILITY.md), open it and navigate to the record with its ID.

| Link | Use the exact ID of |
| --- | --- |
| `link task TASK_ID` | A workspace task. For a task in a plan, supply `--parent PLAN_ID`. |
| `link approval GRANT_ID` | A governance grant request. A plan's approval and a worker's execution grant are separate. |
| `link decision QUESTION_ID` | A governance question. For a specific workflow decision use `--parent WORKFLOW_ID`. |
| `link deliverable JOB_ID --parent PLAN_ID` | A currently verified plan artifact. |
| `link evidence RUN_ID` | A verified artifact or quality check from a supported governed run. |
| `link thread CATALOG_ID` or `link session SESSION_ID` | A workspace catalog item or registered managed session. Use the Orbit ID from that record. |
| `link onboarding` | Setup guidance for the selected workspace. |

To inspect an actual pending execution grant, substitute its exact ID from the [command result](commands-v1.md#review-and-run) in the next example. Open **Inbox** to find pending approvals in the dashboard.

```sh
python3 "$orbit_cli" --root "$workspace" link approval "$grant_id" \
  --install-dir "$install_dir" --no-start --json
```

A deliverable link can open the exact verified preview. A quality evidence link can open the exact check receipt. A governed artifact evidence link shows the verified artifact's identity and status. A workflow decision link shows the question and opens its parent conversation.

## Open a board or a filtered view

Use **Kanban** in the sidebar or the mobile **Menu**. For a board link, open the intended project directly using its verified dashboard URL and use the fragment `#tasks/board` or `#tasks/board/review`. The list and dependency views use `#tasks/list` and `#tasks/graph`. Search text stays local to the page. Verify the selected project and expected cards in a fresh tab before sharing. Use `link task TASK_ID` for an individual task with a project-bound identity.

## Check the target before acting

1. Confirm the dashboard shows the expected project and record. Inspect the original goal or request if the item title is ambiguous.
2. For an approval, review the current digest or revision, scope, route, limits, and expiry. If someone changed it since review, return to the current request and evaluate it again.
3. Return to your original agent conversation. Ask it to re-read the workspace and item after you edit or decide in the dashboard. Confirm its next action follows the decision now recorded.

Links contain record identifiers and a workspace fingerprint. The dashboard returns focus to the item on reload or history navigation when the link is still current. An invalid, removed, superseded, or wrong-workspace link is unavailable and leaves the current project selected. Reopen the intended workspace and get a new link for the current record. Use `resume`, `monitor`, or the command reference if you are working without the browser. A loopback link points to the dashboard listening on your machine. Give a collaborator the exact workspace and item IDs and a redacted evidence summary so they can reopen their own view.
