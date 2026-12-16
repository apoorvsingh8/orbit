# Command center verification

Run `node --test workstreams/OS01/dashboard-tests/command-center.test.cjs` from the checkout root. This exercises the browser command client with synthetic HTTP replies. It checks same-request retries, scope isolation for unconfirmed intent, and denial when the server returns a different project.

## Installed browser walkthrough

Build the candidate ZIP with `python3 -B scripts/build-onboarding-zip.py --working-tree --output <new-local-zip>`. Extract it separately from a disposable workspace. Run the extracted `setup.py` with `--workspace <new-workspace> --install-dir <new-install> --plans none --port 0 --no-browser`. Use the returned loopback URL.

1. In Settings, choose **Show authority and usage**, then **Apply offline fixture policy** for the new propose-only workspace. This deliberately permits one fixture dispatch with one slot, 30 seconds, zero tokens, and zero spend. A separate exact grant is still required.
2. In Orchestrator, select **Offline fixture** and draft a goal such as `Write a Markdown report to reports/zip-review.md containing "Portable fixture"`. Review the tasks, route, and acceptance checks. Choose **Approve plan**.
3. Choose **Review execution scope**, then **Request execution grant**. In Inbox, inspect and approve the fingerprint-bound grant. The draft and both approvals produce no artifact.
4. Return to Orchestrator and choose **Execute approved work**. Confirm the candidate awaits verification and Deliverables has no receipt for it. Choose **Verify and publish artifact**.
5. Open Deliverables, choose **Open verified preview**, and compare the displayed SHA-256 against the workspace file. Reload and confirm the receipt persists. View Jobs and their prerequisite stages under **Tasks → Dependencies**.
6. Stop the disposable dashboard with the installed wrapper's `dashboard stop --workspace <fixture>` command.

The browser uses the scope and estimates returned by `parallel.preview`. It matches grants to those exact values and sends their IDs when executing. It keeps command IDs in the tab and clears success-only form state from the server projection. A transport failure offers a same-ID retry and receipt inspection. If the server reports unfinished intent, the UI holds further commands for that workspace until the receipt shows completion.

The browser exposes workspace-relative artifact paths and the bounded verified preview returned by `planning.artifact`. Live provider calls, remote monitor provisioning, provider-assisted plan expansion, and delivery through external notification connectors are outside the offline walkthrough. Configure providers and remote monitoring through the documented operator interfaces.

For integration, see [commands v1](../../../docs/commands-v1.md). Run the repository's offline suite with `sh scripts/test-offline.sh`.

## Coverage and operator boundaries

The Chromium walkthrough also checks the 320 px Inbox and Deliverables views, keyboard submission, direct Agents and Inbox links, the task dependency stages, daily job metrics, project-local note search, template creation, local backup and separate-slot restore, redacted handoff export, and recording and answering an Inbox question. The offline artifact is synthetic. Check provider readiness and governance policy before selecting a provider-backed route for real work. An unavailable backend, forbidden command, or unconfirmed outcome stays visible as a blocked action or status message.

## Opt-in controls

Run `node --test workstreams/OS01/dashboard-tests/*.cjs` for the command and settings tests.

- **Capabilities.** Enable one discovery source for a specific provider, refresh the local inventory explicitly, and turn it off. Verify that the browser removes the disabled source's observations. Host metadata uses the scoped import action. For a bundled tool, preview exact arguments, request a one-run grant, inspect that grant in Inbox, and run only after approval. Confirm the bounded result and digest. The workspace policy must allow the matching `mcp-tool` or `plugin-tool` tool ID.
- **Knowledge.** Register a fixture worker, add a note for that reader, and create a workstream checkpoint. A mission memory preview produces only the checkpoint ID and digest for the selected inputs. Copy the resulting `memory_context` fields into the mission draft. An approved provider-route job can receive its previewed checkpoint through a new planning revision. Inspect the new digest and review the revision before accepting it.
- **Settings.** Enable delivery for a disposable local receiver and verify the status across reload. The receiver and environment reference are absent from public delivery status. Disable delivery from the same page. With a legacy server, use the copyable setup request with the existing workspace operator.
- **Read-only monitoring.** Generate the credential in Settings, copy it once, and confirm the copy control disappears. Reload, read monitoring status, and revoke the credential. The raw credential is never placed in a command request or browser storage. Remote access runs on the separate HTTPS monitor with operator-managed certificates and allowed clients.

Use a disposable install for integration checks. Use synthetic capability observations, tool inputs, worker notes, receiver targets, and monitoring credentials. The Web UI test does not need a provider account or an external receiver.

## v1.7 conversation and release

Run the browser unit tests with `node --test workstreams/OS01/dashboard-tests/*.test.cjs`. The evidence tests cover active-view revalidation after a share is revoked, exclusion of excerpts from command history, and delayed responses after switching projects.

