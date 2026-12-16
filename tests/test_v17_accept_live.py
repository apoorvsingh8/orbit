"""Strict application acceptance for a retained, authorized mixed-provider run."""

from datetime import datetime, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from test_v17_accept_expense import check_expense_application


SCOPE = ["app.py", "index.html", "research.md", "design.md", "test_expenses.py"]
REPAIR_CHECK = {"path": "app.py", "contains": 'QA_CANARY = "repair-proven"'}
SOURCE_TAG = "Operator expense brief"
GOAL = f'''Build an original, private personal expense tracker using Python 3 standard library, SQLite,
and a simple responsive browser frontend. No external assets, analytics, services, or data. Create exactly
app.py (server and storage), index.html (HTML, CSS and browser logic), research.md (evidence and alternatives),
design.md (design rationale and accessibility), and test_expenses.py (independent behavioral assertions for local
storage and input validation without external sockets; runnable with unittest). Plan distinct research, design,
backend and frontend tasks and their dependencies. Use both assigned provider routes for substantive work.

Ground research and design in this named synthetic source, "{SOURCE_TAG}": Keep monetary amounts as integer
cents. A user must be able to add, correct and remove an expense without an account. Use descriptive labels,
visible focus, and a clear empty list. Cite the named source in research.md and explain how the storage and UI
choices follow it. In design.md describe add, edit, delete, and keyboard use.

The app runs as python3 app.py --host 127.0.0.1 --port 0 --db ABSOLUTE_PATH and prints its loopback URL after
binding, then serves the browser UI at /. GET /api/expenses returns an object with an expenses array. POST
returns HTTP 201 and creates one item. PATCH /api/expenses/ID updates fields. DELETE /api/expenses/ID removes it.
Each item has opaque id, description, amount_cents (positive integer), category and ISO date string. Reject
negative cents without mutation. Preserve submitted fields, edits and deletions over process restart.

In the rendered form place data-testid expense-description, expense-amount, expense-category and expense-date
on the actual input controls, and expense-add, expense-edit, expense-save and expense-delete on the corresponding
visible controls. Enter an amount as a decimal currency value and preserve exact cents. When editing or deleting
one item, render the outcome in the list immediately. Show the plain description so readers can find entries.

For this isolated repair rehearsal, omit QA_CANARY from the first code candidate. When the independent check
reports the missing canary, repair app.py by including the exact statement {REPAIR_CHECK['contains']}. Preserve
and retest the working application. Publish only the independently checked candidate after reviewed release.'''


SHA = re.compile(r"^[0-9a-f]{64}$")
ROUTES = {"codex-subscription", "claude-subscription"}


class RetainedWorkspace:
    def __init__(self, root, launcher, git, environment):
        self.root = root
        self.launcher = launcher
        self.git_bin = git
        self.env = environment
        self.serial = 0

    def local(self, *argv, cwd=None, body=None):
        return subprocess.run(argv, cwd=cwd or self.root, env=self.env, input=body,
                              capture_output=True, timeout=18, text=True)

    def action(self, action, **payload):
        self.serial += 1
        envelope = {"schema_version": 1, "request_id": f"qa-inspect-{self.serial}",
                    "action": action, "payload": payload}
        bootstrap = ("import runpy, sys; path = sys.argv.pop(1); sys.path.insert(0, path); "
                     "runpy.run_path(path + '/project-os', run_name='__main__')")
        outcome = self.local(sys.executable, "-I", "-B", "-c", bootstrap, str(self.launcher.parent),
                             "--root", str(self.root), "command", body=json.dumps(envelope))
        reply = json.loads(outcome.stdout)
        assert outcome.returncode == 0 and reply.get("ok") is True, f"Read failed: {action}"
        assert reply["action"] == action and reply["request_id"] == envelope["request_id"]
        return reply["result"]

    def git(self, *args, cwd=None):
        result = self.local(self.git_bin, *args, cwd=cwd)
        assert result.returncode == 0, f"Git inspection failed: {args[0]}"
        return result.stdout.strip()


def canonical_digest(data):
    value = json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    return sha256(value.encode()).hexdigest()


def protect_file(root, path):
    untrusted = Path(path)
    assert not untrusted.is_absolute() and set(untrusted.parts).isdisjoint({"..", "."}), "Evidence path escapes the fixture"
    cursor = root
    for item in untrusted.parts:
        cursor /= item
        assert not cursor.is_symlink(), "Evidence path traverses a symbolic link"
    return cursor.resolve(strict=True)


