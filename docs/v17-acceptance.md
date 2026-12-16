# Independent v1.7 acceptance

Run the installed transport and bounded repository acceptance on a POSIX host with Git and loopback sockets. The tests work in disposable workspaces and a private bare Git repository. They require no provider account.

```sh
PROJECT_OS_V17_ACCEPT=1 \
  PROJECT_OS_CANDIDATE_ZIP=/path/to/reviewed.zip \
  PROJECT_OS_CANDIDATE_SHA256=trusted_checksum \
  python3 -B -m unittest discover -s tests -p 'test_v17_accept*.py' -v
```

When a checksum-pinned ZIP is supplied, setup runs from the extracted candidate and commands run from the installed archive. A checkout rehearsal builds a disposable ZIP from the current payload rules. Report the completed archive checksum separately from a rehearsal.

| Gate | Evidence |
| --- | --- |
| Installed commands | Browser and CLI reach the same live namespaced reads. Workspace selection remains bound to an enrolled project. |
| Authority and Git | A scoped private diff leaves the initial branch and local target unchanged. Self-review, a wrong digest, path escape and missing approval are denied. An independent review binds the exact merged commit. Request replay leaves the commit unchanged. An explicit private local mirror push matches that commit. |
| Independent quality | A real compiler rejects invalid source. A separately authorized retest on repaired bytes passes. Changed source invalidates the existing verdict. |
| Natural-language build | A single goal creates a repository workflow with concrete research, design, backend, frontend, QA and release evidence. Mixed-provider sessions must show genuine approved dispatches and hash-bound results. |
| Rendered application | Behavioral QA uses throwaway synthetic entries, invalid input, exact-cent checks, browser reload, and restarts against the same database. This probe runs a generated app with Chromium and a disposable profile. |

The generated expense app and its notes must come from the approved workflow. Do not seed a completed app, dispatch transcript, outcome, or review into the workspace. A transport fixture can prove request handling and must be labeled as such. The mixed-provider release evidence requires real scoped Codex and Claude subscriber turns from the frozen ZIP on included quotas. OS04 verifies existing account routes and paid fallback safeguards. QA reads sanitized provider metadata, selected local evidence and isolated workspace state. Chromium requires Node.js 22+ and `PROJECT_OS_V17_CHROMIUM` set to a local Chromium binary. The browser probe blocks external hostname resolution and contacts the app and DevTools over loopback.

## Live mixed-provider finish gate

The authorized run coordinator uses the goal and scope from `tests/test_v17_accept_live.py` and retains the actual installed payload and a disposable project workspace. Before authorizing the merge, run the independent probe against the privately reviewed proposal with the exact candidate pin and `PROJECT_OS_V17_EVIDENCE` naming its private evidence manifest.

```sh
python3 -B tests/test_v17_accept_live.py --pre-release
```

The probe writes `os08-pre-release.json` beside the manifest only after the candidate passes randomized API and rendered browser checks. It launches the candidate in a macOS sandbox with no outbound network, read access to copied deliverables, and writes limited to a private runtime. The independent gate runs against the retained merge and verifies the proposal and quality digests, timing of release authorization, verified private mirror Git object, and both native session outcomes. It repeats the app checks on the merged copy.

```sh
PROJECT_OS_V17_LIVE_ACCEPT=1 \
  python3 -B -m unittest discover -s tests -p 'test_v17_accept_live.py' -v
```

This live acceptance command inspects retained evidence and runs the generated app. It submits no model turn. Without a retained qualifying live run, record the installed acceptance and mixed-provider acceptance as separate results.
