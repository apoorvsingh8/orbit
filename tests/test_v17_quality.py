"""Synthetic workspaces. Opt in to disposable subprocess and Git checks explicitly."""

from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import governance, quality
from project_os.store import Store

PROCESS = os.getenv("PROJECT_OS_TEST_QUALITY") == "1"


@unittest.skipUnless(os.name == "posix", "POSIX only")
class QualityTests(unittest.TestCase):
    def setUp(self):
        scratch = TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name).resolve()
        Store(self.root).transact(lambda _: ("project.created", {"id": "quality", "mode": "init"}), creating=True)
        self.source = self.root / "app.py"
        self.source.write_text("value = 2\n")
        self.spec = {"files": ["app.py"], "profile": "python-build"}
        self.expiry = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        self.gov("policy", mode="approved", tools=["quality"], max_dispatches=8,
                 limits={**quality.ESTIMATE, "wall_seconds": 100})

    def qa(self, action, **payload):
        return quality.handle(self.root, "quality." + action, payload)

    def gov(self, action, **payload):
        return governance.handle(self.root, "governance." + action, payload)

    def approve(self, identity, spec=None):
        inputs = spec or self.spec
        preview = self.qa("preview", **inputs)
        grant = self.gov("request", id="grant-" + identity, scope=preview["scope"], estimate=preview["estimate"])
        self.gov("approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=self.expiry)
        return dict(**inputs, run_id=identity, grant_id=grant["id"], revision=preview["revision"])

    def test_unsafe_or_extra_scope(self):
        (self.root / "link.py").symlink_to(self.source)
        (self.root / "sub").symlink_to(self.root)
        (self.root / "other.py").hardlink_to(self.source)
        for paths in [["../app.py"], ["/app.py"], [".project-os/data.py"], ["link.py"], ["sub/app.py"],
                      ["app.py", "app.py"], ["other.py"], ["secret.pem"]]:
            with self.subTest(paths=paths), self.assertRaises(ValueError):
                self.qa("preview", profile="python-build", files=paths)
        with self.assertRaises(ValueError):
            self.qa("preview", **self.spec, command="echo test")
        with patch.object(quality.sys, "platform", "win32"):
            self.assertFalse(any(row["available"] for row in self.qa("list")["items"]))
            with self.assertRaises(ValueError):
                self.qa("preview", **self.spec)

    def test_changed_or_unapproved_never_dispatches(self):
        payload = self.approve("dry")
        with patch.object(quality, "_execute") as execute:
            with self.assertRaises(ValueError):
                self.qa("run", **{**payload, "grant_id": "missing"})
            with self.assertRaises(ValueError):
                self.qa("run", **payload, assertions=[{"path": "app.py", "contains": "2"}])
            self.source.write_text("value=3")
            with self.assertRaises(ValueError):
                self.qa("run", **payload)
            self.source.write_text("value = 2\n")
            self.gov("revoke", id=payload["grant_id"])
            with self.assertRaises(ValueError):
                self.qa("run", **payload)
            execute.assert_not_called()
        self.assertFalse(self.qa("gate", run_id="dry")["passed"])

    def test_unknown_process_outcome_holds_budget(self):
        payload = self.approve("lost")
        with patch.object(quality, "_execute", side_effect=OSError):
            with self.assertRaises(OSError):
                self.qa("run", **payload)
        self.assertEqual(self.qa("status", run_id="lost")["status"], "uncertain")
        self.assertEqual(self.gov("status")["usage"]["uncertain"], 1)
        with self.assertRaises(ValueError):
            self.qa("run", **payload)

    def test_exit_alone_cannot_pass(self):
        with patch.object(quality, "_execute", return_value=[]):
            receipt = self.qa("run", **self.approve("empty"))
        self.assertEqual(receipt["status"], "blocked")
        self.assertFalse(self.qa("gate", run_id="empty")["passed"])

    @unittest.skipUnless(PROCESS, "Set PROJECT_OS_TEST_QUALITY=1")
    def test_build_repair_gate_tamper_and_replay(self):
        self.source.write_text("value=(\n")
        inputs = self.approve("broken")
        receipt = self.qa("run", **inputs)
        self.assertEqual(receipt["status"], "failed")
        self.assertEqual(receipt["repairs"][0]["paths"], ["app.py"])
        retry = dict(**self.spec, retest_of="broken")
        with self.assertRaises(ValueError):
            self.qa("preview", **retry)
        with self.assertRaises(ValueError):
            self.qa("run", **{**inputs, "run_id": "reuse"})
        self.source.write_text("raise ValueError('not imported by compiler')\n")
        with self.assertRaises(ValueError):
            self.qa("preview", **retry, assertions=[{"path": "app.py", "contains": "raise"}])
        self.assertEqual(self.qa("run", **self.approve("fixed", retry))["status"], "passed")
        self.assertTrue(self.qa("gate", run_id="fixed")["passed"])
        self.source.write_text("pass\n")
        self.assertEqual(self.qa("gate", run_id="fixed")["status"], "stale")
        path = quality._path(self.root, "fixed")
        saved = json.loads(path.read_text())
        saved["checks"] = []
        saved.pop("evidence_sha256")
        saved["evidence_sha256"] = quality._digest(saved)
        path.write_text(json.dumps(saved))
        with self.assertRaises(ValueError):
            self.qa("gate", run_id="fixed")

    @unittest.skipUnless(PROCESS, "Set PROJECT_OS_TEST_QUALITY=1")
    def test_static_preview_and_independent_assertions(self):
        page = self.root / "index.html"
        page.write_text('<title>Sample</title><body><img src="absent.svg">Hello</body>')
        spec = {"files": ["index.html"], "profile": "web-smoke",
                "assertions": [{"path": "index.html", "contains": "Ready"}]}
        failed = self.qa("run", **self.approve("badweb", spec))
        self.assertEqual(len(failed["gaps"]), 2)
        self.assertNotIn("Ready", json.dumps(failed))
        page.write_text("<title>Sample</title><body>Ready</body>")
        passed = self.qa("run", **self.approve("web", dict(**spec, retest_of="badweb")))
        self.assertTrue(passed["checks"][0]["body_content"])
        self.assertTrue(self.qa("gate", run_id="web")["passed"])

    @unittest.skipUnless(PROCESS and sys.platform == "darwin", "Opt-in macOS test sandbox")
    def test_independent_operator_probe_catches_green_test_suite(self):
        (self.root / "test_app.py").write_text(
            "import unittest, app\nclass Tests(unittest.TestCase):\n"
            " def test_exists(self): self.assertTrue(callable(app.total))\n")
        self.source.write_text("def total(a, b): return a - b")
        spec = {"profile": "python-tests", "files": ["app.py", "test_app.py"],
                "probes": [{"function": "total", "args": [104, 52], "expected": 156}]}
        failed = self.qa("run", **self.approve("weak", spec))
        self.assertTrue(failed["checks"][-2]["passed"])
        self.assertEqual(failed["gaps"], ["probe app.py unexpected_result"])
        self.source.write_text("def total(a, b): return a + b")
        retry = dict(**spec, retest_of="weak")
        with self.assertRaises(ValueError):
            self.qa("preview", **{**retry, "probes": []})
        self.assertEqual(self.qa("run", **self.approve("strong", retry))["status"], "passed")
        self.assertTrue(self.qa("gate", run_id="strong")["passed"])

    @unittest.skipUnless(PROCESS and sys.platform == "darwin", "Opt-in macOS test sandbox")
    def test_real_sandboxed_failure_and_retest(self):
        check = self.root / "test_app.py"
        check.write_text(
            "import os, unittest, app\n"
            "class Tests(unittest.TestCase):\n"
            " def test_value(self): self.assertEqual(app.value, 3)\n"
            " def test_boundary(self):\n"
            "  self.assertRaises(PermissionError, os.listdir, '/')\n"
            "  self.assertRaises(PermissionError, open, 'out', 'w')\n"
            "  self.assertNotIn('HOME', os.environ)\n"
        )
        spec = {"profile": "python-tests", "files": ["app.py", "test_app.py"]}
        failed = self.qa("run", **self.approve("bad", spec))
        self.assertIn("unittest test_failure", failed["gaps"])
        self.source.write_text("value = 3\n")
        retry = dict(**spec, retest_of="bad")
        good = self.qa("run", **self.approve("passed", retry))
        self.assertEqual(good["checks"][-1]["count"], 2)
        self.assertTrue(self.qa("gate", run_id="passed")["passed"])
        check.write_text("import unittest\n")
        with self.assertRaises(ValueError):
            self.qa("preview", **retry)

    @unittest.skipUnless(PROCESS and shutil.which("git"), "Opt-in disposable Git test")
    def test_private_proposal_and_merge(self):
        from project_os import repository

        def repo(action, **payload):
            return repository.handle(self.root, "repository." + action, payload)

        repository._git(self.root, "init", "-b", "main")
        repository._git(self.root, "add", "app.py")
        repository._git(self.root, "commit", "-m", "fixture")
        candidate = repo("propose", id="change", base=repo("inspect")["base"], worker="builder",
                         scope=["app.py"], edits={"app.py": "value=4\n"})
        ref = {"id": candidate["id"], "digest": candidate["digest"]}
        spec = dict(**self.spec, proposal=ref, assertions=[{"path": "app.py", "contains": "value=4"}])
        self.assertEqual(self.qa("run", **self.approve("private", spec))["status"], "passed")
        self.assertEqual(self.source.read_text(), "value = 2\n")
        with self.assertRaises(ValueError):
            quality.verify_proposal(self.root, "private", "wrong", ref["digest"], self.root)
        repo("review", **ref, reviewer="checker", expires=self.expiry, decision="approve", run_id="private")
        repo("merge", **ref)
        self.assertEqual(self.source.read_text(), "value=4\n")

    def browser_spec(self):
        return {"files": ["index.html", "script.js"], "profile": "web-smoke",
                "browser": {"entry": "index.html", "steps": [
                    {"text": "Start"}, {"click": "save"}, {"text": "Saved"}]}}

    def browser_page(self, script):
        (self.root / "index.html").write_text(
            '<title>Offline QA</title><body><button data-testid="save">Start</button>'
            '<script src="script.js"></script></body>')
        (self.root / "script.js").write_text(script)

    def test_browser_scope_and_platform(self):
        self.browser_page("void 0")
        spec = self.browser_spec()
        with patch.dict(os.environ, {"PROJECT_OS_CHROMIUM_SHA256": ""}):
            self.assertFalse(self.qa("list")["browser_configured"])
            with self.assertRaises(ValueError):
                self.qa("preview", **spec)
        with patch.object(quality.quality_browser, "binary") as binary:
            for browser in ({"entry": "https://example.invalid/", "steps": [{"text": "A"}]},
                            {"entry": "index.html", "steps": [{"click": "save"}]},
                            {"entry": "index.html", "steps": [{"evaluate": "1"}, {"text": "a"}]},
                            {"entry": "index.html", "steps": [{"text": "x"}] * 13}):
                with self.assertRaises(ValueError):
                    self.qa("preview", **{**spec, "browser": browser})
            binary.assert_not_called()

    @unittest.skipUnless(PROCESS and os.getenv("PROJECT_OS_TEST_QUALITY_BROWSER") == "1",
                         "Opt-in macOS offline Chromium")
    def test_browser_failure_interaction_retest_and_staleness(self):
        self.browser_page("void 0")
        spec = self.browser_spec()
        inputs = self.approve("browser-bad", spec)
        changed = {"entry": "index.html", "steps": [{"text": "Start"}]}
        with self.assertRaises(ValueError):
            self.qa("run", **{**inputs, "browser": changed})
        failed = self.qa("run", **inputs)
        self.assertEqual(failed["gaps"], ["browser index.html step_failed"])
        self.assertEqual(failed["checks"][-1]["completed_steps"], 2)
        self.browser_page("document.querySelector('button').onclick=e=>e.target.textContent='Saved'")
        retry = dict(**spec, retest_of="browser-bad")
        with self.assertRaises(ValueError):
            self.qa("preview", **{**retry, "browser": changed})
        good = self.qa("run", **self.approve("browser-good", retry))
        self.assertEqual(good["status"], "passed")
        rendered = good["checks"][-1]
        self.assertEqual(rendered["served"], ["index.html", "script.js"])
        self.assertEqual(rendered["completed_steps"], 3)
        self.assertRegex(rendered["screenshot_sha256"], "^[a-f0-9]{64}$")
        self.assertNotIn("Saved", json.dumps(good))
        self.assertTrue(self.qa("gate", run_id="browser-good")["passed"])
        with patch.dict(os.environ, {"PROJECT_OS_CHROMIUM_SHA256": "0" * 64}):
            self.assertFalse(self.qa("gate", run_id="browser-good")["passed"])
        self.browser_page("void 0")
        self.assertFalse(self.qa("gate", run_id="browser-good")["passed"])

    @unittest.skipUnless(PROCESS and os.getenv("PROJECT_OS_TEST_QUALITY_BROWSER") == "1",
                         "Opt-in macOS offline Chromium")
    def test_browser_security_policy_blocks_out_of_scope_request(self):
        self.browser_page("fetch('https://blocked.invalid/data').catch(()=>{});"
                          "document.querySelector('button').onclick=e=>e.target.textContent='Saved'")
        result = self.qa("run", **self.approve("browser-network", self.browser_spec()))
        self.assertEqual(result["gaps"], ["browser index.html page_error"])
        self.assertFalse(self.qa("gate", run_id="browser-network")["passed"])

    @unittest.skipUnless(PROCESS and sys.platform == "darwin", "Opt-in macOS test sandbox")
    def test_private_sqlite_scratch_and_cleanup(self):
        (self.root / "test_db.py").write_text("""
import os, socket, sqlite3, tempfile, unittest
from pathlib import Path

class Storage(unittest.TestCase):
    def test_private(self):
        root = Path(os.environ["TMPDIR"])
        self.assertEqual(root, Path(tempfile.gettempdir()))
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "data.sqlite"
            self.assertEqual(path.parent.parent, root)
            db = sqlite3.connect(path)
            db.execute("create table data(value int)")
            db.execute("insert into data values (1250)")
            db.commit()
            db.close()
            db = sqlite3.connect(path)
            self.assertEqual(db.execute("select value from data").fetchone(), (1250,))
            db.close()
        self.assertFalse(path.exists())
        (root / "leftover").write_text("removed by controller")
        for outside in (Path.cwd() / "app.py", root.parent / "other", Path.cwd() / "new"):
            self.assertRaises(PermissionError, outside.write_text, "denied")
        with socket.socket() as sock:
            self.assertRaises(PermissionError, sock.bind, ("127.0.0.1", 0))
        self.assertRaises(PermissionError, os.posix_spawn, "/usr/bin/true", ["true"], {})
""")
        spec = {"profile": "python-tests", "files": ["app.py", "test_db.py"]}
        with patch.object(quality.subprocess, "run", wraps=quality.subprocess.run) as runs:
            result = self.qa("run", **self.approve("db", spec))
        paths = [Path(call.kwargs["env"]["TMPDIR"]) for call in runs.call_args_list
                 if "TMPDIR" in call.kwargs.get("env", {})]
        self.assertEqual(len(paths), 1)
        self.assertFalse(paths[0].parent.exists())
        self.assertEqual(result["status"], "passed", result["gaps"])
        self.assertEqual(self.source.read_text(), "value = 2\n")
