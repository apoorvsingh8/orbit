"""Installed Orbit link startup and browser history regressions."""

from datetime import datetime, timedelta, timezone
import json
import socket
import subprocess
import sys
import unittest
from urllib.parse import urlencode

from test_v19_accept_browser import CHROMIUM, run_chrome
from test_v19_accept_links import ENABLED, HOME_TITLE, TASK_ID, InstalledLinks


BROWSER = r"""
    const panel = 'document.querySelector("#orbit-deep-link")';
    const picker = 'document.querySelector("#project-select")';
    const linkedHash = new URL(sampleData.task).hash;

    async function selected(title) {
      await waitFor(`${panel}?.dataset.linkState === 'selected'
        && document.activeElement === ${panel}
        && ${panel}.querySelector('h2').textContent === ${JSON.stringify(title)}`, 'focused linked item');
    }

    await send('Page.navigate', {url: sampleData.task});
    await selected(sampleData.title);
    const before = await evaluate('performance.timeOrigin');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`performance.timeOrigin !== ${before}`, 'reloaded dashboard');
    await selected(sampleData.title);

    await evaluate("location.hash = 'workspace'");
    await waitFor(`!${panel} && location.hash === '#workspace'`, 'clear target on normal navigation');
    await evaluate("history.back()");
    await selected(sampleData.title);
    await evaluate("history.forward()");
    await waitFor(`!${panel} && location.hash === '#workspace'`, 'forward clears target');

    await waitFor(`${picker}.querySelector('[value=other]')`, 'actual enrolled project');
    const select = value => evaluate(`(() => {
      const input = ${picker};
      input.value = ${JSON.stringify(value)};
      input.dispatchEvent(new Event('change'));
    })()`);
    await select('other');
    await evaluate(`location.hash = ${JSON.stringify(new URL(sampleData.other).hash)}`);
    await waitFor(`${panel}?.dataset.linkState === 'unavailable' && ${picker}.value === 'other'
      && !${panel}.textContent.includes('private synthetic report')`, 'wrong link cannot change scope or reveal target');
    await evaluate(`location.hash = ${JSON.stringify(linkedHash)}`);
    await selected(sampleData.title);
    assert.equal(await evaluate(`${picker}.value`), '', 'valid target restores the direct project scope');
    await select('other');
    await waitFor(`!${panel} && location.hash === '#tasks'`, 'explicit project switch clears target');

    await evaluate(`location.hash = ${JSON.stringify(new URL(sampleData.onboarding).hash)}`);
    await selected('Workspace setup');
    await waitFor("!document.querySelector('#onboarding').hidden", 'standalone onboarding destination');
    await evaluate(`location.hash = ${JSON.stringify(new URL(sampleData.deliverable).hash)}`);
    await selected('reports/link-preview.md');
    await waitFor("currentConsole().data?.project_id === 'candidate'", 'verified local console');
    await evaluate(`${panel}.querySelector('button').click()`);
    await waitFor(`${panel}.querySelector('.artifact-preview')?.textContent.includes('Synthetic linked preview')`,
      'exact verified report bytes load after clicking the preview control');
"""


