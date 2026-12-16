"""Independent rendered acceptance of the installed v1.8 workspace."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import test_v18_accept_continuity as continuity_fixture
import test_v18_accept_workspace as workspace_fixture
from test_v17_accept_browser import DRIVER


FIRST = "Check the fictional library catalogue."
SECOND = "Review the fictional reservation alerts."
ANSWER = "Read only the named synthetic catalogue fields."


WORKSPACE_ACTIONS = r"""
    await send('Page.navigate', { url: origin + '/' });
    const mount = 'document.querySelector("#workspace-v18")';
    await waitFor(`Boolean(${mount} && !${mount}.hidden && ${mount}.getClientRects().length)`,
      'workspace is the default installed page');
    const first = JSON.stringify(sampleData.first);
    const second = JSON.stringify(sampleData.second);
    const answer = JSON.stringify(sampleData.answer);
    const firstTitle = JSON.stringify(sampleData.firstTitle);
    const secondTitle = JSON.stringify(sampleData.secondTitle);
    const query = (selector, text) => `Array.from(document.querySelectorAll(${JSON.stringify(selector)}))
      .find(node => node.textContent.trim() === ${text} && !node.disabled && node.getClientRects().length)`;
    async function press(expr, label) {
      await waitFor(`Boolean(${expr})`, label);
      await evaluate(`${expr}.click()`);
    }
    async function compare() {
      await press(query('#workspace-v18 .workspace-thread-title', firstTitle), 'first saved thread');
      const compareButton = `Array.from(document.querySelectorAll('#workspace-v18 button'))
        .find(el => el.getAttribute('aria-label') === 'Compare ' + ${secondTitle})`;
      await press(compareButton, 'independent second comparison thread');
      await waitFor(`(() => {
        const panes = document.querySelectorAll('#workspace-v18 .workspace-pane');
        return panes.length === 2
          && panes[0].querySelector('[role=log]')?.innerText.includes(${first})
          && panes[1].querySelector('[role=log]')?.innerText.includes(${second})
          && !panes[0].querySelector('[role=log]')?.innerText.includes(${second})
          && !panes[1].querySelector('[role=log]')?.innerText.includes(${first});
      })()`, 'two responsive panes with isolated conversation content');
    }
    await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    await compare();
    const geometry = `Array.from(document.querySelectorAll('#workspace-v18 .workspace-pane')).map(pane => {
      const rect = pane.getBoundingClientRect();
      return {x: rect.x, y: rect.y, right: rect.right};
    })`;
    const wide = await evaluate(geometry);
    assert(wide[0].x < wide[1].x, 'Wide comparison panes are not side by side');
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: false });
    await waitFor(`innerWidth === 360 && (${geometry})[1].y > (${geometry})[0].y`, 'narrow panes stack');
    const narrow = await evaluate(`document.documentElement.scrollWidth`);
    assert(narrow <= 362, 'Workspace overflows the narrow viewport');
    await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
    const firstPane = '#workspace-v18 .workspace-pane:first-child';
    await press(query(`${firstPane} summary`, JSON.stringify('Organize thread')), 'open organizer');
    await press(query(`${firstPane} button`, JSON.stringify('Pin thread')), 'pin first thread');
    await waitFor(`Boolean(${query(`${firstPane} button`, JSON.stringify('Unpin thread'))})`, 'server acknowledged pin');
    const field = `document.querySelector(${JSON.stringify(`${firstPane} textarea`)})`;
    await waitFor(`Boolean(${field} && !${field}.disabled)`, 'pending decision answer');
    await evaluate(`(() => {
      const input = ${field};
      input.value = ${answer};
      input.dispatchEvent(new Event('input', { bubbles: true }));
    })()`);
    await press(query(`${firstPane} button`, JSON.stringify('Send answer')), 'submit first thread decision');
    await waitFor(`document.querySelector('${firstPane} [role=log]')?.innerText.includes(${answer})`, 'saved answer');
    const before = await evaluate('performance.timeOrigin');
    await send('Page.reload', { ignoreCache: true });
    await waitFor(`performance.timeOrigin !== ${before} && Boolean(${mount} && !${mount}.hidden)`, 'real workspace reload');
    await compare();
    await waitFor(`document.querySelector('${firstPane} [role=log]')?.innerText.includes(${answer})`, 'answer persists after reload');
    const organizationHeading = query(`${firstPane} summary`, JSON.stringify('Organize thread'));
    if (await evaluate(`!(${organizationHeading})?.parentElement.open`)) await press(organizationHeading, 'reopen organizer');
    await waitFor(`Boolean(${query(`${firstPane} button`, JSON.stringify('Unpin thread'))})`, 'pin persists after reload');
