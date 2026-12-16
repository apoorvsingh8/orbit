"""Rendered Orbit v1.9 navigation and loading checks on a real installed dashboard."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest
from urllib.parse import urlencode

import test_v18_accept_browser as browser_fixture
import test_v18_accept_workspace as workspace_fixture
from test_orbit_visual_policy import EDGE_AUDIT
from test_v19_accept_guide import InstalledGuide
from test_v19_accept_links import HOME_TITLE, OTHER_TITLE, TASK_ID, InstalledLinks


ENABLED = os.environ.get("PROJECT_OS_V19_ACCEPT") == "1"
CHROMIUM = os.environ.get("PROJECT_OS_V19_CHROMIUM")
STATUS_INTERCEPTION = r"""
    let pausedStatus;
    let holdStatus = true;
"""
PAUSE_LOCAL_STATUS = r"""
      if (holdStatus && local && address.pathname === '/api/v1/status' && request.method === 'GET') {
        holdStatus = false;
        pausedStatus = requestId;
        return;
      }
"""
LOADING_BROWSER = r"""
    const loading = 'document.querySelector("#dashboard-loading")';
    const notice = 'document.querySelector("#dashboard-notice")';
    const refresh = 'document.querySelector("#retry-dashboard")';
    const pane = 'document.querySelector("#task-panel")';
    const visible = node => `Boolean(${node}?.getClientRects().length)`;
    const help = `${loading}.querySelector('[role="status"]')`;

    async function waitForRealRequest() {
      const deadline = Date.now() + 4000;
      while (!pausedStatus && Date.now() < deadline) await sleep(20);
      assert(pausedStatus, 'The real installed status request was not paused');
      return pausedStatus;
    }

    async function waitUntilLoading() {
      return waitFor(`${visible(loading)} && ${loading}.getAttribute('aria-busy') === 'true'
        && /loading/i.test(${help}.textContent) && !${visible(pane)}`, 'a visible, announced loading state');
    }

    async function waitUntilLoaded() {
      await waitFor(`!${visible(loading)} && ${visible(pane)} && !${visible(notice)}`,
        'the real workspace replaces loading');
    }

    await send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await send('Page.navigate', {url: origin + '/#tasks'});
    await waitForRealRequest();
    await waitUntilLoading();
    const animationTarget = `${loading}.querySelector('.skeleton-panel')`;
    assert(await evaluate(`Boolean(${animationTarget} && ${animationTarget}.getClientRects().length)`));
    await send('Fetch.continueRequest', {requestId: pausedStatus});
    pausedStatus = undefined;
    await waitUntilLoaded();

    holdStatus = true;
    await send('Emulation.setDeviceMetricsOverride', {width: 360, height: 850, deviceScaleFactor: 1, mobile: false});
    await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'reduce'}]});
    const theme = 'document.querySelector("#theme-toggle")';
    if (await evaluate("document.documentElement.dataset.theme !== 'light'")) await evaluate(`${theme}.click()`);
    await send('Page.reload', {ignoreCache: true});
    await waitForRealRequest();
    await waitUntilLoading();
    assert(await evaluate(`innerWidth === 360 && document.documentElement.dataset.theme === 'light'
      && document.documentElement.scrollWidth <= innerWidth + 2`), 'loading fits the saved theme and narrow viewport');
    assert.equal(await evaluate(`${loading}.getAnimations({subtree: true}).filter(item =>
      item.effect?.getComputedTiming().activeDuration > 5).length`), 0, 'reduced motion stops the skeleton animation');
    await send('Fetch.fulfillRequest', {requestId: pausedStatus, responseCode: 503,
      responseHeaders: [{name: 'Content-Type', value: 'application/json'}],
      body: Buffer.from(JSON.stringify({error: 'Synthetic independent QA transport failure'})).toString('base64')});
    await waitFor(`${visible(notice)} && !${visible(loading)}`, 'request failure exits loading visibly');
    await waitFor(`${refresh}.getAttribute('aria-disabled') !== 'true'`, 'retry control is available');
    await evaluate(`${refresh}.click()`);
    await waitUntilLoaded();
