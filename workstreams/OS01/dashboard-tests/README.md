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