"""


def workspace_driver(actions=WORKSPACE_ACTIONS):
    start = DRIVER.index("    await send('Page.navigate', { url: origin + '/' });")
    finish = DRIVER.index("    assert(!unexpectedDialog", start)
    return DRIVER[:start] + actions + DRIVER[finish:]


@unittest.skipUnless(workspace_fixture.ENABLED and os.environ.get("PROJECT_OS_V18_CHROMIUM"),
                     "enable v1.8 acceptance and set PROJECT_OS_V18_CHROMIUM to the installed browser binary")
class V18RenderedWorkspace(workspace_fixture.InstalledWorkspace):
    def test_wide_narrow_compare_reload_and_saved_decision(self):
        browser = Path(os.environ["PROJECT_OS_V18_CHROMIUM"]).resolve(strict=True)
        node = shutil.which("node")
        self.assertTrue(node, "Rendered acceptance requires Node.js 22 or newer")
        first = self.draft_thread("rendered-first", FIRST)
        second = self.draft_thread("rendered-second", SECOND)
        run = subprocess.run([node, "-e", workspace_driver(), str(browser), str(self.base / "Browser Profile"), self.origin,
                              json.dumps({"first": FIRST, "second": SECOND, "answer": ANSWER,
                                          "firstTitle": first["title"], "secondTitle": second["title"]}), "workspace"],
                             env=self.env, cwd=self.base, capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(json.loads(run.stdout), {"mode": "workspace", "passed": True})
        one = self.invoke_action("workspace.show", cli=True, id=first["id"])["thread"]
        two = self.invoke_action("workspace.show", cli=True, id=second["id"])["thread"]
        self.assertTrue(one["pinned"])
        self.assertFalse(two["pinned"])
        goal_messages = self.invoke_action("orchestrator.show", cli=True, id="rendered-first", conversation=True)["messages"]
        self.assertIn(ANSWER, [row["text"] for row in goal_messages if row["author"] == "operator"])
        other_messages = self.invoke_action("orchestrator.show", cli=True, id="rendered-second", conversation=True)["messages"]
        self.assertNotIn(ANSWER, [row["text"] for row in other_messages])
        self.assert_no_worker()


CONTINUITY_ACTIONS = r"""
    await send('Page.navigate', { url: origin + '/#orchestrator/' + sampleData.id });
    const controlButton = name => `Array.from(document.querySelectorAll('.v17-conversation button')).find(el =>
      el.textContent.trim() === ${JSON.stringify(name)} && !el.disabled && el.getClientRects().length)`;
    async function press(node, name) {
      await waitFor(`Boolean(${node})`, name);
      await evaluate(`${node}.click()`);
    }
    const disclosure = `Array.from(document.querySelectorAll('.v17-conversation summary')).find(el =>
      el.textContent.trim() === 'Specify repository scope and routes')`;
    await press(disclosure, 'open reviewed scope controls');
    const path = `document.querySelector('.v17-conversation textarea[placeholder*="One workspace-relative"]')`;
    const inspect = controlButton('Inspect repository baseline');
    await waitFor(`Boolean(${inspect} || ${path})`, 'repository basis inspection');
    if (await evaluate(`Boolean(${inspect})`)) await evaluate(`${inspect}.click()`);
    await waitFor(`Boolean(${path})`, 'new-file scope form');
    await evaluate(`(() => {
      const target = ${path};
      const form = target.closest('form');
      function field(container, title) {
        return Array.from(container.querySelectorAll('label')).find(el => el.firstChild.textContent.trim() === title)
          .querySelector('input, select, textarea');
      }
      function set(input, value) {
        input.value = value;
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
      }
      function group(title) {
        return Array.from(form.querySelectorAll('fieldset')).find(el => el.firstChild.textContent === title);
      }
      function worker(box, provider, name, model) {
        set(field(box, 'Provider'), provider);
        set(field(box, 'Registered worker'), name);
        set(field(box, 'Exact model'), model);
        set(field(box, 'Token estimate'), '120');
        set(field(box, 'Time limit (seconds)'), '20');
      }
      set(target, 'v18_fresh_work.py');
      set(field(form, 'Independent check profile'), 'python-build');
      worker(group('Planning worker'), 'codex-subscription', 'planner-fixture', 'gpt-6.2-sol');
      worker(group('Execution worker 1'), 'codex-subscription', 'primary-fixture', 'gpt-6.2-sol');
      group('Execution worker 1').querySelector('input[value=implementation]').click();
      Array.from(form.querySelectorAll('summary')).find(el => el.textContent.trim() === 'Automatic continuity').click();
      field(form, 'Enable automatic continuity for this workflow').click();
      Array.from(form.querySelectorAll('button')).find(el => el.textContent.trim() === 'Bind alternate route').click();
      const binding = group('Continuity route');
      set(field(binding, 'Primary worker'), 'primary-fixture');
      set(field(binding, 'Primary local account ID'), 'primary-plan');
      worker(group('Alternate worker'), 'claude-subscription', 'alternate-fixture', 'claude-haiku-5-5');
      set(field(binding, 'Alternate local account ID'), 'alternate-plan');
      const near = field(binding, 'Allow switching before exhaustion');
      if (near.checked) throw Error('Pre-exhaustion continuity must be separately opted in');
      near.click();
    })()`);
    await press(controlButton('Save reviewed scope'), 'save pre-exhaustion choice in the exact reviewed policy');
    await waitFor(`Boolean(${controlButton('Authorize reviewed workflow')}) &&
       document.querySelector('.v17-conversation').innerText.includes('Approval digest')`, 'reviewable but unapproved scope');