"""

LINK_BROWSER = r"""
    const card = 'document.querySelector("#orbit-deep-link")';
    const state = name => `${card}?.dataset.linkState === ${JSON.stringify(name)}`;
    const focused = `document.activeElement === ${card}`;
    const selection = `document.querySelector('#project-select')?.value`;
    const title = value => `${card}?.querySelector('h2')?.textContent === ${JSON.stringify(value)}`;
    const route = value => `location.hash === ${JSON.stringify(new URL(value).hash)}`;
    async function selected() {
      await waitFor(`${state('selected')} && ${title(sampleData.homeTitle)} && ${focused} &&
        document.querySelector('#task-panel')?.getClientRects().length`, 'focus the exact task on the Tasks route');
    }
    await send('Page.navigate', {url: sampleData.valid});
    await selected();
    const time = await evaluate('performance.timeOrigin');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`performance.timeOrigin !== ${time}`, 'full browser reload of the record link');
    await selected();
    await send('Page.navigate', {url: sampleData.wrong});
    await waitFor(`${route(sampleData.wrong)} && ${state('unavailable')} && ${focused}`, 'reject the foreign project link');
    assert(await evaluate(`${selection} === '' && !${card}.innerText.includes(${JSON.stringify(sampleData.otherTitle)})`),
      'foreign target stays private and cannot change project');
    await evaluate('history.back()');
    await waitFor(route(sampleData.valid), 'back revisits the valid deep link');
    await selected();
    await evaluate('history.forward()');
    await waitFor(`${route(sampleData.wrong)} && ${state('unavailable')}`, 'forward still denies a foreign deep link');
    await send('Page.navigate', {url: sampleData.approval});
    await waitFor(`${state('selected')} && ${focused} && ${card}.dataset.linkKind === 'approval'
      && ${card}.querySelector('a[href^="#inbox/"]')?.textContent === 'Open approval'`,
      'approval link selects the pending item and exposes an explicit read-only control');
    assert.equal(await evaluate(`${card}.querySelectorAll('button').length`), 0);
    await evaluate(`${card}.querySelector('a[href^="#inbox/"]').click()`);
    await waitFor(`location.hash === '#inbox/' + ${JSON.stringify(sampleData.grant)}
      && Array.from(document.querySelectorAll('#command-center article h2'))
        .some(node => node.textContent === ${JSON.stringify(sampleData.grant)} && node.getClientRects().length)`,
      'open the exact approval review without recording a decision');
"""

STALE_BROWSER = r"""
    await send('Page.navigate', {url: sampleData.stale});
    const panel = 'document.querySelector("#orbit-deep-link")';
    const preview = `${panel}?.querySelector('button')`;
    const rendered = `${panel}?.querySelector('pre.artifact-preview')`;
    await waitFor(`${panel}?.dataset.linkState === 'selected'
      && ${preview}?.textContent === 'Open verified preview'
      && currentConsole().data?.project_id === 'candidate'`, 'exact preview control and console become ready');
    await evaluate(`${preview}.click()`);
    await waitFor(`${rendered}?.innerText.includes('Only synthetic evidence.')`, 'render the verified artifact bytes');
    require('node:fs').writeFileSync(sampleData.artifact, 'Changed bytes in disposable fixture.\n');
    await evaluate(`${preview}.click()`);
    await waitFor(`!${rendered} && /could not load|changed or is unavailable/.test(${panel}?.innerText)`,
      'the open link refuses a changed artifact on a second preview');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`${panel}?.dataset.linkState === 'unavailable' && document.activeElement === ${panel}
      && ${panel}.innerText.includes('item has changed')`, 'stale evidence is denied and the explanation receives focus');
    assert.equal(await evaluate(`${panel}.querySelectorAll('button, a[href]').length`), 0,
      'the stale deep link adds no artifact action');
    assert(!await evaluate("document.body.innerText.includes('Changed bytes in disposable fixture')"),
      'the browser did not display substituted bytes');
