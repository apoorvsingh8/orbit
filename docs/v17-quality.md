# Check a candidate and verify a repair

Use `quality.*` through the [shared command transport](v17-contract.md). The operator chooses a check and exact source files. Project OS copies those files to a private disposable directory and issues a receipt for that revision. It leaves the checked source unchanged. The approval grants one check, with no authority to edit, merge, publish or run an arbitrary command.

| Profile | Evidence | Runtime |
| --- | --- | --- |
| `python-build` | UTF-8 Python compilation, bytecode digest per source or syntax failure with line number | macOS or Linux |
| `web-smoke` | Static HTML title, body text and nonempty local files referenced by script, image and link tags | macOS or Linux |
| `python-tests` | Compilation, unittest discovery, a positive test count and optional operator-authored function probes | macOS with an available sandbox |

Every profile compiles scoped Python and checks scoped HTML. The build requires a Python file. Web smoke requires an HTML file. Its receipt gives structured preview evidence only. It does not run JavaScript, fetch external assets, take a screenshot or establish browser behavior. Use separate browser acceptance for interactions and rendered layout. The Windows console can show unavailable profiles. Linux execution of candidate Python code is unavailable.

## Run from a disposable workspace

From the toolkit checkout, this example uses the CLI to prove failure, repair and fresh verification. It creates and removes a temporary workspace. Existing workspaces keep their policies. When applying this flow elsewhere, use an operator-reviewed policy with tool `quality`, one slot, ten seconds per dispatch, and enough remaining dispatches. Preserve other tools and budgets when editing a policy.

```sh
python3 -B - <<'PY'
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
import itertools, json, subprocess, sys

with TemporaryDirectory() as temp:
    cli = [sys.executable, "-B", str(Path.cwd() / "project-os"), "--root", temp]
    subprocess.run([*cli, "init", "qa-demo"], check=True, stdout=subprocess.DEVNULL)
    ids = itertools.count()
    def command(action, **payload):
        request = {"action": action, "request_id": f"qa-{next(ids)}", "payload": payload}
        result = subprocess.run([*cli, "command"], input=json.dumps(request),
                                text=True, capture_output=True)
        envelope = json.loads(result.stdout)
        assert envelope["ok"], envelope.get("error")
        return envelope["result"]

    command("governance.policy", mode="approved", tools=["quality"], max_dispatches=2,
            limits={"slots": 1, "tokens": 0, "cost_microusd": 0, "wall_seconds": 20})
    spec = {"profile": "python-build", "files": ["app.py"]}
    for run, source in [("first", "value = ("), ("second", "value = 3")]:
        Path(temp, "app.py").write_text(source)
        preview = command("quality.preview", **spec)
        grant = command("governance.request", id=f"grant-{run}", scope=preview["scope"],
                        estimate=preview["estimate"], max_runs=preview["max_runs"])
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        command("governance.approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expiry)
        receipt = command("quality.run", run_id=run, grant_id=grant["id"],
                          revision=preview["revision"], **spec)
        gate = command("quality.gate", run_id=run)
        assert gate["passed"] == (run == "second")
        print(run, receipt["status"], receipt["gaps"])
        spec["retest_of"] = run
PY
```

## Set the question before running the check

`quality.list {}` describes platform support. The executable worker hash is checked during preview, run and verification. A host that denies the sandbox can still report macOS platform support. Actual sandbox initialization must succeed before importing any candidate code.

The following example is a `quality.preview` payload for a standalone check on macOS. The operator supplies a root `test*.py` file and a real `app.py` function. The parent holds the expected answer outside the candidate process. A weak test suite that passes an incorrect answer still fails the independent comparison.

```json
{
  "profile": "python-tests",
  "files": ["app.py", "test_app.py"],
  "assertions": [{"path": "app.py", "contains": "def total("}],
  "probes": [{"function": "total", "args": [104, 52], "expected": 156}]
}
```

- Use an optional `proposal` object with `id` and `digest` from `repository.propose` to check the private worktree. Without it, checks use the selected workspace. Include every changed file and required dependency. The revision hashes sorted file names and source digests. The approval also binds the project, workspace, proposal, check settings, interpreter version and worker hash.
- Scope one to 32 unique regular files, at most 256 KiB each and 1 MiB total. Use relative, nonhidden slash-separated names consisting of ASCII letters, digits, underscores, dots and hyphens. Each component starts with a letter, digit or underscore. Supported suffixes are `.py`, `.html`, `.js`, `.css`, `.svg`, `.json`, `.md` and `.txt`. Links, parent traversal and deleted inputs are unsupported.
- Assertions check literal UTF-8 bytes. Each of up to 32 entries names one scoped file and a nonblank substring of up to 512 characters. A substring check establishes presence only.
- For `python-tests`, supply a root test file and use unittest discovery conventions. Zero tests, skips and expected failures do not qualify. Up to four optional probes each invoke one public function in the scoped `app.py` in a fresh sandbox. Use at most eight positional arguments and one expected result, each a string of up to 512 characters, a JSON boolean, null or a safe integer. The parent checks the exact JSON scalar digest. Both direct checks and reviewed orchestration policies support probes.
- Build and static inspection use a pinned stdlib worker in isolated Python mode. Candidate imports run only after a deny-by-default macOS sandbox allows reads of the disposable copy and runtime libraries. Each unittest invocation receives one private writable TMPDIR for test-created temporary directories and SQLite databases. The interpreter loads standard-library SQLite before confinement and grants metadata access on the scratch directory’s exact ancestors for SQLite path checks. Source files remain read-only. The parent removes the entire disposable directory after the run. Independent probes receive no writable scratch space. The worker receives a minimal environment, a four-second CPU limit per process, bounded output and a shared nine-second execution deadline inside the ten-second reservation. No shell, environment overlays, credentials, install steps or endpoints are accepted. Use synthetic inputs. The local receipt retains assertion text for independent rechecking and excludes subprocess logs. Digests are integrity checks, not secret storage.

