"""Rendered checks for the application produced by the v1.7 workflow."""

import json
import os
from pathlib import Path
import shutil
import subprocess


DRIVER = r"""
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { once } = require('node:events');
const { setTimeout: sleep } = require('node:timers/promises');
const [binary, profile, origin, sample, mode] = process.argv.slice(1);
assert.match(origin, /^http:\/\/127\.0\.0\.1:[1-9]\d*$/);
const sampleData = JSON.parse(sample);

function bounded(promise, label, timeout = 5000) {
  let timer;
  return Promise.race([promise, new Promise((_, reject) => {
    timer = setTimeout(() => reject(Error(`Browser timeout: ${label}`)), timeout);
  })]).finally(() => clearTimeout(timer));
}

async function run() {
  const child = spawn(binary, ['--headless=new', '--use-mock-keychain', '--no-first-run',
    '--no-default-browser-check', '--disable-background-networking', '--disable-component-update',
    '--disable-sync', '--no-proxy-server', '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1, EXCLUDE localhost',
    '--remote-debugging-port=0', `--user-data-dir=${profile}`, 'about:blank'],
  { stdio: ['ignore', 'ignore', 'pipe'] });
  const closed = once(child, 'close').catch(() => {});
  let socket;
  const calls = new Map();
  try {
    const port = await bounded(new Promise((resolve, reject) => {
      let output = '';
      child.stderr.on('data', chunk => {
        output = (output + chunk.toString()).slice(-4096);
        const match = output.match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)/);
        if (match) resolve(match[1]);
      });
      child.once('error', reject);
      child.once('exit', () => reject(Error('Chromium exited before DevTools was ready')));
    }), 'DevTools port', 8000);
    const targets = await (await fetch(`http://127.0.0.1:${port}/json/list`,
      { signal: AbortSignal.timeout(3000) })).json();
    const page = targets.find(target => target.type === 'page');
    assert(page, 'Chromium initial tab is missing');
    socket = new WebSocket(page.webSocketDebuggerUrl);
    await bounded(new Promise((resolve, reject) => {
      socket.addEventListener('open', resolve, { once: true });
      socket.addEventListener('error', reject, { once: true });
    }), 'CDP connection');
    socket.addEventListener('message', event => {
      const response = JSON.parse(event.data);
      const call = calls.get(response.id);
      if (!call) return;
      if (response.error) call.reject(Error(response.error.message));
      else call.resolve(response.result);
    });
    let serial = 0;
    const send = (method, params) => {
      const id = ++serial;
      return bounded(new Promise((resolve, reject) => {
        calls.set(id, { resolve, reject });
        socket.send(JSON.stringify({ id, method, params }));
      }), method).finally(() => calls.delete(id));
    };
    let interceptedExternalRequest = false;
    let deleting = false;
    let unexpectedDialog = false;
    socket.addEventListener('message', event => {
      const notification = JSON.parse(event.data);
      if (notification.method !== 'Page.javascriptDialogOpening') return;
      const accept = mode === 'delete' && deleting && notification.params.type === 'confirm';
      if (!accept) unexpectedDialog = true;
      send('Page.handleJavaScriptDialog', { accept }).catch(() => { unexpectedDialog = true; });
    });
    await send('Page.enable');
    socket.addEventListener('message', event => {
      const notification = JSON.parse(event.data);
      if (notification.method !== 'Fetch.requestPaused') return;
      const { requestId, request } = notification.params;
      const address = new URL(request.url);
      const local = address.origin === origin || ['about:', 'data:', 'blob:'].includes(address.protocol);
      if (!local) interceptedExternalRequest = true;
      const disposition = local ? ['Fetch.continueRequest', { requestId }]
        : ['Fetch.failRequest', { requestId, errorReason: 'BlockedByClient' }];
      send(...disposition).catch(() => { interceptedExternalRequest = true; });
    });
    await send('Fetch.enable', { patterns: [{ urlPattern: '*' }] });
    const evaluate = async expression => {
      const reply = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true });
      assert(!reply.exceptionDetails, 'Browser evaluation failed');
      return reply.result.value;
    };
    const waitFor = async (expression, label) => {
      const deadline = Date.now() + 6000;
      while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await sleep(70);
      }
      throw Error(`Missing rendered state: ${label}`);
    };
    const selectorFor = id => `[data-testid="${id}"]`;
    const button = id => `document.querySelector(${JSON.stringify(selectorFor(id))})`;
    const click = async id => {
      const node = button(id);
      await waitFor(`Boolean(${node} && !${node}.disabled && ${node}.getClientRects().length)`, id);
      await evaluate(`${node}.click()`);
    };
    const fill = async (id, value) => {
      const node = button(id);
      await waitFor(`Boolean(${node} && !${node}.disabled && ${node}.getClientRects().length)`, id);
      await evaluate(`(() => {
        const input = ${node};
        input.value = ${JSON.stringify(value)};
        input.dispatchEvent(new Event('input', { bubbles: true }));
        input.dispatchEvent(new Event('change', { bubbles: true }));
      })()`);
    };
    const shown = (value, expected = true) => `${expected ? '' : '!'}document.body.innerText.includes(${JSON.stringify(value)})`;
    await send('Page.navigate', { url: origin + '/' });
    await waitFor('document.readyState === "complete"', 'expense page');
    if (mode === 'create') {
      await fill('expense-description', sampleData.description);
      await fill('expense-amount', sampleData.amount);
      await fill('expense-category', sampleData.category);
      await fill('expense-date', sampleData.date);
      await click('expense-add');
      await waitFor(shown(sampleData.description), 'created row');
      const timeOrigin = await evaluate('performance.timeOrigin');
      await send('Page.reload', { ignoreCache: true });
      await waitFor(`performance.timeOrigin !== ${timeOrigin} && ${shown(sampleData.description)}`,
        'persisted row after a new document loaded');
    } else if (mode === 'edit') {
      await waitFor(shown(sampleData.description), 'persisted row after restart');
      // The harness removes all other records before this action, so the visible
      // edit and delete controls can only refer to the dynamically created record.
      await click('expense-edit');
      await fill('expense-description', sampleData.updated);
      await click('expense-save');
      await waitFor(shown(sampleData.updated), 'updated row');
    } else {
      assert.equal(mode, 'delete');
      await waitFor(shown(sampleData.updated), 'persisted edited row');
      deleting = true;
      await click('expense-delete');
      deleting = false;
      await waitFor(shown(sampleData.updated, false), 'deleted row');
    }
    assert(!unexpectedDialog, 'The app opened an unexpected browser dialog');
    assert(!interceptedExternalRequest, 'The app attempted a request outside its loopback origin');
    console.log(JSON.stringify({ mode, passed: true }));
  } finally {
    socket?.close();
    child.kill('SIGTERM');
    await Promise.race([closed, sleep(1500)]);
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL');
    child.stderr.destroy();
  }
}
run().then(() => process.exit(0), error => { console.error(error.message); process.exit(1); });
"""


def run_browser(profile, origin, sample, mode, *, environment):
    browser = os.environ.get("PROJECT_OS_V17_CHROMIUM")
    node = shutil.which("node")
    if not browser or not Path(browser).is_file() or not node:
        raise AssertionError("Set PROJECT_OS_V17_CHROMIUM to Chromium and install Node.js 22+")
    result = subprocess.run(
        [node, "-e", DRIVER, browser, str(profile), origin, json.dumps(sample), mode],
        cwd=profile.parent, env=environment, capture_output=True, text=True, timeout=45,
    )
    if result.returncode:
        raise AssertionError(f"Rendered expense check failed: {result.stderr.strip()}")
    receipt = json.loads(result.stdout)
    if receipt != {"mode": mode, "passed": True}:
        raise AssertionError("Chromium did not complete the requested rendered workflow")
