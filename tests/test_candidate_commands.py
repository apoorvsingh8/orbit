"""Cross-surface acceptance of the installed command console.

Set PROJECT_OS_CANDIDATE_COMMANDS=1 to require the integrated commands and loopback
access. Once enabled, missing commands or endpoints are failures.
"""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import socket
import subprocess
import sys
import unittest
from http.client import RemoteDisconnected
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from zipfile import ZipFile

from project_os.onboarding import payload

from test_candidate import CandidateFixture


CLIENT = build_opener(ProxyHandler({}))
GOAL = "Write a Markdown report at reports/sample.md counting two fictional inventory items."
ARTIFACT = "reports/sample.md"


def envelope(action, request_id, **payload):
    return {"schema_version": 1, "action": action, "request_id": request_id, "payload": payload}


@unittest.skipUnless(os.environ.get("PROJECT_OS_CANDIDATE_COMMANDS") == "1",
                     "opt in to integrated command console and loopback acceptance")
class CandidateCommandTests(CandidateFixture):
    def setUp(self):
        super().setUp()
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", 0))
            except PermissionError as error:
                self.fail(f"Opted-in command checks require loopback access: {error}")
        result = self.setup_project("--port", "0")
        self.origin = result["dashboard"]["url"].rstrip("/")
        self.assertRegex(self.origin, r"^http://127\.0\.0\.1:[1-9][0-9]*$")
        self.addCleanup(self.dashboard_action, "stop")
        self.token = self.read_console()["csrf_token"]
        self.assertTrue(self.token)

    def dashboard_action(self, action):
        return self.json_cli(self.install / "setup.py", "dashboard", action, "--workspace",
                             self.workspace, "--no-browser", "--port", "0")

    def request(self, method, path, *, body=None, headers=None):
        request = Request(self.origin + path, method=method, headers=headers or {},
                          data=json.dumps(body).encode("utf-8") if body is not None else None)
        try:
            with CLIENT.open(request, timeout=12) as response:
                return response.status, response.headers, json.load(response)
        except RemoteDisconnected:
            logs = sorted((self.install / "dashboards").glob("*/dashboard.log"))
            details = logs[-1].read_text(encoding="utf-8")[-1600:] if logs else ""
            self.fail(f"Installed dashboard disconnected during {method} {path}. {details}")
        except HTTPError as error:
            with error:
                return error.code, error.headers, json.load(error)

    def read_console(self, project=None):
        path = "/api/console" + (f"?project={project}" if project else "")
        status, headers, data = self.request("GET", path)
        self.assertEqual(status, 200, data)
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        self.assertEqual(data["project_id"], project or "candidate")
        self.assertTrue(data["writable"])
        return data

    def post(self, message, *, code=200, headers=None):
        controls = {"Content-Type": "application/json", "Origin": self.origin,
                    "X-Project-OS-CSRF": self.token}
        status, response_headers, reply = self.request("POST", "/api/commands", body=message,
                                                       headers=controls | (headers or {}))
        self.assertIsNone(response_headers.get("Access-Control-Allow-Origin"))
        if code is not None:
            self.assertEqual(status, code, reply)
        return status, reply

    def command(self, message):
        run = self.invoke(self.install / "project-os", "--root", self.workspace, "command",
                          body=json.dumps(message))
        self.assertTrue(run.stdout, run.stderr)
        reply = json.loads(run.stdout)
        self.assertEqual(reply["request_id"], message["request_id"])
        self.assertEqual(reply["action"], message["action"])
        self.assertEqual(reply["schema_version"], 1)
        return reply

    def result(self, reply, message, *, project="candidate"):
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(reply["request_id"], message["request_id"])
        self.assertEqual(reply["action"], message["action"])
        self.assertEqual(reply["project_id"], project)
        return reply["result"]

    def test_draft_round_trip_and_restart_replay(self):
        draft = envelope("planning.draft", "draft-one", id="first-plan", goal=GOAL,
                         artifact=ARTIFACT)
        _, reply = self.post(draft)
        plan = self.result(reply, draft)
        self.assertEqual(plan["id"], "first-plan")
        self.assertTrue(plan["requirements"])
        self.assertRegex(plan["digest"], r"^[0-9a-f]{64}$")
        self.assertFalse(plan.get("approval"))
        self.assertEqual(self.command(draft), reply)
        changed = envelope("planning.draft", "draft-one", id="second-plan", goal=GOAL,
                           artifact=ARTIFACT)
        status, rejected = self.post(changed, code=None)
        self.assertEqual(status, 409, rejected)
        self.assertFalse(rejected["ok"])

        self.dashboard_action("stop")
        reopened = self.dashboard_action("open")
        self.origin = reopened["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        self.assertEqual(self.post(draft)[1], reply)
        listing = envelope("planning.list", "list-after-reopen")
        rows = self.result(self.command(listing), listing)["plans"]
        self.assertEqual([item["id"] for item in rows], ["first-plan"])
        self.assert_no_worker()

    def test_browser_denials_do_not_draft_or_approve(self):
        draft = envelope("planning.draft", "denied-draft", goal=GOAL, artifact=ARTIFACT)
        for headers in ({"Origin": "http://foreign.invalid"}, {"X-Project-OS-CSRF": "incorrect"}):
            with self.subTest(headers=headers):
                self.post(draft, code=403, headers=headers)
        target = envelope("planning.draft", "path-target", goal=GOAL, artifact=ARTIFACT,
                          _project=str(self.workspace))
        status, reply = self.post(target, code=None)
        self.assertGreaterEqual(status, 400)
        self.assertFalse(reply["ok"])
        listing = envelope("planning.list", "list-after-denials")
        self.assertEqual(self.result(self.command(listing), listing)["plans"], [])
        self.assert_no_worker()

    def test_plan_approval_requires_exact_digest_and_expiry(self):
        draft = envelope("planning.draft", "approval-draft", id="first-plan", goal=GOAL,
                         artifact=ARTIFACT)
        plan = self.result(self.post(draft)[1], draft)
        future = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        for i, (digest, expires) in enumerate((("0" * 64, future), (plan["digest"], "2000-01-01T00:00:00Z"))):
            with self.subTest(digest=digest, expires=expires):
                approval = envelope("planning.approve", f"denied-approval-{i}", id=plan["id"],
                                    digest=digest, expires=expires)
                status, reply = self.post(approval, code=None)
                self.assertGreaterEqual(status, 400)
                self.assertFalse(reply["ok"])
        accepted = envelope("planning.approve", "exact-approval", id=plan["id"],
                            digest=plan["digest"], expires=future)
        self.assertTrue(self.post(accepted)[1]["ok"])
        self.assertFalse((self.workspace / ARTIFACT).exists())
        self.assert_no_worker()

    def test_lifecycle_backup_restore_and_template_preservation(self):
        source = self.workspace / "stages/01_frame/brief.md"
        source.write_text("Synthetic author-owned brief.\n", encoding="utf-8")
        template = envelope("lifecycle.templates.apply", "apply-template", template="research")
        self.assertEqual(self.result(self.post(template)[1], template)["status"], "preserved")
        self.assertEqual(source.read_text(encoding="utf-8"), "Synthetic author-owned brief.\n")
        self.cli("task", "add", "backup-task", "Retain the synthetic task")
        create = envelope("lifecycle.backup.create", "create-backup", name="candidate-backup")
        backup = self.result(self.post(create)[1], create)
        archived = self.workspace / backup["path"]
        self.assertEqual(backup["sha256"], sha256(archived.read_bytes()).hexdigest())
        self.assertFalse(archived.stat().st_mode & 0o077)
        escaped = envelope("lifecycle.backup.restore", "unsafe-restore",
                           name="candidate-backup", destination="../outside")
        self.assertGreaterEqual(self.post(escaped, code=None)[0], 400)
        restore = envelope("lifecycle.backup.restore", "safe-restore",
                           name="candidate-backup", destination="new-slot")
        receipt = self.result(self.post(restore)[1], restore)
        restored = (self.workspace / receipt["path"]).resolve(strict=True)
        self.assertTrue(restored.is_relative_to(self.workspace / ".project-os/lifecycle/restored"))
        self.assertNotEqual(restored, self.workspace)
        self.assertEqual(receipt["project_id"], "candidate")
        self.assertIn("backup-task", json.dumps(self.cli("resume", root=restored)))
        self.assert_no_worker()

    def test_enrolled_workspace_command_keeps_parent_ledger_unchanged(self):
        child = self.base / "Enrolled Project"
        self.cli("init", "child-project", root=child)
        self.cli("projects", "add", "child-project", child)
        selection = self.read_console("child-project")
        request = envelope("planning.draft", "child-goal", id="child-plan", goal=GOAL,
                           artifact=ARTIFACT, _project="child-project")
        _, reply = self.post(request, headers={"X-Project-OS-CSRF": selection["csrf_token"]})
        self.result(reply, request, project="child-project")
        parent = envelope("planning.list", "parent-plans")
        self.assertEqual(self.result(self.command(parent), parent)["plans"], [])
        query = envelope("planning.list", "child-plans", _project="child-project")
        rows = self.result(self.command(query), query, project="child-project")["plans"]
        self.assertEqual([row["id"] for row in rows], ["child-plan"])
        self.assert_no_worker()

    def test_replanning_requires_new_approval(self):
        draft = envelope("planning.draft", "revision-draft", id="revision-test",
                         goal=GOAL, artifact=ARTIFACT)
        previous = self.result(self.post(draft)[1], draft)
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        approval = envelope("planning.approve", "revision-one-approval", id=previous["id"],
                            digest=previous["digest"], expires=expiry)
        self.result(self.post(approval)[1], approval)
        revised = envelope("planning.replan", "revised-goal", id=previous["id"],
                           expected_digest=previous["digest"], artifact="reports/revised.md",
                           goal="Write a Markdown report at reports/revised.md with three bullet points.")
        revision = self.result(self.post(revised)[1], revised)
        self.assertGreater(revision["revision"], previous["revision"])
        self.assertNotEqual(revision["digest"], previous["digest"])
        self.assertIsNone(revision["approval"])
        stale = envelope("planning.approve", "stale-revision-approval", id=previous["id"],
                         digest=previous["digest"], expires=expiry)
        self.assertGreaterEqual(self.post(stale, code=None)[0], 400)
        self.assert_no_worker()

    def test_trusted_candidate_requires_independent_verification(self):
        draft = envelope("planning.draft", "verify-draft", id="verify-plan", goal=GOAL,
                         artifact=ARTIFACT)
        plan = self.result(self.post(draft)[1], draft)
        expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        approval = envelope("planning.approve", "verify-approval", id=plan["id"],
                            digest=plan["digest"], expires=expiry)
        self.result(self.post(approval)[1], approval)
        job = plan["jobs"][0]
        run_id = "synthetic-independent-candidate"
        verification = envelope("planning.verify", "verify-without-candidate", id=plan["id"],
                                job_id=job["id"], run_id=run_id)
        self.assertGreaterEqual(self.post(verification, code=None)[0], 400)

        # Inject only at the trusted local-worker boundary, without a scheduler or real provider.
        payload = self.install / "releases" / (self.install / "current").read_text().strip()
        candidate = b"# Synthetic inventory\n\nTwo fictional items were counted.\n"
        stage = (
            "from pathlib import Path; import sys;"
            "sys.path.insert(0, sys.argv[1]);"
            "from project_os.planning import begin_execution, record_candidate;"
            "root,plan,job,digest,run=sys.argv[2:];"
            "begin_execution(Path(root),plan,job,plan_digest=digest,run_id=run);"
            "record_candidate(Path(root),plan,job,plan_digest=digest,run_id=run,content=sys.stdin.buffer.read())"
        )
        process = subprocess.run([sys.executable, "-I", "-B", "-c", stage, str(payload),
                                  str(self.workspace), plan["id"], job["id"], plan["digest"], run_id],
                                 input=candidate, env=self.env, cwd=self.base, capture_output=True, timeout=15)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertFalse((self.workspace / ARTIFACT).exists())
        get_artifact = envelope("planning.artifact", "artifact-too-early", id=plan["id"], job_id=job["id"])
        self.assertGreaterEqual(self.post(get_artifact, code=None)[0], 400)

        verify = envelope("planning.verify", "verify-staged-candidate", id=plan["id"],
                          job_id=job["id"], run_id=run_id)
        self.result(self.post(verify)[1], verify)
        self.assertEqual((self.workspace / ARTIFACT).read_bytes(), candidate)
        get_artifact["request_id"] = "get-verified-artifact"
        reply = self.result(self.post(get_artifact)[1], get_artifact)
        self.assertEqual(reply["artifact"]["sha256"], sha256(candidate).hexdigest())
        self.assertNotIn(candidate.decode(), json.dumps(reply))
        self.assert_no_worker()

    def test_memory_requires_explicit_summary_consent(self):
        secret_marker = "synthetic private conversation phrase"
        denied = envelope("memory.add", "memory-no-consent", id="private-summary",
                          kind="summary", text=secret_marker)
        status, reply = self.post(denied, code=None)
        self.assertGreaterEqual(status, 400, reply)
        listing = envelope("memory.list", "memory-metadata")
        self.assertEqual(self.result(self.command(listing), listing)["records"], [])
        self.assertNotIn(secret_marker, json.dumps(self.read_console()))
        self.assert_no_worker()

    def grant_fixture_jobs(self, plan, *, slots=1):
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        request = envelope("parallel.preview", "fixture-execution-preview", plan_id=plan["id"])
        preview = self.result(self.post(request)[1], request)
        self.assertCountEqual([job["id"] for job in preview["jobs"]], [job["id"] for job in plan["jobs"]])
        limits = {field: sum(job["estimate"][field] for job in preview["jobs"])
                  for field in ("cost_microusd", "tokens", "wall_seconds", "slots")}
        limits["slots"] = slots
        self.assertEqual(limits["cost_microusd"], 0)
        policy = envelope("governance.policy", "fixture-policy", mode="approved",
                          limits=limits, tools=["fixture"], max_dispatches=len(preview["jobs"]))
        self.result(self.post(policy)[1], policy)
        grants = {}
        for index, job in enumerate(preview["jobs"], start=1):
            self.assertEqual(job["scope"]["digest"], plan["digest"])
            self.assertEqual(job["scope"]["provider"], "fixture")
            grant_id = f"fixture-grant-{index}"
            grant = envelope("governance.request", f"grant-request-{index}", id=grant_id,
                             max_runs=1, estimate=job["estimate"], scope=job["scope"])
            pending = self.result(self.post(grant)[1], grant)
            permission = envelope("governance.approve", f"grant-approval-{index}", id=grant_id,
                                  fingerprint=pending["fingerprint"], expires=expires)
            self.result(self.post(permission)[1], permission)
            grants[job["id"]] = grant_id
        return grants

    def test_browser_transport_runs_only_granted_work_and_verifies_publication(self):
        draft = envelope("planning.draft", "run-draft", id="run-plan", goal=GOAL,
                         artifact=ARTIFACT, provider="fixture")
        plan = self.result(self.post(draft)[1], draft)
        job, = plan["jobs"]
        target = self.workspace / ARTIFACT
        run = envelope("parallel.execute", "run-no-approval", plan_id=plan["id"], workers=1, wait=True)
        self.assertGreaterEqual(self.post(run, code=None)[0], 400)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        approved = envelope("planning.approve", "run-plan-approval", id=plan["id"],
                            digest=plan["digest"], expires=expires)
        self.result(self.post(approved)[1], approved)
        run["request_id"] = "run-no-grant"
        self.assertGreaterEqual(self.post(run, code=None)[0], 400)
        self.assertFalse(target.exists())

        grants = self.grant_fixture_jobs(plan)

        execute = envelope("parallel.execute", "run-with-grant", plan_id=plan["id"], workers=1,
                           wait=True, grants=grants)
        self.result(self.post(execute)[1], execute)
        self.assertFalse(target.exists(), "Worker published before independent verification")
        show = envelope("planning.show", "show-candidate", id=plan["id"])
        staged = self.result(self.command(show), show)
        attempt, = staged["jobs"][0]["attempts"]
        self.assertEqual(attempt["status"], "awaiting_verification")
        verify = envelope("parallel.verify", "verify-executed-candidate", plan_id=plan["id"],
                          job_id=job["id"])
        verification = self.post(verify)[1]
        self.result(verification, verify)
        self.assertEqual(self.command(verify), verification)
        receipt = envelope("planning.artifact", "verify-artifact-metadata", id=plan["id"], job_id=job["id"])
        artifact = self.result(self.post(receipt)[1], receipt)["artifact"]
        self.assertEqual(artifact["path"], ARTIFACT)
        self.assertEqual(artifact["sha256"], sha256(target.read_bytes()).hexdigest())
        target.write_text("Synthetic substituted artifact.\n", encoding="utf-8")
        fresh_receipt = envelope("planning.artifact", "reject-substituted-artifact", id=plan["id"],
                                 job_id=job["id"])
        status, reply = self.post(fresh_receipt, code=None)
        self.assertGreaterEqual(status, 400, reply)
        self.assertFalse(reply["ok"])
        self.assert_no_worker()

    def test_two_independent_workers_overlap_before_either_can_finish(self):
        msg = envelope("planning.draft", "parallel-draft", id="parallel-plan", provider="fixture",
                       goal=("Write a Markdown report at reports/one.md; Write a text note at reports/two.txt; "
                             "Write a text brief at reports/three.txt using reports/one.md"))
        plan = self.result(self.post(msg)[1], msg)
        ready = [job for job in plan["jobs"] if not job["dependencies"]]
        dependent, = [job for job in plan["jobs"] if job["dependencies"]]
        self.assertEqual(len(ready), 2)
        producer, = [job for job in ready if job["id"] in dependent["dependencies"]]
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        approve = envelope("planning.approve", "parallel-approve", id=plan["id"],
                           digest=plan["digest"], expires=expires)
        self.result(self.post(approve)[1], approve)
        grants = self.grant_fixture_jobs(plan, slots=2)
        request = envelope("parallel.execute", "run-parallel", plan_id=plan["id"],
                           workers=2, wait=True, grants=grants)
        # Instrument the worker boundary after reservation. A serial implementation
        # breaks the barrier instead of passing on a forgiving timing threshold.
        release = self.install / "releases" / (self.install / "current").read_text().strip()
        instrument = """
import sys
sys.path.insert(0, sys.argv[1])
from threading import Barrier
import json
from project_os import parallel
from project_os.commands import dispatch
original = parallel.produce
barrier = Barrier(2, timeout=5)
starts = []
def observe(root, tree, planned, job):
    starts.append(job["id"])
    barrier.wait()
    return original(root, tree, planned, job)
parallel.produce = observe
status, reply = dispatch(sys.argv[2], json.load(sys.stdin))
print(json.dumps({"status": status, "reply": reply, "starts": starts}))
"""
        process = subprocess.run([sys.executable, "-I", "-B", "-c", instrument, str(release),
                                  str(self.workspace)], input=json.dumps(request), env=self.env,
                                 cwd=self.base, capture_output=True, text=True, timeout=17)
        self.assertEqual(process.returncode, 0, process.stderr)
        outcome = json.loads(process.stdout)
        self.assertEqual(outcome["status"], 200, outcome)
        self.assertCountEqual(outcome["starts"], [job["id"] for job in ready])
        result = self.result(outcome["reply"], request)
        by_job = {job["id"]: job["status"] for job in result["jobs"]}
        self.assertTrue(all(by_job[job["id"]] == "awaiting_verification" for job in ready), result)
        self.assertEqual(by_job[dependent["id"]], "queued")
        unrelated, = [job for job in ready if job["id"] != producer["id"]]
        wrong = envelope("parallel.verify", "verify-unrelated-job", plan_id=plan["id"],
                         job_id=unrelated["id"])
        self.result(self.post(wrong)[1], wrong)
        without = envelope("parallel.execute", "while-producer-unverified", plan_id=plan["id"],
                           workers=2, wait=True, grants=grants)
        blocked = self.result(self.post(without)[1], without)
        self.assertEqual(next(job for job in blocked["jobs"] if job["id"] == dependent["id"])["status"],
                         "queued")
        verify = envelope("parallel.verify", "verify-prerequisite", plan_id=plan["id"],
                          job_id=producer["id"])
        self.result(self.post(verify)[1], verify)
        after = envelope("parallel.execute", "after-producer-verification", plan_id=plan["id"],
                         workers=2, wait=True, grants=grants)
        advanced = self.result(self.post(after)[1], after)
        self.assertEqual(next(job for job in advanced["jobs"] if job["id"] == dependent["id"])["status"],
                         "awaiting_verification")
        self.assertFalse((self.workspace / dependent["artifact"]).exists())
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_CANDIDATE_CHROMIUM"),
                         "provide a headless Chromium executable for rendered UI acceptance")
    def test_browser_clicks_reach_verified_deliverable(self):
        from test_candidate_ui_driver import DRIVER
        import shutil

        chromium = os.environ["PROJECT_OS_CANDIDATE_CHROMIUM"]
        node = shutil.which("node")
        self.assertTrue(node, "The optional Chromium fixture also needs Node 22+")
        result = subprocess.run([node, "-e", DRIVER, chromium,
                                 str(self.base / "Headless Profile"), self.origin],
                                env=self.env, cwd=self.base, capture_output=True, text=True, timeout=55)
        self.assertEqual(result.returncode, 0, result.stderr)
        browser = json.loads(result.stdout)
        artifact = self.workspace / "reports/browser.md"
        self.assertIn(b"Browser fixture", artifact.read_bytes())
        self.assertEqual(browser["sha256"], sha256(artifact.read_bytes()).hexdigest())
        self.assert_no_worker()

    def test_interrupted_dispatch_is_not_silently_replayed(self):
        message = envelope("planning.draft", "crash-draft", id="crash-plan", goal=GOAL,
                           artifact=ARTIFACT, provider="fixture")
        plan = self.result(self.post(message)[1], message)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        approve = envelope("planning.approve", "crash-approval", id=plan["id"],
                           digest=plan["digest"], expires=expires)
        self.result(self.post(approve)[1], approve)
        grants = self.grant_fixture_jobs(plan)
        run = envelope("parallel.execute", "crash-run", plan_id=plan["id"], workers=1,
                       wait=True, grants=grants)
        release = self.install / "releases" / (self.install / "current").read_text().strip()
        kill_after_dispatch = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
