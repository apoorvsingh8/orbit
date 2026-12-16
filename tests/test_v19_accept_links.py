"""Public Orbit deep-link generation and scope checks through an installed ZIP."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import subprocess
import sys
from urllib.parse import parse_qs, urlencode, urlsplit
import unittest

import test_v18_accept_workspace as workspace_fixture


ENABLED = os.environ.get("PROJECT_OS_V19_ACCEPT") == "1"
TASK_ID = "review-fixture"
HOME_TITLE = "Review the home project's fictional report"
OTHER_TITLE = "Review the other project's private synthetic report"


class InstalledLinks(workspace_fixture.InstalledWorkspace):
    def link(self, kind, identity=None, *, project=None, parent=None, accepted=True):
        args = ["--root", self.workspace, "link", kind]
        if identity is not None:
            args.append(identity)
        if project is not None:
            args.extend(("--project", project))
        if parent is not None:
            args.extend(("--parent", parent))
        args.extend(("--install-dir", self.install, "--no-start", "--json"))
        process = self.invoke(self.install / "orbit", *args)
        if not accepted:
            self.assertNotEqual(process.returncode, 0)
            self.assertNotIn("http://127.0.0.1", process.stdout)
            return None
        self.assertEqual(process.returncode, 0, process.stderr)
        record = json.loads(process.stdout)
        self.assertEqual(record["schema_version"], 1)
        self.assertEqual(record["kind"], kind)
        self.assertEqual(record["project_id"], project or "candidate")
        self.assertEqual(record.get("id"), identity)
        self.assertEqual(record.get("parent"), parent)
        split = urlsplit(record["url"])
        self.assertEqual((split.scheme, split.hostname, split.path), ("http", "127.0.0.1", "/"))
        self.assertTrue(split.port)
        self.assertFalse(split.query or split.username or split.password)
        self.assertNotIn(str(self.base), record["url"])
        self.assertNotIn(self.token, record["url"])
        self.assertIn(record["url"], record["markdown"])
        return record

    def query(self, record):
        fragment = urlsplit(record["url"]).fragment
        page, _, params = fragment.partition("//link?")
        self.assertTrue(page and params)
        values = {key: items[0] for key, items in parse_qs(params).items()}
        self.assertTrue(values["workspace"])
        self.assertEqual(values["project"], record["project_id"])
        self.assertEqual(values["kind"], record["kind"])
        return values

    def resolve(self, query, *, accepted):
        status, headers, data = self.request(
            "GET", "/api/deep-link?" + urlencode(query), headers={"Sec-Fetch-Site": "same-origin"},
        )
        self.assertIsNone(headers.get("Access-Control-Allow-Origin"))
        if accepted:
            self.assertEqual(status, 200, data)
        else:
            self.assertIn(status, (400, 403, 404, 409, 410, 422), data)
        self.assertNotIn(self.token, json.dumps(data))
        return data

    def other_workspace(self):
        other = self.base / "Other Project"
        self.cli("init", "other", root=other)
        self.cli("task", "add", TASK_ID, OTHER_TITLE, root=other)
        self.cli("projects", "add", "other", other)
        setup = self.install / "setup.py"
        args = ("--workspace", other, "--install-dir", self.install, "--no-browser", "--port", "0")
        launched = self.json_cli(setup, "dashboard", "open", *args)
        self.addCleanup(self.json_cli, setup, "dashboard", "stop", *args)
        return launched["url"].rstrip("/")


    def verified_deliverable(self):
        title = "Publish the fictional Harbor report"
        artifact = "reports/harbor.md"
        plan = self.invoke_action("planning.draft", id="harbor-link", goal=title, artifact=artifact)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.invoke_action("planning.approve", id=plan["id"], digest=plan["digest"], expires=expires)
        job, = plan["jobs"]
        self.link("deliverable", job["id"], parent=plan["id"], accepted=False)
        run = "recorded-link-evidence-fixture"
        approved_bytes = b"# Harbor fixture\n\nOnly synthetic evidence.\n"
        payload = self.install / "releases" / (self.install / "current").read_text().strip()
        stage = ("from pathlib import Path; import sys;"
                 "sys.path.insert(0, sys.argv[1]);"
                 "from project_os.planning import begin_execution, record_candidate;"
                 "root,plan,job,digest,run=sys.argv[2:];"
                 "begin_execution(Path(root),plan,job,plan_digest=digest,run_id=run);"
                 "record_candidate(Path(root),plan,job,plan_digest=digest,run_id=run,content=sys.stdin.buffer.read())")
        recorded = subprocess.run(
            [sys.executable, "-I", "-B", "-c", stage, str(payload), str(self.workspace), plan["id"],
             job["id"], plan["digest"], run], input=approved_bytes, env=self.env,
            cwd=self.base, capture_output=True, timeout=15,
        )
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.invoke_action("planning.verify", id=plan["id"], job_id=job["id"], run_id=run)
        link = self.link("deliverable", job["id"], parent=plan["id"])
        target = self.query(link)
        self.assertEqual(target["revision"], sha256(approved_bytes).hexdigest())
        metadata = self.resolve(target, accepted=True)
        self.assertEqual(metadata["revision"], target["revision"])
        self.assertNotIn("Only synthetic evidence", json.dumps(metadata))
        return artifact, plan, job, link

@unittest.skipUnless(ENABLED, "set PROJECT_OS_V19_ACCEPT=1 for installed deep-link acceptance")
class V19Links(InstalledLinks):
    def test_link_resolves_the_explicit_target_and_rejects_stale_and_wrong_workspace(self):
        self.cli("task", "add", TASK_ID, HOME_TITLE)
        other_origin = self.other_workspace()
        before = self.state_hashes()
        home = self.link("task", TASK_ID)
        own_query = self.query(home)
        self.assertTrue(home["url"].startswith(self.origin + "/#"))
        other = self.link("task", TASK_ID, project="other")
        other_query = self.query(other)
        self.assertTrue(other["url"].startswith(other_origin + "/#"))
        self.assertNotEqual(own_query["workspace"], other_query["workspace"])

        target = json.dumps(self.resolve(own_query, accepted=True))
        self.assertIn(HOME_TITLE, target)
        self.assertNotIn(OTHER_TITLE, target)
        for name, wrong_query in (
            ("valid target belongs to a different direct dashboard", other_query),
            ("stale workspace identity", {**own_query, "workspace": other_query["workspace"]}),
            ("missing task", {**own_query, "id": "missing-fixture"}),
            ("unknown kind", {**own_query, "kind": "provider-account"}),
            ("malformed path id", {**own_query, "id": "../reports/sensitive"}),
        ):
            with self.subTest(denial=name):
                body = json.dumps(self.resolve(wrong_query, accepted=False))
                self.assertNotIn(OTHER_TITLE, body)
                self.assertNotIn(HOME_TITLE, body)
        self.assertEqual(self.read_console()["project_id"], "candidate")
        self.link("task", "not-present", accepted=False)
        self.link("task", TASK_ID, project="unregistered", accepted=False)
        self.link("task", "../reports", accepted=False)
        after = self.state_hashes()
        self.assertEqual({k: v for k, v in before.items() if k.startswith(("events/", "commands/"))},
                         {k: v for k, v in after.items() if k.startswith(("events/", "commands/"))})
        self.assert_no_worker()

    def test_verified_deliverable_link_fails_closed_after_artifact_changes(self):
        artifact, plan, job, link = self.verified_deliverable()
        target = self.query(link)
        self.workspace.joinpath(artifact).write_bytes(b"Changed bytes in disposable fixture.\n")
        stale = self.resolve(target, accepted=False)
        self.assertEqual(stale.get("error"), "target_stale", stale)
        self.link("deliverable", job["id"], parent=plan["id"], accepted=False)
        self.assert_no_worker()

    def test_missing_target_cannot_start_a_dashboard_and_no_start_is_honored(self):
        self.cli("task", "add", TASK_ID, HOME_TITLE)
        self.dashboard_action("stop")
        self.link("task", TASK_ID, accepted=False)
        missing = self.invoke(self.install / "orbit", "--root", self.workspace, "link", "task", "missing-target",
                              "--install-dir", self.install, "--json")
        self.assertNotEqual(missing.returncode, 0)
        self.assertNotIn("http://127.0.0.1", missing.stdout)
        self.assertEqual(self.dashboard_action("status")["status"], "stopped")
        self.assert_no_worker()