"""

GUIDED_BROWSER = r"""
    const guide = 'document.querySelector(".orbit-guide")';
    const title = text => `${guide}?.querySelector('h2')?.textContent === ${JSON.stringify(text)}`;
    const label = (tag, text) => `Array.from(${guide}.querySelectorAll(${JSON.stringify(tag)}))
      .find(node => node.textContent.trim() === ${JSON.stringify(text)} && node.getClientRects().length
        && !node.disabled)`;
    async function enter(text) {
      const button = label('button', text);
      await waitFor(`Boolean(${button})`, text);
      await evaluate(`${button}.focus()`);
      await send('Input.dispatchKeyEvent', {type: 'keyDown', key: 'Enter', code: 'Enter',
        windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13, text: '\r'});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Enter', code: 'Enter',
        windowsVirtualKeyCode: 13, nativeVirtualKeyCode: 13});
    }
    await send('Emulation.setDeviceMetricsOverride', {width: 360, height: 850, deviceScaleFactor: 1, mobile: false});
    await send('Page.navigate', {url: origin + '/'});
    const starter = 'document.querySelector(".workspace-starter")';
    const copy = `${starter}?.querySelector('button')`;
    const manual = `${starter}?.querySelector('textarea[readonly]')`;
    await waitFor(`${copy}?.textContent === 'Copy starter prompt' && ${copy}.getClientRects().length`,
      'a first-time agent can begin from empty Workspace');
    await evaluate(`Object.defineProperty(navigator, 'clipboard', {value: {
      writeText: async text => {window.qaCopied = text;}
    }})`);
    await evaluate(`${copy}.click()`);
    await waitFor(`window.qaCopied === ${starter}.querySelector('.workspace-starter-text').textContent
      && ${starter}.querySelector('[role=status]')?.innerText === 'Copied.'`, 'the starter copies the exact displayed prompt');
    await evaluate(`navigator.clipboard.writeText = async () => {throw Error('No clipboard in this QA profile');}`);
    await evaluate(`${copy}.click()`);
    await waitFor(`!${manual}?.hidden && document.activeElement === ${manual}
      && ${manual}.selectionEnd === window.qaCopied.length`, 'manual clipboard fallback presents a focused, selected prompt');
    await send('Page.navigate', {url: sampleData.first});
    await waitFor(title('Confirm your project'), 'first guided stage');
    assert(await evaluate(`document.documentElement.scrollWidth <= innerWidth + 2 &&
      ${guide}.querySelector('[aria-current=step]')?.textContent === 'Project'`));
    await enter('Continue');
    await waitFor(`${title('Choose coding tools')} && document.activeElement === ${guide}.querySelector('h2')`,
      'keyboard submission advances focus and changes stage');
    for (const plan of ['codex', 'claude', 'local', 'manual', 'none']) {
      assert(await evaluate(`Boolean(${guide}.querySelector('input[value="${plan}"]')?.getClientRects().length)`),
        `guided tool choice ${plan} is visible on a fresh project`);
    }
    const toggle = 'document.querySelector("#theme-toggle")';
    for (const theme of ['dark', 'light']) {
      if (await evaluate("document.documentElement.dataset.theme") !== theme) await evaluate(`${toggle}.click()`);
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        await waitFor(`innerWidth === ${width} && document.documentElement.dataset.theme === '${theme}'
          && document.documentElement.scrollWidth <= innerWidth + 2 && ${title('Choose coding tools')}`,
          `setup Tools fits ${width}px in ${theme}`);
        await checkEdges(`guided Tools ${theme} ${width}`);
      }
    }
    for (const plan of ['codex', 'claude']) {
      const input = `${guide}.querySelector('input[value="${plan}"]')`;
      if (!await evaluate(`${input}.checked`)) await evaluate(`${input}.click()`);
    }
    await enter('Continue');
    await waitFor(title('Check this computer'), 'local detection stage');
    assert(await evaluate(`${guide}.innerText.includes('Sign-in, subscription, and model access are unverified.')`));
    const time = await evaluate('performance.timeOrigin');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`performance.timeOrigin !== ${time} && ${title('Check this computer')}`, 'checkpoint survives reload');
    await enter('Continue');
    await waitFor(title('Choose your first goal'), 'draft goal stage');
    await evaluate(`${guide}.querySelector('textarea').focus()`);
    await send('Input.insertText', {text: sampleData.goal});
    await evaluate(`${guide}.querySelector('input[type=checkbox]').click()`);
    await enter('Finish setup');
    await waitFor(title('Setup complete'), 'guided completion');
    assert(await evaluate(`Boolean(${label('a', 'Review goal draft')})
      && Boolean(${label('button', 'Copy agent handoff')})
      && Boolean(${label('summary', 'Dashboard walkthrough')})`), 'review and return-to-agent controls are visible');
    await evaluate(`${label('a', 'Open workspace')}.click()`);
    await waitFor(`location.hash === '#workspace' && !${guide}?.getClientRects().length`, 'ordinary workspace route');
    await send('Page.navigate', {url: origin + '/'});
    await waitFor(`document.querySelector('#workspace-v18')?.getClientRects().length &&
      !${guide}?.getClientRects().length`, 'return visit stays in the workspace');
    await send('Page.navigate', {url: sampleData.first});
    await waitFor(title('Setup complete'), 'returning user sees the saved setup summary');