For a disposable workflow with a clean Git repository, register eligible planning and execution workers and configure a matching check profile. A synthetic provider transport can drive both worker routes without inference. In Orchestrator choose **New conversation**, send a goal and answer the open question. Open **Specify repository scope and routes** to inspect the baseline, suggest a team, or edit the file scope and models. Add an assertion if needed. Save the scope and inspect the reviewed file digests before authorizing. The live connection refreshes saved workflow messages and the activity view as state advances.

Use **Advance workflow** to drive bounded execution when an execution service is unavailable. For a repair check, use a fixture whose first edit fails a literal assertion and whose second edit passes it. Verify both independent check receipts and one repair attempt. Review the exact candidate diff and authorize release with the independent reviewer. Advance the workflow and verify that **Completed** and **Merge** appear, that the repository contains the expected change, and that its working tree is clean.

Repository Review has an optional browser scenario for configured `web-smoke` checks. Hosted branch publication, draft pull request, independent review, and protected merge each have a separate confirmation. Use local fixtures for release testing when external GitHub effects are out of scope.

## v1.8 agent workspace

Use the writable loopback dashboard for a disposable project. Seed two managed workflows and a project question with synthetic text. Seed subscription metadata or enter a manual snapshot in Settings. For independent checkout instructions, see [browser testing](../../../docs/browser-testing.md). See [iOS Simulator testing](../../../docs/ios-simulator-testing.md) for native app test instructions.

1. Open the bare dashboard URL and confirm **Workspace** opens. Select one run, then choose **Compare** for the second. Check both saved transcripts and their distinct related-thread lists. At a wide viewport, confirm the panes share a row. At 320 CSS px, confirm they stack and the document has no horizontal overflow.
2. In the selected thread's **Organize thread** controls, save a display title. Search for that title, then reload to confirm it persists. Clear the display title and save to restore the generated title. Pin and snooze a thread. Verify the corresponding filters and that the snoozed decision leaves **Needs your input**.
3. Open the synthetic project question from **Needs your input** and post its answer. Confirm the answer appears and the open decision clears. Open a managed worker to view native evidence and use its existing **Preview session steering** control when supported. An adopted session shows metadata only. A preview requires a separate governed grant before dispatch.
4. Open **Subscription quotas**, edit reserved quota, and reopen Settings to verify the saved value. Record a manual 0% reading. Manual observations appear in the account view without granting automatic routing authority.
5. In Orchestrator, review a new-file scope and set up primary workers. Open **Automatic continuity** and bind a distinct alternate worker on the other provider. Select both local account IDs and exact models, enter optional quota estimates, and choose whether to allow switching before exhaustion. Save the scope and review the exact account, worker, model, estimates, near-limit choice, and digest before execution approval. Reload and confirm the review still matches. This browser check can stop before dispatch and needs no model account.
6. Switch between disposable projects while reading a conversation. Check that the second project shows only its own threads and never displays delayed messages from the first project. Run `node --test workstreams/OS01/dashboard-tests/*.test.cjs` to verify request fencing and comparison selection programmatically.

For continuity execution and strict quota boundaries, run `python3 -B -m unittest workstreams.OS06.test_orchestrator workstreams.OS07.test_subscriptions -q`. These suites use synthetic provider evidence and exercise exact approval, default waiting, near-limit opt-in, and outcome fencing.

## Orbit branding smoke check

Start a disposable Orbit install and open its loopback dashboard in Chrome.

- Confirm the page title and sidebar wordmark read **Orbit by Keel Labs**, and the shared `orbit.svg` loads in the dashboard and is declared as the favicon. The Orbit wordmark should return to Workspace.
- At 320 CSS px, open the mobile menu with the keyboard and choose Settings. Confirm the menu closes after navigation, Coding plans is usable, and the document has no horizontal overflow.
- On the dedicated monitor, verify the Orbit mark, the accessible Monitoring token label, and the Connect button. A trusted local HTTPS fixture should serve `/orbit.svg` as `image/svg+xml` with the same bytes as the dashboard mark. Keep monitor access checks on the dedicated HTTPS server.

## Keel theme smoke check

Open a disposable dashboard and a dedicated monitor in separate fresh browser origins. Each starts in dark mode. Use the keyboard to select **Switch to light mode**, reload to confirm light persists, and switch back to dark. Verify the Orbit and Keel marks, Inter in the rendered interface, and requests for the font and theme assets from the same origin. Try a 320 CSS px viewport in both themes. Check the dashboard menu and Settings, and verify the monitor's Connect control remains 44 px high. Run `node --test workstreams/OS01/dashboard-tests/*.test.cjs` for dark default, persistence, accessible control labels, and the storage-denied fallback.

## Component and concision pass

In a disposable project with two sample workflows, use the keyboard to open a thread and compare the second. Verify that only true actions get button affordances, organizer disclosures stay open after pinning, and each answer field points to its own workflow question. Confirm a decision submitted from Workspace shows its saved answer. On Inbox or another operational page, open **Workspace health** with the keyboard and confirm the service and sync details are available. In Chrome at 320 CSS px, open the menu and select Settings. Confirm it closes, no route overflows horizontally, and theme choice survives reload. Check the isolated monitor at 360 CSS px.
