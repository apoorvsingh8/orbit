"""Exercise the populated, installed Orbit task controls in both themes."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import unittest

import test_v18_accept_browser as browser_fixture
import test_v18_accept_workspace as workspace_fixture
from test_orbit_browser import evidence_fixture
from test_orbit_install import ENABLED
from test_orbit_visual_policy import with_visual_policy


TASK_VISUAL = r"""
    await send('Page.navigate', {url: origin + '/#workspace'});
    const taskHeading = 'document.querySelector("#page-title")';
    const nav = `document.querySelector('#primary-nav a[href="#tasks"]')`;
    const menu = 'document.querySelector("#mobile-nav-toggle")';
    const dialog = 'document.querySelector("#detail")';
    const themeToggle = 'document.querySelector("#theme-toggle")';
    const rowText = 'document.querySelector("#task-list").innerText';
    const assigned = JSON.stringify(sampleData.assigned);
    const ready = JSON.stringify(sampleData.ready);
    const waiting = JSON.stringify(sampleData.waiting);
    const navLabel = label => `Array.from(document.querySelectorAll('[aria-label="Task view"] button'))
      .find(node => node.textContent.trim() === ${JSON.stringify(label)})`;
    const taskButton = `Array.from(document.querySelectorAll('#task-list button'))
      .find(node => node.textContent.trim() === ${assigned})`;
    async function clickControl(expression) {
      const target = `(() => {
        const node = ${expression};
        if (!node) return null;
        node.scrollIntoView({block: 'center', inline: 'nearest'});
        const bounds = node.getBoundingClientRect();
        const x = bounds.left + bounds.width / 2, y = bounds.top + bounds.height / 2;
        return node.contains(document.elementFromPoint(x, y)) ? {x, y} : null;
      })()`;
      await waitFor(`Boolean(${target})`, `pointer can reach ${expression}`);
      const point = await evaluate(target);
      assert(point, `Control is obscured or absent: ${expression}`);
      await send('Input.dispatchMouseEvent', {type: 'mousePressed', button: 'left', clickCount: 1, ...point});
      await send('Input.dispatchMouseEvent', {type: 'mouseReleased', button: 'left', clickCount: 1, ...point});
    }
    async function setValue(id, value, event) {
      await evaluate(`(() => {
        const field = document.getElementById(${JSON.stringify(id)});
        field.value = ${JSON.stringify(value)};
        field.dispatchEvent(new Event(${JSON.stringify(event)}, {bubbles: true}));
      })()`);
    }
    async function capture(name) {
      if (!sampleData.evidence) return;
      const image = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
      require('node:fs').writeFileSync(require('node:path').join(sampleData.evidence, name), Buffer.from(image.data, 'base64'));
    }
    async function inspectHealth() {
      const health = 'document.querySelector("#workspace-health")';
      await waitFor(`Boolean(${health}?.getClientRects().length) && !${health}.open`, 'health details start collapsed');
      const indicator = `getComputedStyle(${health}.querySelector('summary')).backgroundImage`;
      const closedIndicator = await evaluate(indicator);
      if (typeof checkEdges === 'function') {
        await checkEdges('collapsed health disclosure', '#workspace-health', 'summary');
        await checkControlStates('#workspace-health summary', 'workspace health disclosure');
      }
      await evaluate(`${health}.querySelector('summary').focus()`);
      const key = {key: ' ', code: 'Space', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32};
      await send('Input.dispatchKeyEvent', {type: 'keyDown', text: ' ', ...key});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', ...key});
      await waitFor(`${health}.open && Boolean(document.querySelector('#service-status').getClientRects().length)`,
        'the keyboard exposes the existing health status');
      if (typeof checkEdges === 'function') {
        await checkEdges('expanded health disclosure', '#workspace-health');
        if (closedIndicator !== 'none') assert.notEqual(await evaluate(indicator), closedIndicator,
          'The bounded disclosure should visibly indicate its expanded state');
      }
      await clickControl(`${health}.querySelector('summary')`);
      await waitFor(`!${health}.open`, 'health control closes');
    }
    async function inspectList(theme, width) {
      await clickControl(navLabel('List'));
      await waitFor(`Boolean(${taskButton}?.getClientRects().length) && ${rowText}.includes(${ready})
        && ${rowText}.includes(${waiting})`, 'three task lifecycle states appear in the list');
      await setValue('status-filter', 'assigned', 'change');
      await waitFor(`${rowText}.includes(${assigned}) && !${rowText}.includes(${ready})
        && !${rowText}.includes(${waiting})`, 'assigned filter isolates the active claim');
      await setValue('status-filter', 'all', 'change');
      await setValue('search', sampleData.waiting, 'input');
      await waitFor(`${rowText}.includes(${waiting}) && !${rowText}.includes(${assigned})`,
        'search isolates the dependent task');
      if (typeof checkEdges === 'function') {
        await checkControlStates('#status-filter', 'task status select');
        if (await evaluate("CSS.supports('appearance', 'base-select')")) {
          await clickControl('document.querySelector("#status-filter")');
          await waitFor("document.querySelector('#status-filter').matches(':open')", 'actual task status picker opens');
          const picker = await evaluate(`(() => {
            const select = document.querySelector('#status-filter');
            const menu = getComputedStyle(select, '::picker(select)');
            const selected = select.selectedOptions[0];
            const choice = getComputedStyle(selected);
            return {left: parseFloat(menu.borderLeftWidth), right: parseFloat(menu.borderRightWidth),
              frame: menu.borderLeftStyle, selected: choice.backgroundColor, surface: menu.backgroundColor};
          })()`);
          assert(picker.left > 0 && picker.left === picker.right && picker.frame !== 'none'
            && picker.selected !== picker.surface, 'Open and selected option have visibly bounded, symmetric states');
          await send('Input.dispatchKeyEvent', {type: 'rawKeyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
          await send('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
          await waitFor("!document.querySelector('#status-filter').matches(':open')", 'Escape dismisses task picker');
        }
        await setValue('search', 'nothing matches this synthetic query', 'input');
        await waitFor(`!${rowText}.includes(${assigned}) && !${rowText}.includes(${waiting})
          && Boolean(document.querySelector('#task-list .empty'))`, 'task search renders its empty state');
        await checkEdges('task filter empty state', '#task-panel');
      }
      await setValue('search', '', 'input');
      await waitFor(`Boolean(${taskButton}?.getClientRects().length)`, 'assigned task is visible');
      await clickControl(taskButton);
      await waitFor(`${dialog}.open && document.querySelector('#detail-title').innerText === ${assigned}
        && document.querySelector('#detail-body').innerText.includes(${JSON.stringify(sampleData.agent)})`,
        'task detail shows the correct active owner');
      const box = await evaluate(`(() => {
        const rect = ${dialog}.getBoundingClientRect();
        return {left: rect.left, right: rect.right, width: rect.width};
      })()`);
      assert(box.width > 0 && box.left >= 0 && box.right <= await evaluate('innerWidth') + 1,
        'Task detail fits inside the viewport');
      await capture(`orbit-task-detail-${theme}-${width}.png`);
      await send('Input.dispatchKeyEvent', {type: 'rawKeyDown', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', key: 'Escape', code: 'Escape', windowsVirtualKeyCode: 27});
      await waitFor(`!${dialog}.open && document.activeElement === ${taskButton}`,
        'Escape closes task detail and returns focus to its task');
    }
    async function inspectAlternateViews() {
      await clickControl(navLabel('Kanban'));
      await waitFor(`${navLabel('Kanban')}.getAttribute('aria-pressed') === 'true'
        && document.querySelector('.task-board').innerText.includes(${assigned})
        && document.querySelector('.task-board').innerText.includes(${ready})
        && document.querySelector('.task-board').innerText.includes(${waiting})
        && document.documentElement.scrollWidth <= innerWidth + 2`,
        'Kanban exposes all seeded task states');
      await clickControl(navLabel('Dependencies'));
      await waitFor(`${navLabel('Dependencies')}.getAttribute('aria-pressed') === 'true'
        && document.querySelector('.task-board').innerText.includes(${waiting})
        && document.querySelector('.task-board').innerText.includes(${assigned})
        && document.documentElement.scrollWidth <= innerWidth + 2`,
        'Dependencies view shows both parent and dependent');
    }
    await waitFor(`Boolean(${themeToggle})`, 'theme toggle ready');
    for (const theme of ['dark', 'light']) {
      if (theme === 'light') await clickControl(themeToggle);
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        if (width === 360 && await evaluate(`${menu}.getAttribute('aria-expanded') !== 'true'`)) await clickControl(menu);
        await waitFor(`Boolean(${nav}?.getClientRects().length)`, 'Tasks is reachable through the active navigation');
        await clickControl(nav);
        await waitFor(`${taskHeading}.innerText === 'Tasks' && ${nav}.getAttribute('aria-current') === 'page'
          && document.documentElement.dataset.theme === '${theme}'
          && document.documentElement.scrollWidth <= innerWidth + 2
          && Boolean(${navLabel('List')})`, 'polished Tasks view fits the active theme and viewport');
        await inspectHealth();
        await inspectList(theme, width);
        await inspectAlternateViews();
        if (sampleData.evidence) {
          await clickControl(navLabel('List'));
          await capture(`orbit-tasks-${theme}-${width}.png`);
        }
      }
    }
"""


@unittest.skipUnless(ENABLED and os.environ.get("PROJECT_OS_ORBIT_POLISH") == "1"
                     and os.environ.get("PROJECT_OS_ORBIT_CHROMIUM"),
                     "set PROJECT_OS_ORBIT_ACCEPT, PROJECT_OS_ORBIT_POLISH and PROJECT_OS_ORBIT_CHROMIUM")
class OrbitTaskPolish(workspace_fixture.InstalledWorkspace):
    def test_populated_tasks_filter_details_kanban_and_dependencies_in_both_themes(self):
        assigned = "Check berth inventory"
        ready = "Draft the harbor FAQ"
        waiting = "Publish the verified inventory"
        agent = "fixture-harbor-reviewer"
        self.cli("task", "add", "fixture-inventory", assigned, "--capability", "review", "--scope", "reports")
        self.cli("task", "add", "fixture-ready", ready)
        self.cli("task", "add", "fixture-publish", waiting, "--depends-on", "fixture-inventory")
        self.cli("agent", "register", agent, "--capability", "review", "--scope", "reports")
        claim = self.cli("assign", "fixture-inventory", agent)["claim"]
        before = self.state_hashes()
        self.render(TASK_VISUAL, "orbit-task-polish",
                    {"assigned": assigned, "ready": ready, "waiting": waiting, "agent": agent})
        state = self.cli("resume")
        self.assertEqual(state["tasks"]["fixture-inventory"]["assignment"]["claim"], claim)
        after = self.state_hashes()
        self.assertEqual({key: value for key, value in before.items() if key.startswith("events/")},
                         {key: value for key, value in after.items() if key.startswith("events/")})
        self.assert_no_worker()


    def test_focused_observed_session_keeps_references_private_and_preserves_read_only_controls(self):
        primary, secondary = "harbor-review-session", "harbor-setup-session"
        secret = "synthetic-private-provider-reference"
        self.invoke_action("sessions.adopt", cli=True, id=primary, provider="codex-subscription", reference=secret)
        self.invoke_action("sessions.adopt", cli=True, id=secondary, provider="claude-subscription",
                           reference="another-synthetic-provider-reference")
        self.render(SESSION_VISUAL, "orbit-observed-session",
                    {"primary": primary, "secondary": secondary, "privateReference": secret})
        self.assert_no_worker()

    def test_workflow_decision_card_shows_its_context_and_stays_visible_in_both_layouts(self):
        first = self.draft_thread("harbor-decision", "Review the fictional harbor release plan")
        self.draft_thread("harbor-follow-up", "Review supporting fictional examples")
        title = "Harbor release review"
        self.invoke_action("workspace.update", cli=True, id=first["id"], operation="rename",
                           expected_revision=first["revision"], title=title)
        self.render(WORKSPACE_VISUAL, "orbit-decision",
                    {"title": title, "route": "#orchestrator/harbor-decision"})
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_ORBIT_SIDEBAR") == "1", "set PROJECT_OS_ORBIT_SIDEBAR=1")
    def test_nested_sidebar_deep_links_keyboard_motion_and_mobile_focus(self):
        self.render(SIDEBAR_VISUAL, "orbit-sidebar", {})
        self.assert_no_worker()

    def render(self, actions, mode, fixture):
        chrome = Path(os.environ["PROJECT_OS_ORBIT_CHROMIUM"]).resolve(strict=True)
        node = shutil.which("node")
        self.assertTrue(node, "Rendered acceptance requires Node.js 22 or newer")
        values = {**json.loads(evidence_fixture()), **fixture}
        driver = browser_fixture.workspace_driver(with_visual_policy(actions, "")).replace(
            "assert(!reply.exceptionDetails, 'Browser evaluation failed');",
            "assert(!reply.exceptionDetails, 'Browser evaluation failed for ' + expression + ': ' "
            "+ reply.exceptionDetails?.exception?.description);",
        )
        run = subprocess.run(
            [node, "-e", driver, str(chrome), str(self.base / "Polish Browser"),
             self.origin, json.dumps(values), mode],
            cwd=self.base, env=self.env, capture_output=True, text=True, timeout=65,
        )
        self.assertEqual(run.returncode, 0, run.stderr)


SESSION_VISUAL = r"""
    await send('Page.navigate', {url: origin + '/#sessions'});
    const content = 'document.querySelector("#command-center")';
    const primary = JSON.stringify(sampleData.primary);
    const secondary = JSON.stringify(sampleData.secondary);
    const privateReference = JSON.stringify(sampleData.privateReference);
    const themeToggle = 'document.querySelector("#theme-toggle")';
    const setRoute = path => evaluate(`location.hash = ${JSON.stringify(path)}`);
    const focusOnly = `Boolean(${content}?.innerText.includes(${primary}))
      && !${content}.innerText.includes(${secondary}) && !${content}.innerText.includes(${privateReference})`;
    async function returnToList() {
      const back = `Array.from(${content}.querySelectorAll('a[href="#sessions"]'))
        .find(node => node.getClientRects().length && node.textContent.trim() === 'All sessions')`;
      if (await evaluate(`Boolean(${back})`)) await evaluate(`${back}.click()`);
      else await setRoute('sessions');
      await waitFor(`${content}.innerText.includes(${primary})
        && ${content}.innerText.includes(${secondary}) && !${content}.innerText.includes(${privateReference})`,
        'session list shows two project-local IDs and keeps provider references private');
    }
    await waitFor(`Boolean(${content}?.innerText.includes(${primary}))`, 'observed session becomes visible');
    for (const theme of ['dark', 'light']) {
      if (theme === 'light') await evaluate(`${themeToggle}.click()`);
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        await setRoute('sessions/' + sampleData.primary);
        await waitFor(`${focusOnly} && document.documentElement.dataset.theme === '${theme}'
          && document.documentElement.scrollWidth <= innerWidth + 2`, 'the focused session stays isolated and fits');
        assert(!await evaluate(`Array.from(${content}.querySelectorAll('summary, button')).some(node =>
          /preview session steering|request cancellation|preview a provider handoff/i.test(node.textContent.trim())
          && Boolean(node.getClientRects().length))`),
          'A metadata-only observed session must not expose managed controls');
        if (sampleData.evidence) {
          const image = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
          require('node:fs').writeFileSync(
            require('node:path').join(sampleData.evidence, `orbit-observed-session-${theme}-${width}.png`),
            Buffer.from(image.data, 'base64'));
        }
        await returnToList();
      }
    }
"""


WORKSPACE_VISUAL = r"""
    await send('Page.navigate', {url: origin + '/#workspace'});
    const decisions = 'document.querySelector(".workspace-attention")';
    const card = `Array.from(document.querySelectorAll('.workspace-decision'))
      .find(node => node.querySelector('button')?.innerText.trim() === ${JSON.stringify(sampleData.title)})`;
    const themeToggle = 'document.querySelector("#theme-toggle")';
    await waitFor(`${decisions}?.querySelectorAll('article').length === 2
      && ${decisions}.querySelector('h2')?.innerText.includes('2') && Boolean(${card})`,
      'exact decision count and custom workflow context');
    assert(await evaluate(`Array.from(${card}.querySelectorAll('a')).some(node =>
      node.hash === ${JSON.stringify(sampleData.route)})`), 'named decision links to its actual workflow');
    for (const modeTheme of ['dark', 'light']) {
      if (modeTheme === 'light') await evaluate(`${themeToggle}.click()`);
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        await waitFor(`document.documentElement.dataset.theme === '${modeTheme}'
          && ${card}?.getClientRects().length && document.documentElement.scrollWidth <= innerWidth + 2`,
          'pending decision card at active viewport and theme');
        if (typeof checkEdges === 'function') {
          await checkEdges(`pending warning ${modeTheme} ${width}`, '.workspace-attention',
            'button, a.secondary-link');
          await checkControlStates('.workspace-decision button', 'decision action');
        }
        if (sampleData.evidence) {
          const image = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
          require('node:fs').writeFileSync(
            require('node:path').join(sampleData.evidence, `orbit-decisions-${modeTheme}-${width}.png`),
            Buffer.from(image.data, 'base64'));
        }
      }
    }
"""


SIDEBAR_VISUAL = r"""
    const navRoot = 'document.querySelector("#primary-nav")';
    const queueLink = `${navRoot}?.querySelector('a[href="#queue"]')`;
    const controlling = `Array.from(${navRoot}.querySelectorAll('button[aria-controls][aria-expanded]'))
      .filter(button => document.getElementById(button.getAttribute('aria-controls'))?.contains(${queueLink}))`;
    const mobile = 'document.querySelector("#mobile-nav-toggle")';
    const drawer = 'document.querySelector("#mobile-nav-drawer")';
    const drawerReleased = `!${drawer}.open && getComputedStyle(${drawer}).display === 'none'
      && [90, document.documentElement.clientWidth - 2].every(x => {
        const hit = document.elementFromPoint(x, 120);
        return hit && !${drawer}.contains(hit);
      })`;
    const themeButton = 'document.querySelector("#theme-toggle")';
    const activePage = `location.hash === '#queue' && ${queueLink}?.getAttribute('aria-current') === 'page'`;
    const sidebarVisible = node => `Boolean(${node}?.getClientRects().length && getComputedStyle(${node}).visibility === 'visible'
      && !${node}.closest('[inert], [hidden], [aria-hidden="true"]'))`;
    const expanded = node => `(${node}.getAttribute('aria-expanded') === 'true')`;

    async function key(name) {
      const codes = {Tab: 9, Enter: 13, Escape: 27, Space: 32};
      const char = name === 'Space' ? ' ' : name;
      const physical = {key: char, code: name, windowsVirtualKeyCode: codes[name], nativeVirtualKeyCode: codes[name]};
      const text = {Space: ' ', Enter: '\r'}[name];
      await send('Input.dispatchKeyEvent', {type: text ? 'keyDown' : 'rawKeyDown',
        ...(text ? {text, unmodifiedText: text} : {}), ...physical});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', ...physical});
    }

    async function focus(expression) {
      await evaluate(`${expression}.focus()`);
      assert(await evaluate(`document.activeElement === ${expression}`), 'Keyboard target can receive focus');
    }

    async function press(expression, name) {
      await focus(expression);
      await key(name);
    }

    async function captures(name) {
      if (!sampleData.evidence) return;
      const image = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
      require('node:fs').writeFileSync(require('node:path').join(sampleData.evidence, name), Buffer.from(image.data, 'base64'));
    }

    async function watchMotion(node) {
      await evaluate(`(() => {
        window.orbitMotionProbe?.stop();
        const target = ${node};
        const observations = [];
        function record(event) {
          if (event.target !== target || event.pseudoElement) return;
          const transition = target.getAnimations().find(item => item.transitionProperty === event.propertyName);
          const duration = transition?.effect?.getComputedTiming().activeDuration;
          if (Number.isFinite(duration)) observations.push({property: event.propertyName, duration});
        }
        target.addEventListener('transitionrun', record);
        window.orbitMotionProbe = {target, observations, stop: () => target.removeEventListener('transitionrun', record)};
        target.getBoundingClientRect();
      })()`);
    }

    async function checkMotion(mode, properties, label) {
      const match = `window.orbitMotionProbe.observations.some(item => item.duration > 5
        && item.duration <= 350 && ${properties}.test(item.property))`;
      if (mode === 'reduce') {
        assert(await evaluate(`(() => {
          const {target, observations} = window.orbitMotionProbe;
          return getComputedStyle(target).transitionProperty === 'none' && !target.getAnimations().length
            && observations.every(item => item.duration <= 5);
        })()`), label);
      } else {
        await waitFor(match, label);
      }
      await evaluate('window.orbitMotionProbe.stop()');
    }

    async function drawerMotion(node) {
      await sleep(34);
      return evaluate(`(() => ${node}.getAnimations({subtree: true}).map(animation => {
        const sample = animation.effect?.getComputedTiming();
        const frames = animation.effect?.getKeyframes?.() || [];
        const properties = [animation.transitionProperty, ...frames.flatMap(frame => Object.keys(frame))];
        return {duration: sample?.activeDuration, properties: properties.filter(Boolean)};
      }).filter(item => Number.isFinite(item.duration)))()`);
    }

    await send('Emulation.setDeviceMetricsOverride', {width: 1440, height: 900, deviceScaleFactor: 1, mobile: false});
    await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'no-preference'}]});
    await send('Page.navigate', {url: origin + '/#queue'});
    await waitFor(`Boolean(${navRoot})`, 'sidebar navigation is mounted');
    await waitFor(`${activePage} && (${controlling}).length >= 1 &&
      (${controlling}).every(button => button.getAttribute('aria-expanded') === 'true') && ${sidebarVisible(queueLink)}`,
      'cold nested deep link selects child and expands all parents');
    const parentId = await evaluate(`(${controlling}).at(-1).id`);
    const parent = `document.getElementById(${JSON.stringify(parentId)})`;
    const group = `document.getElementById(${parent}.getAttribute('aria-controls'))`;
    const hiddenSibling = `${group}.querySelector('a[href]:not([href="#queue"])')`;
    const hierarchy = await evaluate(`(() => {
      const outer = ${parent}.getBoundingClientRect();
      const inner = ${queueLink}.getBoundingClientRect();
      return {parentLeft: outer.left + parseFloat(getComputedStyle(${parent}).paddingLeft),
        childLeft: inner.left + parseFloat(getComputedStyle(${queueLink}).paddingLeft)};
    })()`);
    assert(hierarchy.childLeft > hierarchy.parentLeft + 2, 'Indentation identifies the nested item without a rail');
    if (typeof checkEdges === 'function') await checkEdges('nested desktop state', '#primary-nav');

    for (const appearance of ['dark', 'light']) {
      if (appearance === 'light') await press(themeButton, 'Space');
      const mode = appearance === 'dark' ? 'no-preference' : 'reduce';
      await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: mode}]});
      await waitFor(`document.documentElement.dataset.theme === '${appearance}' &&
        matchMedia('(prefers-reduced-motion: ${mode})').matches`, 'expected theme and motion preference');
      const icon = `(() => {
        const trigger = ${parent};
        const before = getComputedStyle(trigger, '::before'), after = getComputedStyle(trigger, '::after');
        const inner = trigger.querySelector('svg, [class*="chevron"]');
        return JSON.stringify([getComputedStyle(trigger).backgroundImage, before.transform, after.transform,
          before.content, after.content, inner && getComputedStyle(inner).transform]);
      })()`;
      const openIcon = await evaluate(icon);
      if (mode === 'reduce') await watchMotion(group);
      await press(queueLink, 'Escape');
      if (mode === 'reduce') await checkMotion(mode, /grid|opacity/, 'Reduced motion removes the disclosure animation');
      await waitFor(`!${expanded(parent)} && ${group}.inert && !${sidebarVisible(hiddenSibling)}
        && ${sidebarVisible(queueLink)} && !${group}.contains(${queueLink})`,
        'collapse hides other links while preserving the current route preview');
      await waitFor(`${icon} !== ${JSON.stringify(openIcon)}`, 'group control changes its visible chevron');
      assert(await evaluate(`document.activeElement === ${parent} && ${activePage}`),
        'Collapsing the disclosure retains parent focus and the selected route');
      await key('Tab');
      assert(!await evaluate(`${group}.contains(document.activeElement)`), 'Tab must skip collapsed links');
      await waitFor(`Number(getComputedStyle(${group}).opacity) <= .01
        && !${group}.getAnimations().some(animation => animation.playState === 'running')`,
        'the disclosure finishes closing before measuring a new expansion');
      await watchMotion(group);
      await press(parent, 'Space');
      await checkMotion(mode, /grid|opacity/, mode === 'reduce'
        ? 'Reduced motion removes the nested-list transition'
        : 'Normal-motion expansion animates the nested list with a bounded transition');
      try {
        await waitFor(`${expanded(parent)} && ${sidebarVisible(queueLink)} && ${activePage}`,
          'keyboard expands the selected route group');
      } catch (error) {
        const current = await evaluate(`({
          expanded: ${expanded(parent)}, inert: ${group}.inert, visible: ${sidebarVisible(queueLink)},
          active: ${activePage}, focused: document.activeElement.id, hash: location.hash
        })`);
        throw Error(error.message + ': ' + JSON.stringify(current));
      }
      if (typeof checkControlStates === 'function') await checkControlStates('#primary-nav a[aria-current="page"]', 'nested selected link');
      await captures(`orbit-sidebar-${appearance}-1440.png`);
    }

    await send('Emulation.setDeviceMetricsOverride', {width: 360, height: 900, deviceScaleFactor: 1, mobile: false});
    await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: 'no-preference'}]});
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`innerWidth === 360 && ${activePage} && ${sidebarVisible(mobile)} &&
      !${expanded(mobile)} && !${sidebarVisible(queueLink)}`, 'narrow cold deep link keeps the menu closed');
    for (const appearance of ['light', 'dark']) {
      if (appearance === 'dark') await press(themeButton, 'Space');
      const preference = appearance === 'dark' ? 'reduce' : 'no-preference';
      await send('Emulation.setEmulatedMedia', {features: [{name: 'prefers-reduced-motion', value: preference}]});
      await press(mobile, 'Space');
      const opening = await drawerMotion(drawer);
      if (preference === 'reduce') {
        assert(opening.every(item => item.duration <= 5), 'Reduced motion also disables the mobile drawer animation');
      } else {
        assert(opening.some(item => item.duration > 5 && item.properties.some(property => /opacity|transform/.test(property))),
          'The narrow drawer animates without changing the selected route');
      }
      await waitFor(`${expanded(mobile)} && ${drawer}.open
        && ${sidebarVisible(queueLink)} && ${expanded(parent)} && document.activeElement === ${queueLink}
        && ${activePage} && document.documentElement.scrollWidth <= innerWidth + 2`,
        'mobile opens to the selected nested route without overflow');
      await waitFor(`Number(getComputedStyle(${drawer}).opacity) >= .99 &&
        !${drawer}.getAnimations().some(animation => animation.playState === 'running')`,
        'the mobile drawer finishes its entrance and is fully opaque');
      if (typeof checkEdges === 'function') await checkEdges('nested mobile navigation', '#primary-nav');
      await captures(`orbit-sidebar-${appearance}-360.png`);
      await focus(queueLink);
      await key('Escape');
      try {
        await waitFor(`!${expanded(mobile)} && !${sidebarVisible(queueLink)} && document.activeElement === ${mobile}`,
          'Escape dismisses the mobile menu and restores the trigger');
      } catch (error) {
        const current = await evaluate(`({open: ${drawer}.open, expanded: ${expanded(mobile)},
          display: getComputedStyle(${drawer}).display, active: document.activeElement?.outerHTML.slice(0, 140),
          reason: ${drawer}.returnValue})`);
        throw Error(error.message + ': ' + JSON.stringify(current));
      }
      await waitFor(drawerReleased, 'closed drawer releases pointer targets inside and outside its footprint');
    }
    await press(mobile, 'Space');
    const destination = await evaluate(`Array.from(${group}.querySelectorAll('a[href]')).find(link =>
      link.hash !== '#queue' && link.getClientRects().length)?.hash`);
    assert(destination, 'Nested section offers another reachable route');
    await press(`${group}.querySelector(${JSON.stringify('a[href="' + destination + '"]')})`, 'Enter');
    await waitFor(`location.hash === ${JSON.stringify(destination)} && !${expanded(mobile)}
      && document.activeElement === document.querySelector('#page-title')`,
      'mobile destination selection closes the menu and focuses the destination title');
    await waitFor(drawerReleased, 'route selection releases underlying page pointer targets');
"""