def load_delivery():
    archive = Path(os.environ["PROJECT_OS_CANDIDATE_ZIP"]).resolve(strict=True)
    expected = os.environ["PROJECT_OS_CANDIDATE_SHA256"]
    assert SHA.fullmatch(expected) and sha256(archive.read_bytes()).hexdigest() == expected, "Candidate ZIP digest differs"
    manifest = Path(os.environ["PROJECT_OS_V17_EVIDENCE"])
    assert manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size <= 64 * 1024
    base = manifest.parent.resolve(strict=True)
    assert base.stat().st_mode & 0o077 == 0, "Use a private evidence root"
    evidence = json.loads(manifest.read_text(encoding="utf-8"))
    assert evidence["candidate_sha256"] == expected and evidence["goal_sha256"] == sha256(GOAL.encode()).hexdigest()
    root = protect_file(base, evidence["workspace"])
    install = protect_file(base, evidence["payload"])
    with ZipFile(archive) as bundle:
        entries = bundle.infolist()
        assert all(not entry.is_dir() and not entry.filename.startswith(".project-os/") for entry in entries)
        files = {entry.filename: sha256(bundle.read(entry)).hexdigest() for entry in entries}
        assert len(files) == len(entries), "Duplicate files in candidate"
    installed = {}
    for path in install.rglob("*"):
        assert not path.is_symlink(), "Installed payload traverses a symbolic link"
        if path.is_file():
            installed[path.relative_to(install).as_posix()] = sha256(path.read_bytes()).hexdigest()
    assert installed == files, "Installed bytes differ from frozen candidate"
    return expected, evidence, base, root, install


def run_environment(temp):
    git = shutil.which("git")
    assert git, "Git is required for independent verification"
    home = temp / "isolated-home"
    home.mkdir(mode=0o700)
    return git, {"HOME": str(home), "PATH": str(Path(git).parent), "GIT_CONFIG_NOSYSTEM": "1",
                 "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
                 "PYTHONDONTWRITEBYTECODE": "1", "TMPDIR": str(temp), "LANG": "C"}


def exercise_delivery(tree, temp, environment):
    app = temp / "reviewed-application"
    app.mkdir(mode=0o700)
    contents = {}
    for name in SCOPE:
        source = protect_file(tree, name)
        assert source.is_file() and source.stat().st_size <= 250000
        contents[name] = source.read_bytes()
        (app / name).write_bytes(contents[name])
    proof = check_expense_application(app, temp / "app-runtime", environment)
    assert proof["browser"] == proof["crud"] == "passed"
    return {name: sha256(content).hexdigest() for name, content in contents.items()}


def pre_release():
    checksum, evidence, base, root, install = load_delivery()
    with TemporaryDirectory(prefix="project-os-pre-release-qa-") as scratch:
        temp = Path(scratch).resolve()
        git, environment = run_environment(temp)
        api = RetainedWorkspace(root, install / "project-os", git, environment)
        workflow = api.action("orchestrator.show", id=evidence["run_id"], conversation=True)
        assert workflow["status"] == "awaiting_review" and workflow["phase"] == "release"
        assert [item["text"] for item in workflow["messages"] if item["author"] == "operator"] == [GOAL.strip()]
        proposal = [item for item in workflow["receipts"] if item["type"] == "proposal"][-1]
        checked = [item for item in workflow["receipts"] if item["type"] == "quality"][-1]
        assert checked["outcome"] == "passed" and set(proposal["paths"]) == set(SCOPE)
        assert api.action("quality.gate", run_id=checked["run_id"])["passed"] is True
        original = api.git("rev-parse", "HEAD")
        load = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                "from project_os.repository import review_tree; "
                "print(review_tree(Path(sys.argv[2]), sys.argv[3], sys.argv[4]))")
        result = api.local(sys.executable, "-I", "-B", "-c", load, str(install), str(root),
                           proposal["id"], proposal["digest"])
        assert result.returncode == 0 and result.stdout.strip(), "Cannot resolve the verified candidate tree"
        tree = Path(result.stdout.strip()).resolve(strict=True)
        assert tree.is_relative_to(root / ".project-os")
        hashes = exercise_delivery(tree, temp, environment)
        assert original == api.git("rev-parse", "HEAD"), "Independent browser and API probe changed the target branch"
        assert api.action("quality.gate", run_id=checked["run_id"])["passed"] is True
        proof = {"candidate_sha256": checksum, "fixture": evidence["project_id"],
                 "orchestration_run": evidence["run_id"], "proposal_id": proposal["id"],
                 "proposal_digest": proposal["digest"], "quality_run": checked["run_id"],
                 "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
                 "files": hashes, "browser": "passed", "crud": "passed"}
        with open(base / "os08-pre-release.json", "x", encoding="utf-8", opener=private_writer) as stream:
            json.dump(proof, stream, sort_keys=True)
        print(json.dumps({"browser": proof["browser"], "crud": proof["crud"], "proposal_digest": proposal["digest"]}))


def private_writer(path, flags):
    return os.open(path, flags, 0o600)


