# Review and deliver a repository change

Use a POSIX workspace initialized with Project OS and Git. It must have an ordinary local .git directory, a checked-out branch with at least one commit, trusted Git configuration and a clean tracked index and working tree. Ignore .project-os/ and keep it untracked. The only repository ID is `root`, resolved inside the selected project. Keep the workspace exclusive while integrating. The writer lock serializes this module's commands. It cannot stop external editors or unrelated Git clients.

Use the [commands/v1 envelope](commands-v1.md). Both the CLI and the loopback console invoke `project_os.repository.handle`. Reuse a request ID to recover the original mutation receipt. Use a new request ID for a new operation.

## Approval sequence

1. Call `repository.inspect` with `{}`. Capture the full `base` commit and `target` branch and check `clean`. Untracked files outside the requested paths are allowed. An untracked or ignored file occupying a new target blocks publication.
2. Call `repository.propose` with a unique ID, the exact base, worker identity, approved scope and an edits object. Each value supplies the complete replacement text or JSON null to delete a tracked file. Only edits come from worker output. The trusted controller or operator supplies all other fields.

   ```json
   {"id":"change-1","base":"<full inspected SHA>","worker":"coder-1","scope":["app.py","tests/test_app.py"],"edits":{"app.py":"answer = 42\n","tests/test_app.py":"from app import answer\nassert answer == 42\n"}}
   ```

3. Read `repository.show` with `{"id":"change-1"}`. Check the full unified diff, changed paths, provenance, branch, base and digest. Render the diff as plain text. The private clone and linked worktree under `.project-os/service/repository/proposal-change-1/` contain the candidate. Root files and refs remain unchanged. `repository.list` returns summaries without diff text or file hashes.
4. Run independent quality checks against the proposal by passing `proposal: {id,digest}` in the quality request. Include the resulting `run_id` in `repository.review`. This is mandatory for the orchestrator's `project-os-controller` worker. Manual operator review can omit it, in which case there is no automated quality claim. A supplied gate must verify the exact candidate and cover every changed path at review and again at integration. Only use manual review for deletions or other cases unsupported by the quality profile.
5. Call `repository.review` with `id`, `digest`, `decision` (approve or reject), a distinct `reviewer`, a UTC `expires` timestamp ending in Z within 24 hours, and the applicable `run_id`. To revoke an unused approval call `repository.revoke` with `id` and `digest`. Reviewer names are audit labels. Only trusted operators should control the CLI, console and private workspace state. Never give workers these transports or accept approval fields from generated text.
6. Call `repository.apply` or its alias `repository.merge` with `id` and `digest`. The approved operation stages only changed paths in the private worktree, verifies the exact staged paths, blob contents and modes, creates a single commit, fetches that object locally and fast-forwards the original branch. It checks the resulting HEAD and files. Retain the returned `commit`.
7. To undo, call `repository.rollback` with `id`, `digest`, exact merged `commit` and `confirm` set to `rollback`. This separate explicit authorization creates an inverse commit only on the unchanged clean target at that SHA. Remote copies remain unchanged.

## Delivery

- `repository.push` takes `id`, `digest` and `confirm` set to `push` after merge during the approval period. It creates a **private local bare repository** per proposal, pushes the candidate branch there once, verifies HEAD and returns the workspace-relative `push.remote`. It never accepts a remote parameter or pushes to origin.
- `repository.pr` takes only `id` and prepares title, body, head and base locally.

### Private GitHub delivery

Hosted operations are separate operator commands. They require an unexpired merged proposal, the exact reviewed working copy, one matching HTTPS origin for both fetch and push, and a private writable github.com repository. Use an operator-managed GitHub CLI in a standard system or Homebrew bin directory signed in through its local credential store. The module never takes a token, reviewer identity, shell command or URL in the hosted commands. A private repository's visibility, actions, access and GitHub account must be checked by the operator before opting in. Publication can start remote automation.

Each call supplies only `id`, `digest`, `repo` (canonical owner/name), and `confirm`. Replace SHA with the full local merged commit, N with the PR number returned by GitHub and REVIEW with the digest returned by remote review.

| Action | Exact confirmation | Effect |
| --- | --- | --- |
| `repository.publish` | `publish:owner/name@SHA` | Check remote base and branch absence, then push only the reviewed commit to project-os/ID using Git HTTPS and the gh credential helper. Check publication against the remote SHA. |
| `repository.github` | `create-pr:owner/name@SHA` | Open a draft PR with the exact published branch and original base. An operator can also publish the branch separately. |
| `repository.github_review` | `review:owner/name#N@SHA` | Check current protected branch rules, PR identity, approval decision, checks and refs. Save a local review digest. This never posts a review on anyone's behalf. |
| `repository.github_merge` | `merge:owner/name#N@SHA:REVIEW` | Recheck the recorded review and request a standard GitHub merge with the exact head SHA. Verify both merge parents. |

The operator or collaborators mark the draft ready and complete the independent review on GitHub. Only clean same-repository PRs targeting branches with enforced administrator protections, strict required checks, required approval and stale-review dismissal are eligible. Missing or unreadable protection evidence, force-push permission, explicit review bypass allowances, pending checks, changed refs, blocked PRs and changed review evidence prevent merge. Merge queues and ruleset-only configurations are outside this workflow. See [GitHub branch protection](https://docs.github.com/en/rest/branches/branch-protection), [required checks](https://cli.github.com/manual/gh_pr_checks) and [pull request merge parameters](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request).

Remote checks and writes are separate network operations. Git pushes never force. A concurrent branch creation can race the absence check. GitHub's merge request pins the head SHA. The base is checked before the request and against the resulting parents, with strict server-side protection required. Avoid concurrent ref or visibility changes. If publication, PR creation or merge is uncertain, inspect GitHub before taking any further action. Local rollback has no effect on GitHub. Offline tests use mocked GitHub responses and disposable local Git remotes.

## Limits and recovery

Use up to 32 exact ordinary paths, ASCII names without hidden components, bounded UTF-8 LF text and at most 256 KiB combined old and new bytes. Symlinks, hard-linked files, binary/control content, mode changes and unreviewed writes are refused. Keep secrets out of source and edits. Common key patterns are blocked but this is not a comprehensive secret scanner. Private clones contain history. Local commands and proposal records can contain code and diffs. Protect the entire workspace. Git hooks and global Git configuration are disabled for module Git calls. This is designed for trusted local repositories, not hostile local administrators, arbitrary Git configurations or untrusted execution in the checkout.

A conflict before integration leaves the original branch untouched. Refresh the base and submit a fresh ID for changed content. If an operation stops in `merging`, `rolling_back` or an uncertain delivery state, inspect the saved record, working tree, HEAD and destination before any manual recovery. Never blindly repeat a side effect. Private worktrees and receipts remain for review. No automatic cleanup or force-push occurs.

Run `python3 -B -m unittest discover -s tests -p test_v17_repository.py` for disposable Git checks. The installed loopback check is opt-in with `PROJECT_OS_V17_ACCEPT=1 python3 -B -m unittest discover -s tests -p test_v17_accept_workflow.py -k test_git`.
