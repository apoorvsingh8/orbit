"""Disposable installed CLI/HTTP adapter tests for Project OS 1.7."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import shutil
import subprocess
import unittest
from urllib.parse import urlencode
from urllib.request import Request

from test_candidate import CandidateFixture
import test_candidate_commands as transport


ENABLED = os.environ.get("PROJECT_OS_V17_ACCEPT") == "1"


def future():
    return (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")


class InstalledWorkflow(CandidateFixture):
    dashboard_action = transport.CandidateCommandTests.dashboard_action
    request = transport.CandidateCommandTests.request
    read_console = transport.CandidateCommandTests.read_console
    post = transport.CandidateCommandTests.post
    command = transport.CandidateCommandTests.command
    result = transport.CandidateCommandTests.result

    def setUp(self):
        super().setUp()
        self.assertIsNotNone(shutil.which("git"), "Acceptance needs Git")
        started = self.setup_project("--port", "0")
        self.addCleanup(self.dashboard_action, "stop")
        self.origin = started["dashboard"]["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        self.env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                         "GIT_TERMINAL_PROMPT": "0", "GIT_AUTHOR_NAME": "Acceptance Fixture",
                         "GIT_AUTHOR_EMAIL": "fixture@example.invalid", "GIT_COMMITTER_NAME": "Acceptance Fixture",
                         "GIT_COMMITTER_EMAIL": "fixture@example.invalid"})
        self.bin.joinpath("git").symlink_to(shutil.which("git"))
        self.git("init", "-b", "main")
        self.target = self.base / "Private target.git"
        self.git("init", "--bare", "-b", "main", self.target)
        self.git("remote", "add", "origin", self.target)
        self.source = self.workspace / "rule.py"
        self.source.write_text("def total(pennies):\n    return sum(pennies)\n", encoding="utf-8")
        (self.workspace / ".gitignore").write_text("*\n!/.gitignore\n!/rule.py\n", encoding="utf-8")
        self.git("add", ".gitignore", "rule.py")
        self.git("commit", "-m", "Seed an isolated QA repository")
        # Bind the remote baseline so the test detects any premature or repeated push.
        self.git("push", "origin", "main")
        self.baseline = self.git("rev-parse", "HEAD")
        self.initial = self.source.read_bytes()
        self.counter = 0

    def git(self, *args, root=None):
        process = subprocess.run([shutil.which("git"), "-C", str(root or self.workspace), *map(str, args)],
                                 env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(process.returncode, 0, process.stderr)
        return process.stdout.strip()

    def remote_head(self):
        return self.git("rev-parse", "refs/heads/main", root=self.target)

    def message(self, action, **payload):
        self.counter += 1
        return transport.envelope(action, f"v17-accept-{self.counter}", **payload)

    def action(self, action, *, cli=False, **payload):
        message = self.message(action, **payload)
        reply = self.command(message) if cli else self.post(message)[1]
        return self.result(reply, message)

    def denied(self, action, **payload):
        status, reply = self.post(self.message(action, **payload), code=None)
        self.assertIn(status, (400, 403, 409, 422), reply)
        self.assertFalse(reply["ok"], reply)

    def assert_clean_baseline(self):
        self.assertEqual(self.git("rev-parse", "HEAD"), self.baseline)
        self.assertEqual(self.remote_head(), self.baseline)
        self.assertEqual(self.source.read_bytes(), self.initial)

    def propose(self, identity, content):
        return self.action("repository.propose", id=identity, base=self.git("rev-parse", "HEAD"),
                           scope=["rule.py"], edits={"rule.py": content}, worker="acceptance-author")

    def review(self, proposal):
        return self.action("repository.review", id=proposal["id"], digest=proposal["digest"],
                           reviewer="independent-reviewer", decision="approve", expires=future())

    def assert_digest(self, value):
        self.assertRegex(value, r"^[0-9a-f]{64}$")

    def grant(self, preview, identity):
        authority = self.action("governance.request", id=identity, scope=preview["scope"],
                                estimate=preview["estimate"], max_runs=1)
        self.action("governance.approve", id=authority["id"], fingerprint=authority["fingerprint"],
                    expires=future())
        return authority["id"]


@unittest.skipUnless(ENABLED, "set PROJECT_OS_V17_ACCEPT=1 for installed v1.7 acceptance")
class V17AuthorityAcceptance(InstalledWorkflow):
    def test_installed_actions_and_cli_browser_project_parity(self):
        for namespace in ("integrations", "sessions", "intelligence", "orchestrator", "portfolio",
                          "repository", "quality"):
            with self.subTest(namespace=namespace):
                self.assertIsInstance(self.action(f"{namespace}.list", cli=True)["items"], list)
                right = self.action(f"{namespace}.list")
                self.assertIsInstance(right["items"], list)
                self.assertIn(namespace, self.read_console())
        selected = self.base / "Neighbor Workspace"
        self.json_cli(self.install / "project-os", "--root", selected, "init", "neighbor")
        self.cli("projects", "add", "neighbor", selected)
        status = self.read_console("neighbor")
        self.assertEqual(status["project_id"], "neighbor")
        message = self.message("repository.inspect", _project="not-enrolled")
        status, reply = self.post(message, code=None)
        self.assertEqual(status, 404, reply)
        self.assertFalse(reply["ok"])
        self.assert_clean_baseline()
        self.assert_no_worker()

    def test_git_merges_only_reviewed_diff_and_explicitly_pushes_local_target(self):
        inspect = self.action("repository.inspect", cli=True)
        self.assertEqual(inspect["base"], self.baseline)
        self.assertTrue(inspect["clean"])
        goal = "Update the repository rule function to total only positive integer expense amounts."
        draft = self.action("orchestrator.plan", goal=goal, repository_id="root")
        shown = self.action("orchestrator.show", cli=True, id=draft["id"])
        self.assertEqual(shown["id"], draft["id"])
        self.assert_clean_baseline()

        self.denied("repository.propose", id="escape", base=self.baseline, scope=["rule.py"],
                    edits={"../escape.py": "unexpected"}, worker="acceptance-author")
        self.assertFalse((self.base / "escape.py").exists())
        correction = "def total(pennies):\n    return sum(value for value in pennies if value > 0)\n"
        change = self.propose("bounded-edit", correction)
        self.assert_digest(change["digest"])
        self.assertEqual(change["status"], "proposed")
        self.assertIn("value > 0", change["diff"])
        self.assert_clean_baseline()
        self.denied("repository.apply", id=change["id"], digest=change["digest"])
        self.denied("repository.push", id=change["id"], digest=change["digest"], confirm="push")
        self.denied("repository.review", id=change["id"], digest=change["digest"],
                    reviewer="acceptance-author", decision="approve", expires=future())
        self.review(change)
        self.denied("repository.apply", id=change["id"], digest="0" * 64)
        self.assert_clean_baseline()
        message = self.message("repository.apply", id=change["id"], digest=change["digest"])
        first = self.command(message)
        merged = self.result(first, message)
        self.assertEqual(merged["status"], "merged")
        self.assertEqual(self.post(message)[1], first, "Cross-transport retry changed the receipt")
        self.assertEqual(self.git("rev-parse", "HEAD"), merged["commit"])
        self.assertEqual(self.git("diff-tree", "--no-commit-id", "--name-only", "-r", merged["commit"]), "rule.py")
        self.assertEqual(self.source.read_text(encoding="utf-8"), correction)
        self.assertEqual(self.remote_head(), self.baseline)
        delivered = self.action("repository.push", id=change["id"], digest=change["digest"], confirm="push")
        self.assertEqual(delivered["push"]["status"], "pushed")
        private = (self.workspace / delivered["push"]["remote"]).resolve(strict=True)
        self.assertTrue(private.is_relative_to(self.workspace / ".project-os"))
        self.assertEqual(self.git("rev-parse", "HEAD", root=private), merged["commit"])
        self.assertEqual(self.remote_head(), self.baseline)
        hosted = "private-fixture/expense-project"
        marker = self.base / "unexpected-program"
        wrapper = self.bin / "gh"
        wrapper.write_text(f'#!/bin/sh\n: > "{marker}"\nexit 93\n', encoding="utf-8")
        wrapper.chmod(0o700)
        for action, confirmation in (
            ("repository.publish", f"publish:{hosted}@{merged['commit']}"),
            ("repository.github", f"create-pr:{hosted}@{merged['commit']}"),
            ("repository.github_review", f"review:{hosted}#1@{merged['commit']}"),
            ("repository.github_merge", f"merge:{hosted}#1@{merged['commit']}:{'0' * 64}"),
        ):
            self.denied(action, id=change["id"], digest=change["digest"], repo=hosted, confirm=confirmation)
        self.assertEqual(self.remote_head(), self.baseline)
        self.assert_no_worker()

    def first_event(self, query=None):
        path = "/api/events" + ("?" + urlencode(query) if query else "")
        with transport.CLIENT.open(Request(self.origin + path), timeout=5) as response:
            self.assertEqual(response.headers.get_content_type(), "text/event-stream")
            name = None
            while True:
                line = response.readline(4096).decode("utf-8")
                self.assertTrue(line, "Event stream ended before an invalidation")
                if line.startswith("event: "):
                    name = line.split(":", 1)[1].strip()
                if line.startswith("data: "):
                    return name, json.loads(line[len("data: "):])

    def test_orchestrator_denials_pause_resume_and_scoped_event_replay(self):
        component = {"provider": "codex-subscription", "model": "offline-no-dispatch", "worker": "unused",
                     "estimate": {"cost_microusd": 0, "tokens": 100, "wall_seconds": 8, "slots": 1}}
        policy = {"base": self.baseline, "scope": ["rule.py"], "planner": component,
                  "workers": [{**component, "roles": ["implementation"]}], "profile": "python-build",
                  "basis": {"rule.py": sha256(self.initial).hexdigest()}}
        name, ready = self.first_event()
        self.assertEqual(name, "ready")
        self.assertEqual(ready["project_id"], "candidate")
        secret_fixture_text = "Fixture-only prompt payload must not appear in events"
        request = self.message("orchestrator.plan", id="resumable-approval", repository_id="root",
                               goal=secret_fixture_text, policy=policy)
        bad, _ = self.post(request, code=None, headers={"X-Project-OS-CSRF": "wrong-token"})
        self.assertEqual(bad, 403)
        result = self.result(self.post(request)[1], request)
        self.assertEqual(result["status"], "ready")
        identity, digest = result["id"], result["approval_digest"]
        name, update = self.first_event({"after": ready["cursor"]})
        self.assertEqual(name, "update")
        self.assertEqual(update["action"], "orchestrator.plan")
        self.assertEqual(set(update), {"schema_version", "project_id", "cursor", "action", "state", "status"})
        self.assertNotIn(secret_fixture_text, json.dumps(update))
        self.denied("orchestrator.start", id=identity, digest="0" * 64, expires=future())
        self.denied("orchestrator.release", id=identity, digest=digest, reviewer="acceptance", expires=future())
        self.action("orchestrator.start", cli=True, id=identity, digest=digest, expires=future())
        paused = self.action("orchestrator.pause", id=identity)
        self.assertEqual(paused["status"], "paused")
        tick = self.action("orchestrator.tick", id=identity)
        self.assertEqual(tick["status"], "paused")
        self.assertEqual(tick["receipts"], [])
        self.dashboard_action("stop")
        self.origin = self.dashboard_action("open")["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        self.assertEqual(self.action("orchestrator.show", cli=True, id=identity)["status"], "paused")
        self.assertEqual(self.action("orchestrator.resume", id=identity)["status"], "ready")
        self.action("orchestrator.cancel", id=identity)
        self.assertEqual(self.action("orchestrator.tick", id=identity)["status"], "cancelled")
        child = self.base / "Event Neighbor"
        self.cli("init", "neighbor-events", root=child)
        self.cli("projects", "add", "neighbor-events", child)
        name, reset = self.first_event({"project": "neighbor-events", "after": ready["cursor"]})
        self.assertEqual((name, reset["project_id"]), ("reset", "neighbor-events"))
        self.assert_clean_baseline()
        self.assert_no_worker()

    def test_quality_fails_then_retests_changed_bytes_and_holds_stale_receipts(self):
        inputs = {"files": ["rule.py"], "profile": "python-build"}
        self.source.write_text("def total(pennies):\n    return sum(\n", encoding="utf-8")
        bad = self.action("quality.preview", cli=True, **inputs)
        self.assert_digest(bad["revision"])
        limits = {key: value * 3 for key, value in bad["estimate"].items()}
        self.action("governance.policy", mode="approved", tools=["quality"], limits=limits, max_dispatches=3)
        self.denied("quality.run", revision=bad["revision"], grant_id="missing", run_id="no-authority", **inputs)
        old_id = self.grant(bad, "broken-source")
        runs = {"revision": bad["revision"], "grant_id": old_id, "run_id": "failed-build", **inputs}
        failed = self.action("quality.run", **runs)
        self.assertEqual(failed["status"], "failed")
        self.assert_digest(failed["evidence_sha256"])
        self.assertFalse(self.action("quality.gate", cli=True, run_id="failed-build")["passed"])
        self.denied("quality.run", **{**runs, "run_id": "spent-grant"})
        self.source.write_text("def total(pennies):\n    return sum(int(value) for value in pennies)\n", encoding="utf-8")
        updated = {**inputs, "retest_of": "failed-build"}
        new = self.action("quality.preview", **updated)
        self.assertNotEqual(new["revision"], bad["revision"])
        allowed = self.grant(new, "repair-review")
        passed = self.action("quality.run", cli=True, revision=new["revision"], grant_id=allowed,
                             run_id="verified-build", **updated)
        self.assertEqual(passed["status"], "passed")
        self.assert_digest(passed["evidence_sha256"])
        self.assertTrue(self.action("quality.gate", run_id="verified-build")["passed"])
        self.source.write_bytes(self.initial)
        self.assertFalse(self.action("quality.gate", run_id="verified-build")["passed"])
        self.assertEqual(self.git("rev-parse", "HEAD"), self.baseline)
        self.assertEqual(self.remote_head(), self.baseline)
        self.assert_no_worker()