"""


def driver(actions, *, pause_status=False):
    source = browser_fixture.workspace_driver(actions)
    if pause_status:
        event = "    await send('Page.enable');"
        point = "      const disposition = local ?"
        assert point in source and event in source
        source = source.replace(event, STATUS_INTERCEPTION + event, 1)
        source = source.replace(point, PAUSE_LOCAL_STATUS + point, 1)
    return source


def run_chrome(test, actions, mode, sample=None, *, pause_status=False):
    browser = Path(CHROMIUM).resolve(strict=True)
    node = shutil.which("node")
    test.assertTrue(node, "Rendered acceptance requires Node.js 22 or later")
    result = subprocess.run(
        [node, "-e", driver(actions, pause_status=pause_status), str(browser), str(test.base / mode),
         test.origin, json.dumps(sample or {}), mode], capture_output=True, text=True, timeout=65,
        env=test.env, cwd=test.base,
    )
    test.assertEqual(result.returncode, 0, result.stderr)
    test.assertEqual(json.loads(result.stdout), {"mode": mode, "passed": True})


@unittest.skipUnless(ENABLED and CHROMIUM, "set PROJECT_OS_V19_ACCEPT and PROJECT_OS_V19_CHROMIUM")
class V19Loading(workspace_fixture.InstalledWorkspace):
    def test_loading_error_retry_and_reduced_motion_on_installed_dashboard(self):
        run_chrome(self, LOADING_BROWSER, "orbit-v19-loading", pause_status=True)
        self.assertEqual(self.read_console()["project_id"], "candidate")
        self.assert_no_worker()


@unittest.skipUnless(ENABLED and CHROMIUM, "set PROJECT_OS_V19_ACCEPT and PROJECT_OS_V19_CHROMIUM")
class V19GuideBrowser(InstalledGuide):
    def test_keyboard_first_run_and_return_from_installed_setup(self):
        goal = "Draft a local inventory for this fictional seed library."
        run_chrome(self, EDGE_AUDIT + GUIDED_BROWSER, "orbit-v19-guided",
                   {"first": self.guided_setup["onboarding"]["url"], "goal": goal})
        saved = self.invoke_action("lifecycle.guide.status", cli=True)
        self.assertEqual(saved["status"], "completed")
        self.assertEqual(saved["plans"], ["codex", "claude"])
        self.assertEqual(saved["goal"], goal)
        self.assertTrue(saved["walkthrough"])
        self.assert_no_worker()


@unittest.skipUnless(ENABLED and CHROMIUM, "set PROJECT_OS_V19_ACCEPT and PROJECT_OS_V19_CHROMIUM")
class V19LinksBrowser(InstalledLinks):
    def test_record_focus_back_forward_reload_and_approval_is_read_only(self):
        self.cli("task", "add", TASK_ID, HOME_TITLE)
        self.other_workspace()
        home = self.link("task", TASK_ID)
        foreign = self.query(self.link("task", TASK_ID, project="other"))
        draft = self.invoke_action("planning.draft", id="linked-plan", goal="Review the fictional expense report",
                                   artifact="reports/fictional.md", provider="fixture")
        job, = self.invoke_action("parallel.preview", plan_id=draft["id"])["jobs"]
        grant = "only-requested"
        pending = self.invoke_action("governance.request", id=grant, max_runs=1,
                                     estimate=job["estimate"], scope=job["scope"])
        approval = self.link("approval", grant)
        before = self.state_hashes()
        run_chrome(self, LINK_BROWSER, "orbit-v19-record-links", {
            "valid": home["url"], "wrong": self.origin + "/#tasks//link?" + urlencode(foreign),
            "approval": approval["url"], "homeTitle": HOME_TITLE, "otherTitle": OTHER_TITLE, "grant": grant,
        })
        after = self.resolve(self.query(approval), accepted=True)
        self.assertIn(after["status"], {"pending", "requested"})
        self.assertEqual(self.resolve(self.query(approval), accepted=True), after)
        self.assertTrue(pending["fingerprint"])
        for name, digest in before.items():
            if "governance" in name or "runs" in name:
                self.assertEqual(self.state_hashes().get(name), digest, name)
        self.assertFalse(self.invoke_action("sessions.list")["items"])
        self.assert_no_worker()

    def test_stale_verified_artifact_link_never_offers_changed_bytes(self):
        artifact, _, _, link = self.verified_deliverable()
        run_chrome(self, STALE_BROWSER, "orbit-v19-stale-artifact",
                   {"stale": link["url"], "artifact": str(self.workspace / artifact)})
        self.assert_no_worker()