"""


@unittest.skipUnless(workspace_fixture.ENABLED and os.environ.get("PROJECT_OS_V18_CHROMIUM"),
                     "enable v1.8 acceptance and set PROJECT_OS_V18_CHROMIUM")
class V18RenderedContinuity(workspace_fixture.InstalledWorkspace):
    def setUp(self):
        workspace_fixture.CandidateFixture.setUp(self)
        continuity_fixture.V18RecordedContinuity.prepare(self)
        self.cli("agent", "register", "planner-fixture", "--provider", "codex", "--scope", "sessions",
                 "--capability", "session-worker")
        started = self.dashboard_action("open")
        self.addCleanup(self.dashboard_action, "stop")
        self.origin = started["url"].rstrip("/")
        self.token = self.read_console()["csrf_token"]
        self.serial = 0

    def test_near_limit_requires_a_rendered_explicit_opt_in_in_reviewed_policy(self):
        browser = Path(os.environ["PROJECT_OS_V18_CHROMIUM"]).resolve(strict=True)
        node = shutil.which("node")
        self.assertTrue(node)
        for provider, account in ((continuity_fixture.CODEX, "primary-plan"),
                                  (continuity_fixture.CLAUDE, "alternate-plan")):
            self.invoke_action("subscriptions.observe", provider=provider, account=account,
                               observed_at=workspace_fixture.utc(), windows=[{"id": "primary", "remaining_percent": 80}])
        seeded = self.draft_thread("near-limit-ui", "Create a new synthetic source file for the quota fixture.")
        result = subprocess.run([node, "-e", workspace_driver(CONTINUITY_ACTIONS), str(browser),
                                 str(self.base / "Continuity Browser Profile"), self.origin,
                                 json.dumps({"id": seeded["source_id"]}), "continuity"],
                                env=self.env, cwd=self.base, text=True, capture_output=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stderr)
        workflow = self.invoke_action("orchestrator.show", cli=True, id=seeded["source_id"])
        fallback, = workflow["policy"]["continuity"]["fallbacks"]
        self.assertTrue(fallback["switch_before_exhaustion"])
        self.assertEqual(fallback["from_account"], "primary-plan")
        self.assertEqual(fallback["account"], "alternate-plan")
        self.assertEqual(fallback["route"]["provider"], continuity_fixture.CLAUDE)
        self.assertEqual(workflow["status"], "ready")
        self.assertIsNone(workflow.get("approval"))
        self.assertEqual(self.invoke_action("sessions.list", cli=True)["items"], [])
        self.assert_no_worker()