@unittest.skipUnless(os.environ.get("PROJECT_OS_V17_LIVE_ACCEPT") == "1", "needs a retained authorized subscriber fixture")
class V17LiveExpenseAcceptance(unittest.TestCase):
    def test_verified_mixed_provider_expense_app(self):
        expected, evidence, base, root, install = load_delivery()
        with TemporaryDirectory(prefix="project-os-v17-external-qa-") as scratch:
            temp = Path(scratch).resolve()
            git, environment = run_environment(temp)
            fixture = RetainedWorkspace(root, install / "project-os", git, environment)
            proposal = self.validate_run(fixture, evidence)
            proof_path = protect_file(base, "os08-pre-release.json")
            self.assertEqual(proof_path.stat().st_mode & 0o077, 0)
            self.assertLessEqual(proof_path.stat().st_size, 64 * 1024)
            proof = json.loads(proof_path.read_text(encoding="utf-8"))
            self.assertEqual(proof["candidate_sha256"], expected)
            self.assertEqual(proof["fixture"], evidence["project_id"])
            self.assertEqual(proof["orchestration_run"], evidence["run_id"])
            self.assertEqual(proof["proposal_id"], proposal["id"])
            self.assertEqual(proof["proposal_digest"], proposal["digest"])
            self.assertEqual(proof["quality_run"], proposal["run_id"])
            self.assertLess(datetime.fromisoformat(proof["at"][:-1] + "+00:00"),
                            self.release_time(fixture, evidence["run_id"]))
            self.assertEqual(exercise_delivery(root, temp, environment), proof["files"])

    def release_time(self, api, identity):
        approved, = [item for item in self.events(api, identity) if item["kind"] == "release_authorized"]
        return datetime.fromisoformat(approved["at"][:-1] + "+00:00")

    def validate_run(self, api, evidence):
        workflow = api.action("orchestrator.show", id=evidence["run_id"], conversation=True)
        self.assertEqual(workflow["status"], "completed")
        self.assertEqual(workflow["phase"], "finished")
        self.assertEqual(workflow["project"], evidence["project_id"])
        self.assertEqual(workflow["repair_count"], 1)
        authored = [message["text"] for message in workflow["messages"] if message["author"] == "operator"]
        self.assertEqual(authored, [GOAL.strip()], "Expected one authored goal and no goal substitution")
        kinds = [item["kind"] for item in self.events(api, evidence["run_id"])]
        self.assertIn("pause", kinds)
        self.assertIn("resume", kinds)
        self.assertLess(kinds.index("pause"), kinds.index("resume"))
        self.assertLess(kinds.index("authorized"), kinds.index("repair_scheduled"))
        self.assertLess(kinds.index("release_authorized"), kinds.index("completed"))
        self.assertGreaterEqual({task["role"] for task in workflow["tasks"]}, {"research", "design", "backend", "frontend"})
        self.assertTrue(all(task["status"] == "completed" for task in workflow["tasks"]))
        self.assertTrue(any(task["dependencies"] for task in workflow["tasks"]))
        self.assertEqual({path for task in workflow["tasks"] for path in task["scope"]}, set(SCOPE))
        receipts = workflow["receipts"]
        quality = [item for item in receipts if item["type"] == "quality"]
        self.assertEqual([item["outcome"] for item in quality], ["failed", "passed"])
        self.assertEqual(len({item["revision"] for item in quality}), 2)
        for item in quality:
            self.assertRegex(item["evidence_sha256"], SHA)
            observed = api.action("quality.status", run_id=item["run_id"])
            self.assertEqual(observed["status"], item["outcome"])
            self.assertEqual(observed["evidence_sha256"], item["evidence_sha256"])
        merge, = [item for item in receipts if item["type"] == "merge"]
        review, = [item for item in receipts if item["type"] == "review"]
        self.assertLess(receipts.index(quality[-1]), receipts.index(review))
        self.assertLess(receipts.index(review), receipts.index(merge))
        repository = api.action("repository.show", id=merge["id"])
        self.assertEqual(repository["run_id"], quality[-1]["run_id"], "Merge review omitted independent QA binding")
        self.assertEqual(repository["digest"], review["digest"])
        self.assertNotEqual(repository["worker"].casefold(), repository["reviewer"].casefold())
        commit = repository["commit"]
        self.assertEqual(commit, merge["commit"])
        self.assertEqual(commit, api.git("rev-parse", "HEAD"))
        self.assertEqual(set(api.git("diff-tree", "--no-commit-id", "--name-only", "-r", commit).splitlines()), set(SCOPE))
        self.assertEqual(api.git("diff", "--name-only", "HEAD"), "", "Verified tracked application bytes changed")
        pushed = repository["push"]
        self.assertEqual(pushed["status"], "pushed")
        self.assertEqual(pushed["commit"], commit)
        private = protect_file(api.root, pushed["remote"])
        self.assertTrue(private.is_relative_to(api.root / ".project-os"))
        self.assertEqual(api.git("rev-parse", "--is-bare-repository", cwd=private), "true")
        self.assertEqual(api.git("rev-parse", "HEAD", cwd=private), commit)
        self.assertIn(SOURCE_TAG, (api.root / "research.md").read_text(encoding="utf-8"))
        design = (api.root / "design.md").read_text(encoding="utf-8").casefold()
        self.assertTrue(all(word in design for word in ("add", "edit", "delete", "keyboard")))
        self.validate_routes(api, evidence, receipts)
        return repository

    def events(self, api, identity):
        events, cursor = [], 0
        for _ in range(10):
            page = api.action("orchestrator.events", id=identity, after=cursor, limit=200)
            events.extend(page["items"])
            if not page["has_more"]:
                return events
            self.assertGreater(page["cursor"], cursor)
            cursor = page["cursor"]
        self.fail("Run event count exceeded acceptance evidence limit")

    def validate_routes(self, api, evidence, receipts):
        sessions = {row["id"]: row for row in receipts if row["type"] == "session" and row.get("task")}
        attestations = {row["session_id"]: row for row in evidence["live_worker_checks"]}
        authority_file = protect_file(api.root, ".project-os/governance.json")
        self.assertLessEqual(authority_file.stat().st_size, 4 * 1024 * 1024)
        authority = json.loads(authority_file.read_text(encoding="utf-8"))
        self.assertEqual(authority["project"], evidence["project_id"])
        self.assertEqual(authority["workspace"], sha256(os.fsencode(api.root)).hexdigest())
        self.assertEqual(len(attestations), len(evidence["live_worker_checks"]))
        self.assertEqual({row["provider"] for row in attestations.values()}, ROUTES)
        self.assertLessEqual(attestations.keys(), sessions.keys())
        self.assertEqual(len({sessions[identity]["task"] for identity in attestations}), len(attestations))
        for identity, attested in attestations.items():
            self.assertTrue(attested["included_quota_checked"])
            self.assertTrue(attested["live"])
            self.assertTrue(attested["synthetic_input"])
            self.assertEqual(attested["provider"], sessions[identity]["provider"])
            model = attested["requested_model"]
            self.assertTrue(model and isinstance(model, str))
            self.assertIs(type(attested["tokens"]), int)
            self.assertGreater(attested["tokens"], 0)
            self.assertEqual(attested["reported_reroutes"], 0)
            if attested["provider"] == "claude-subscription":
                self.assertEqual(attested["observed_model"], model)
                self.assertEqual(attested["paid_usage_preflight"], "usage_credits_disabled_verified")
            else:
                self.assertIn(attested["observed_model"], (None, model))
                self.assertEqual(attested["paid_usage_preflight"], "included_quota_and_no_reported_credits")
            status = api.action("sessions.status", id=identity)
            retained = status.get("session", status)
            self.assertEqual(retained["provider"], attested["provider"])
            self.assertEqual(retained["model"], model)
            self.assertEqual(retained["source"], "native_worker")
            self.assertTrue(retained["native_session_observed"])
            run = attested["run_id"]
            turn, = [row for row in retained["turns"] if row["run_id"] == run]
            self.assertEqual(turn["status"], "completed")
            self.assertEqual(turn["usage"], attested["tokens"])
            self.assertEqual(turn.get("observed_model"), attested["observed_model"])
            settlement = authority["runs"][run]
            grant = authority["grants"][settlement["grant_id"]]
            scope = grant["scope"]
            self.assertEqual(settlement["scope"], scope)
            self.assertEqual((scope["target"], scope["provider"], scope["model"], scope["tool"]),
                             (f"sessions/{identity}", attested["provider"], model, "session-turn"))
            self.assertEqual(grant["fingerprint"], canonical_digest({
                "project": authority["project"], "workspace": authority["workspace"], "id": grant["id"],
                "scope": scope, "estimate": grant["estimate"], "max_runs": 1,
            }))
            self.assertEqual(grant["max_runs"], 1)
            self.assertLessEqual(grant["approved_at"], settlement["started_at"])
            self.assertLess(settlement["started_at"], grant["expires"])
            self.assertEqual(settlement["status"], "completed")
            self.assertEqual(settlement["usage_basis"], "measured")
            self.assertEqual(settlement["actual"]["tokens"], attested["tokens"])
            self.assertFalse(settlement["reconciled"])
            self.assertEqual(settlement["artifact_sha256"], attested["artifact_sha256"])
            result = api.action("sessions.result", id=identity, run_id=run)
            self.assertEqual(result["sha256"], attested["artifact_sha256"])
            self.assertRegex(result["sha256"], SHA)


if __name__ == "__main__":
    if sys.argv[1:] == ["--pre-release"]:
        pre_release()
    else:
        unittest.main()