## Decide whether to release

`quality.status {"run_id":"first"}` reads the historical receipt. `quality.gate` takes the same payload and checks its digest against the settled governance run, re-reads the scoped files, verifies check coverage and probe results, and re-evaluates literal assertions. It starts no candidate code. Compare the returned revision, proposal and evidence digest with the intended delivery. A previous pass becomes stale after a source change. Missing or uncertain outcomes cannot pass. Tampered receipts are rejected.

A failed check returns short `gaps`, structured `checks` and suggested `repairs` with paths, base revision and `retest_of`. Review the cause and edit separately. Preview a changed candidate with the failed run ID as `retest_of`, unchanged profile, paths, checks and test file hashes. Use a new approval and run ID. A blocked sandbox or worker requires environment review. Ambiguous attempts hold capacity for reconciliation. Retry an identical command request ID to read its previous outcome without launching another worker.

Bind the passing run ID to the proposal in `repository.review` for verification at review and merge. A QA pass applies only to the supplied checks. It cannot establish the completeness of worker-written tests or authorize release. The independent acceptance suite covers broader behavior.

Run the real subprocess suite explicitly in a host that permits the macOS sandbox.

```sh
PROJECT_OS_TEST_QUALITY=1 python3 -B -m unittest discover -s tests -p 'test_v17_quality.py' -v
```

## Optional offline Chromium interaction

Use this check for an operator-selected static site with synthetic content on macOS. Keep the usual `web-smoke` profile and supply a `browser` scenario on both `quality.preview` and `quality.run`. The browser component is disabled by default. Omitting `browser` keeps the static behavior described above.

```json
{
  "profile": "web-smoke",
  "files": ["index.html", "script.js"],
  "browser": {
    "entry": "index.html",
    "steps": [{"text": "Start"}, {"click": "save"}, {"text": "Saved"}]
  }
}
```

1. The local administrator selects a trusted Chromium Headless Shell installation in a dedicated directory. Set `PROJECT_OS_CHROMIUM_SHELL` to the absolute path of the regular executable named `chrome-headless-shell` and `PROJECT_OS_CHROMIUM_SHA256` to its independently verified lowercase SHA-256. These are environment settings for the process hosting Project OS. A browser path or hash supplied in a command is rejected. Keep the installation and its runtime libraries outside the workspace and protected from editing. No automatic downloads or profile discovery occur.
2. Check `quality.list` for `browser_configured`. This reports host configuration only. Preview verifies the binary digest. The command requires macOS `sandbox-exec` and a shell capable of single-process headless operation and a DevTools pipe. Browser checks remain unavailable on Windows and Linux. A requested browser check never falls back to a static pass.
3. Choose an in-scope HTML entry point. Supply 1–12 steps ending in a text assertion. A text step checks the rendered body for a case-sensitive substring of up to 128 characters. A click step requires one enabled target identified by `data-testid`, scrolls it into view, verifies the center is reachable, and sends mouse events. Test IDs allow 1–64 ASCII letters, digits, underscores or hyphens. The operator cannot pass executable expressions, a URL or launch flags. Use a new preview and grant if any step changes.
4. Inspect the browser check for the completed step count, served paths and final 1024 × 768 PNG digest. The PNG and profile are discarded. A missing result, page exception, detected content-policy violation or out-of-scope request prevents a successful verdict. Sandbox startup failure or timeout blocks the run. Retests require the original scenario and a changed source revision. The gate rechecks the configured browser digest and source revision.

The probe runs the approved HTML and JavaScript in a disposable profile with a macOS policy denying network access, process forks and writes outside the temporary directory. The controller sends in-memory assets to a synthetic origin through a private pipe. No local server, external network, live application, credentials or user browser session is needed. The browser uses one process inside the OS sandbox. Limit use to reviewed local test content and a trusted browser installation. This check does not exercise an application backend, a full user journey outside the scenario, or a production deployment.

To run the opt-in Chromium fixtures after configuring the pinned executable, use the following command.

```sh
PROJECT_OS_TEST_QUALITY=1 PROJECT_OS_TEST_QUALITY_BROWSER=1 python3 -B -m unittest discover -s tests -p 'test_v17_quality.py' -v
```