@unittest.skipUnless(ENABLED, "enable installed Orbit acceptance with PROJECT_OS_V19_ACCEPT=1")
class OrbitDeepLinks(InstalledLinks):
    def test_start_on_actual_port_and_reject_cross_site_read(self):
        self.cli("task", "add", TASK_ID, HOME_TITLE)
        self.dashboard_action("stop")
        with socket.socket() as occupied:
            occupied.bind(("127.0.0.1", 0))
            occupied.listen()
            preferred = occupied.getsockname()[1]
            process = self.invoke(
                self.install / "orbit", "--root", self.workspace, "link", "task", TASK_ID,
                "--install-dir", self.install, "--port", preferred, "--json",
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            record = json.loads(process.stdout)
            self.assertNotIn(f":{preferred}/", record["url"])
            self.origin = self.dashboard_action("status")["url"].rstrip("/")
            self.assertTrue(record["url"].startswith(self.origin + "/#"))
        query = urlencode(self.query(record))
        status, _, denied = self.request(
            "GET", "/api/deep-link?" + query,
            headers={"Origin": "https://fixture.invalid", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(status, 403)
        self.assertNotIn(HOME_TITLE, json.dumps(denied))
        status, _, allowed = self.request("GET", "/api/deep-link?" + query)
        self.assertEqual(status, 200)
        self.assertEqual(allowed["title"], HOME_TITLE)
        for log in (self.install / "dashboards").glob("*/dashboard.log"):
            contents = log.read_text(encoding="utf-8")
            self.assertNotIn(query, contents)
        self.assert_no_worker()

    def test_resolve_current_approval_decision_plan_task_thread_and_session(self):
        plan = self.invoke_action("planning.draft", id="link-fixture-plan",
                                  goal="Review the fictional report.", artifact="reports/fixture.md")
        task = next(item for item in plan["tasks"] if item["id"])
        planner_link = self.query(self.link("task", task["id"], parent=plan["id"]))
        self.assertEqual(planner_link["revision"], plan["digest"])

        scope = {"plan": "standalone-plan", "digest": "a" * 64, "worker": "reviewer", "tool": "fixture",
                 "provider": "fixture", "model": "fixture-model", "target": "reports/fixture.md", "effect": "local_write"}
        estimate = {"tokens": 20, "wall_seconds": 10, "slots": 1, "cost_microusd": 0}
        grant = self.invoke_action("governance.request", id="sample-grant", scope=scope, estimate=estimate)
        approval = self.query(self.link("approval", grant["id"]))
        self.assertEqual(approval["revision"], grant["fingerprint"])
        self.assertEqual(self.resolve(approval, accepted=True)["status"], "pending")
        self.assertEqual(self.resolve({k: v for k, v in approval.items() if k != "revision"},
                                      accepted=False)["error"], "invalid_target")

        question = "May Orbit read the fictional inventory?"
        self.invoke_action("governance.question", id="synthetic-question", question=question)
        linked_question = self.query(self.link("decision", "synthetic-question"))
        self.assertEqual(self.resolve(linked_question, accepted=True)["title"], question)

        thread = self.draft_thread("synthetic-thread", "Review the fictional conversation topic.")
        linked_thread = self.query(self.link("thread", thread["id"]))
        self.assertEqual(self.resolve(linked_thread, accepted=True)["title"], thread["title"])
        reference = "fixture-private-provider-session-reference"
        self.invoke_action("sessions.adopt", id="synthetic-session", provider="claude-subscription", reference=reference)
        session = self.link("session", "synthetic-session")
        self.assertNotIn(reference, json.dumps(self.resolve(self.query(session), accepted=True)))

        release = self.install / "releases" / (self.install / "current").read_text().strip()
        replace_scope = (
            "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]);"
            "from project_os.governance import change_plan;"
            "change_plan(Path(sys.argv[2]),'standalone-plan','b'*64)"
        )
        revised = subprocess.run([sys.executable, "-I", "-B", "-c", replace_scope, str(release), str(self.workspace)],
                                 env=self.env, cwd=self.base, capture_output=True, timeout=10)
        self.assertEqual(revised.returncode, 0, revised.stderr)
        self.assertEqual(self.resolve(approval, accepted=False)["error"], "target_stale")
        self.link("approval", grant["id"], accepted=False)
        self.assert_no_worker()

    @unittest.skipUnless(CHROMIUM, "set PROJECT_OS_V19_CHROMIUM to the installed Chromium binary")
    def test_render_direct_reload_history_and_project_scope(self):
        self.cli("task", "add", TASK_ID, HOME_TITLE)
        self.other_workspace()
        task = self.link("task", TASK_ID)
        other = self.link("task", TASK_ID, project="other")
        onboarding = self.link("onboarding")
        artifact = "reports/link-preview.md"
        plan = self.invoke_action("planning.draft", id="preview-fixture", goal="Publish a fictional report.", artifact=artifact)
        expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
        self.invoke_action("planning.approve", id=plan["id"], digest=plan["digest"], expires=expires)
        job, = plan["jobs"]
        run = "preview-link-fixture"
        release = self.install / "releases" / (self.install / "current").read_text().strip()
        recorded = subprocess.run(
            [sys.executable, "-I", "-B", "-c",
             "import sys; from pathlib import Path; sys.path.insert(0,sys.argv[1]);"
             "from project_os.planning import begin_execution,record_candidate;"
             "root,plan,job,digest,run=sys.argv[2:];"
             "begin_execution(Path(root),plan,job,plan_digest=digest,run_id=run);"
             "record_candidate(Path(root),plan,job,plan_digest=digest,run_id=run,content=sys.stdin.buffer.read())",
             str(release), str(self.workspace), plan["id"], job["id"], plan["digest"], run],
            input=b"# Synthetic linked preview\n", env=self.env, cwd=self.base, capture_output=True, timeout=15,
        )
        self.assertEqual(recorded.returncode, 0, recorded.stderr)
        self.invoke_action("planning.verify", id=plan["id"], job_id=job["id"], run_id=run)
        deliverable = self.link("deliverable", job["id"], parent=plan["id"])
        before = self.state_hashes()
        run_chrome(self, BROWSER, "orbit-link-history", {
            "title": HOME_TITLE, "task": task["url"], "other": other["url"], "onboarding": onboarding["url"],
            "deliverable": deliverable["url"],
        })
        user_records = ("commands/", "events/")
        after = self.state_hashes()
        self.assertEqual({k: v for k, v in before.items() if k.startswith(user_records)},
                         {k: v for k, v in after.items() if k.startswith(user_records)})
        self.assert_no_worker()
