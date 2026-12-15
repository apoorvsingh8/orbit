# Quickstart

This walkthrough creates a disposable workspace, takes a task from blocked to ready, completes it with a local artifact, and displays the result in the dashboard. The demo runs in monitor mode and uses no external service.

Run the commands from the Project OS checkout in a POSIX-compatible shell. Keep the same shell open so the workspace path and claim values stay available.

## 1. Prepare a scratch workspace

Confirm Python 3.10 or newer and check that the launcher runs.

```sh
python3 --version
./project-os --version
./project-os --help

DEMO_WORKSPACE="$(mktemp -d)"
./project-os --root "$DEMO_WORKSPACE" init quickstart
```

`--root` selects the project workspace. The CLI creates its local state under `.project-os/`. For an existing directory, use `adopt` to intentionally add project state. See [operations](operations.md) for setup and workspace management.

## 2. Define two tasks

Create a draft task and a review task that depends on it. Register a local operator identity for the demo.

```sh
./project-os --root "$DEMO_WORKSPACE" task add draft "Write the project brief"
./project-os --root "$DEMO_WORKSPACE" task add review "Review the project brief" --depends-on draft
./project-os --root "$DEMO_WORKSPACE" agent register local-reviewer
./project-os --root "$DEMO_WORKSPACE" monitor
```

In the JSON output, `draft` has `"ready": true`. The review is pending with `"ready": false` until the draft is completed. Registering a worker gives the ledger an identity to assign.

## 3. Claim, record, and complete the work

`assign` creates a claim tied to the current assignment. Use that exact claim for heartbeat, evidence, and completion. The commands below read the claim from the CLI's JSON using Python's standard library.

```sh
DRAFT_CLAIM="$(
  ./project-os --root "$DEMO_WORKSPACE" assign draft local-reviewer |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["claim"])'
)"
printf '# Project brief\n\nA small, local example.\n' > "$DEMO_WORKSPACE/brief.md"
./project-os --root "$DEMO_WORKSPACE" heartbeat draft --claim "$DRAFT_CLAIM"
./project-os --root "$DEMO_WORKSPACE" evidence draft brief.md --claim "$DRAFT_CLAIM"
./project-os --root "$DEMO_WORKSPACE" complete draft --claim "$DRAFT_CLAIM"
./project-os --root "$DEMO_WORKSPACE" monitor
```

The monitor now shows `draft` as completed and `review` as ready. Evidence uses paths relative to the workspace. Completion checks that the artifact still matches the recorded digest.

To finish the demo, record the review as a separate artifact.

```sh
REVIEW_CLAIM="$(
  ./project-os --root "$DEMO_WORKSPACE" assign review local-reviewer |
    python3 -c 'import json, sys; print(json.load(sys.stdin)["claim"])'
)"
printf '# Review\n\nChecked that the brief has a heading and a summary.\n' > "$DEMO_WORKSPACE/review.md"
./project-os --root "$DEMO_WORKSPACE" evidence review review.md --claim "$REVIEW_CLAIM"
./project-os --root "$DEMO_WORKSPACE" complete review --claim "$REVIEW_CLAIM"
./project-os --root "$DEMO_WORKSPACE" resume
```

Both tasks are now completed. `resume` replays the workspace event journal and shows the recorded paths and digests.

## 4. Inspect the dashboard

Run one service tick in monitor mode, inspect the JSON projection, then start the dashboard.

```sh
./project-os --root "$DEMO_WORKSPACE" service tick --mode monitor
./project-os --root "$DEMO_WORKSPACE" dashboard --json
./project-os --root "$DEMO_WORKSPACE" host-sync activity --cached
```

```sh
./project-os --root "$DEMO_WORKSPACE" dashboard --port 8765
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765). If the port is in use, pass another port and open the updated loopback address. Stop the server with Ctrl+C.

- **Tasks** shows both completed tasks. Open either task for its evidence.
- **Desktop sync** shows runtime and persisted activity coverage. This workspace has no registered Codex thread and its activity source is disabled. `--cached` reads the projection without polling.
- **Queue**, **Automation**, and **Missions** show their workspace records as you add them.

## 5. Optional prepare a mission for review

A named policy fixes the artifact path, acceptance rule, worker, and resource estimate. This example compiles a proposal for a fictional JSON summary using a placeholder local model. It stops at proposal review, before approval or execution.

```sh
cat > "$DEMO_WORKSPACE/summary-policy.json" <<'JSON'
{
  "schema_version": 1,
  "agent": "local-reviewer",
  "provider": "ollama",
  "model": "example-model",
  "timeout_seconds": 30,
  "estimate": {
    "cost_microusd": 0,
    "tokens": 500,
    "wall_seconds": 30,
    "slots": 1
  },
  "max_repairs": 0,
  "artifact": "outputs/summary.json",
  "acceptance": {
    "type": "json",
    "required": {"summary": "string"},
    "outcome": {"field": "summary", "equals": "Quickstart example"}
  }
}
JSON
./project-os --root "$DEMO_WORKSPACE" mission policy add summary "$DEMO_WORKSPACE/summary-policy.json"
./project-os --root "$DEMO_WORKSPACE" mission start summarize --policy summary 'Produce the approved demo summary.'
./project-os --root "$DEMO_WORKSPACE" mission show summarize
./project-os --root "$DEMO_WORKSPACE" mission list
```

The proposal records the exact scope and its digest. The list shows the mission awaiting approval. Read the [missions guide](missions.md) for provider configuration, exact-plan approval, verified publication, and recovery. See [examples](../examples/) for additional starting points.

## Run the full mission offline

The inventory example exercises approval, execution, repair, and publication in a temporary workspace with a scripted provider. It needs no Codex installation or model credentials.

```sh
python3 -B examples/offline_mission.py
```

The first count fails its acceptance check. An approved repair passes, then the dependent brief receives the verified count. The script checks both published files against their recorded digests. It removes the temporary workspace on exit. Pass `--keep` to retain the files and inspect the receipts locally.