import json
import os
from project_os import parallel
from project_os.commands import dispatch
def crash(root, tree, planned, job):
    Path(sys.argv[3]).write_text(job["attempt_id"], encoding="utf-8")
    os._exit(91)
parallel.produce = crash
dispatch(sys.argv[2], json.load(sys.stdin))
"""
        marker = self.base / "started-attempt"
        interrupted = subprocess.run([sys.executable, "-I", "-B", "-c", kill_after_dispatch,
                                      str(release), str(self.workspace), str(marker)],
                                     input=json.dumps(run), text=True, env=self.env,
                                     cwd=self.base, capture_output=True, timeout=17)
        self.assertEqual(interrupted.returncode, 91, interrupted.stderr + interrupted.stdout)
        self.assertTrue(marker.read_text(encoding="utf-8"))
        status, receipt = self.post(run, code=None)
        self.assertEqual(status, 409, receipt)
        retry = envelope("parallel.execute", "crash-new-request", plan_id=plan["id"],
                         workers=1, wait=True, grants=grants)
        status, _ = self.post(retry, code=None)
        self.assertIn(status, (200, 409, 422))
        check = envelope("parallel.status", "check-interruption", plan_id=plan["id"])
        job, = self.result(self.command(check), check)["executions"][0]["jobs"]
        self.assertEqual(job["status"], "uncertain")
        self.assertFalse((self.workspace / ARTIFACT).exists())
        self.assert_no_worker()

    def test_upgrade_and_rollback_keep_workspace_evidence(self):
        self.dashboard_action("stop")
        launcher = self.install / "setup.py"
        before = self.json_cli(launcher, "installation", "verify")["release"]
        self.cli("task", "add", "survives-upgrade", "Synthetic durable task")
        events = self.workspace / ".project-os/events"
        preserved = {file.name: file.read_bytes() for file in events.iterdir() if file.is_file()}
        readme = self.extraction / "README.md"
        readme.write_bytes(readme.read_bytes() + b"\nSynthetic QA release marker.\n")
        repeated = self.json_cli(self.extraction / "setup.py", "--workspace",
                                  self.workspace, "--no-launch")
        self.assertEqual(repeated["release"], before, "Ordinary setup selected an unapproved update")
        source = self.base / "Reviewed local updates"
        source.mkdir()
        archive = source / "candidate-update.zip"
        files, release = payload(self.extraction)
        self.assertNotEqual(release, before)
        with ZipFile(archive, "w") as bundle:
            for name, data in files.items():
                bundle.writestr(name, data)
        checksum = sha256(archive.read_bytes()).hexdigest()
        (source / "release.json").write_text(json.dumps({"schema_version": 1, "archive": archive.name,
                                                       "sha256": checksum, "release": release}),
                                             encoding="utf-8")
        self.json_cli(launcher, "installation", "source", "--directory", source)
        self.assertEqual(self.json_cli(launcher, "installation", "check")["release"], release)
        unauthorized = self.invoke(launcher, "installation", "update", "--sha256", "0" * 64)
        self.assertNotEqual(unauthorized.returncode, 0)
        self.assertEqual(self.json_cli(launcher, "installation", "verify")["release"], before)
        upgrade = self.json_cli(launcher, "installation", "update", "--sha256", checksum)
        self.assertEqual(upgrade["release"], release)
        rejected = self.invoke(launcher, "installation", "rollback", "--release", "0" * 64)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(self.json_cli(launcher, "installation", "verify")["release"],
                         upgrade["release"])
        self.json_cli(launcher, "installation", "rollback", "--release", before)
        self.assertEqual(self.json_cli(launcher, "installation", "verify")["release"], before)
        self.assertEqual({file.name: file.read_bytes() for file in events.iterdir() if file.is_file()},
                         preserved)
        self.assertIn("survives-upgrade", json.dumps(self.cli("resume")))
        reopened = self.dashboard_action("open")
        self.origin = reopened["url"].rstrip("/")
        self.assertEqual(self.read_console()["project_id"], "candidate")
        self.assert_no_worker()
