# Troubleshoot Orbit

Start with the exact failing action, the workspace ID, and whether you reached it from your agent, CLI, or dashboard. Use the [version and status commands](#check-your-installation) to confirm which copy you are using.

| Symptom | Check and recover |
| --- | --- |
| Setup opened the toolkit as the project | Run `setup.py` from the extracted toolkit and pass your real project directory with `--workspace`. Keep the toolkit installation separate. |
| An existing project contains customized agent instructions | Read the preservation or collision result. Keep the authored files and merge selected guidance after review. Reopen the project in the agent after adding a missing skill. |
| Dashboard URL is missing, changed, or stopped | Use the installed `setup.py dashboard status --workspace PATH` on macOS or Linux. If stopped, use `dashboard open`. On Windows, rerun the printed foreground command. Use the URL the process reports. |
| Browser loads the wrong project or link | Compare the workspace ID with the setup result. Reopen the exact workspace and ask for the item ID or a [new link](dashboard-links.md). Check the project selector before a decision. |
| Browser reads work, but a change is unavailable | Check that you opened the installed dashboard from setup. Use its original loopback URL, then check the workspace and current authority. The standalone dashboard can run read-only. |
| An approval is rejected or has expired | Review the current digest or revision, exact scope, and expiry. If edited since approval, review and approve the new revision. Keep the old receipt for context. |
| Project is missing from the selector | Check `projects list` and both setup receipts. Confirm both projects use the same installation, have unique IDs and participate in discovery. Review a standalone choice before using `--discover`. |
| Model is listed but unavailable | Compare `team --models` with `team --status` on macOS. Model discovery is separate from route authorization. Inspect the exact ID, chosen plan, policy and remaining allowance. |
| Backlog appears stuck | Read `backlog status` and `team --queue-status`. Check dependencies, overlapping scopes, missing approvals, pause state and whether a returned candidate still needs review. Inspect all staged work before resuming the queue. |
| Worker route is unavailable | Confirm the selected CLI, exact model, registered worker and capability for that platform. Check fresh account or quota evidence for a managed subscription. Use the manual path or review a supported alternate route before dispatch. |
| Work stopped after dispatch | Inspect the run and receipt and check whether the intended effect already exists. An uncertain run needs reconciliation before another attempt. |
| The artifact is missing or differs | Open the artifact record and inspect verification. Review a staged candidate before publication. If the bytes changed since verification, run a new check on the new revision. |

## Check your installation

Use your saved `install_dir` and `workspace` rather than guessing a path. These commands report state. Installation verification checks that the selected release matches its recorded digest.

```sh
python3 "$install_dir/setup.py" installation verify
python3 "$install_dir/orbit" --version
python3 "$install_dir/orbit" --root "$workspace" monitor
```

For a managed dashboard on macOS or Linux:

```sh
python3 "$install_dir/setup.py" dashboard status --workspace "$workspace"
```

On Windows use `python` and check the foreground dashboard terminal. If verification fails, preserve the workspace and use [the verified update or rollback procedure](onboarding.md#repeat-setup-or-update-safely).

When reporting an issue, include the Orbit version, operating system, action and item ID, expected and observed result, and a redacted error or receipt. Leave credentials, private transcripts, and unrelated project files out of the report. [Privacy and limits](privacy-and-limits.md) · [Operations](operations.md)
