"""Render Orbit from the installed ZIP in a network-isolated headless browser."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
import selectors
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

from test_candidate import CandidateFixture
import test_v18_accept_browser as browser_fixture
import test_v18_accept_workspace as workspace_fixture
from test_orbit_install import ENABLED
from test_orbit_visual_policy import SURFACE_PROBES, with_visual_policy


ORBIT_CONTROLS = r"""
    await send('Page.navigate', { url: origin + '/' });
    const brand = 'document.querySelector(".brand")';
    await waitFor(`document.title.includes('Orbit by Keel Labs') && ${brand}?.innerText.includes('by Keel Labs')`,
      'Orbit page title and visible brand');
    const mark = `${brand}.querySelector('img[src*="orbit.svg"]')`;
    await waitFor(`Boolean(${mark}?.complete && ${mark}.naturalWidth > 0)`, 'branded local image loaded');
    const icon = 'document.querySelector("link[rel~=icon]")';
    const iconURL = await evaluate(`${icon}?.href`);
    assert.equal(new URL(iconURL).origin, origin);
    assert.match(new URL(iconURL).pathname, /orbit\.svg$/);
    const iconResponse = await fetch(iconURL);
    assert.equal(iconResponse.status, 200);
    assert.match(iconResponse.headers.get('Content-Type'), /image\/svg\+xml/);
    await waitFor('!document.querySelector("#workspace-v18").hidden', 'workspace opens after installation');
    assert(!/Project OS/.test(await evaluate('document.body.innerText')), 'Legacy brand remains visible');
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: false });
    await waitFor('innerWidth === 360', 'narrow viewport');
    assert(await evaluate(`document.documentElement.scrollWidth <= 362 && ${brand}.getClientRects().length > 0`),
      'Brand and workspace must fit the mobile viewport');
"""


KEEL_VISUAL = r"""
    const keelMark = `document.querySelector('.brand img[src*="keel.svg"]')`;
    await waitFor(`Boolean(${keelMark}?.complete && ${keelMark}.naturalWidth > 0)`, 'Keel K mark loaded');
    const themeButton = 'document.querySelector("#theme-toggle")';
    const scheme = 'getComputedStyle(document.documentElement).colorScheme';
    const theme = 'document.documentElement.dataset.theme';
    const brandColor = await evaluate("getComputedStyle(document.documentElement).getPropertyValue('--primary').trim().toLowerCase()");
    assert.equal(brandColor, '#22c55e', 'Orbit must render the Keel accent rather than the old palette');
    const toggleName = `${themeButton}?.getAttribute('aria-label')`;
    const palette = `JSON.stringify([getComputedStyle(document.body).backgroundColor,
      getComputedStyle(document.body).color, getComputedStyle(${themeButton}).backgroundColor])`;
    await waitFor(`Boolean(${themeButton}?.getClientRects().length)
      && ${theme} === 'dark' && ${scheme} === 'dark' && ${toggleName} === 'Switch to light mode'`,
      'dark default and named theme control');
    const dark = await evaluate(palette);
    async function toggleTheme() {
      await evaluate(`${themeButton}.focus()`);
      assert(await evaluate(`document.activeElement === ${themeButton}`), 'Theme switch cannot receive keyboard focus');
      const space = {key: ' ', code: 'Space', windowsVirtualKeyCode: 32, nativeVirtualKeyCode: 32};
      await send('Input.dispatchKeyEvent', {type: 'keyDown', text: ' ', ...space});
      await send('Input.dispatchKeyEvent', {type: 'keyUp', ...space});
    }
    await toggleTheme();
    await waitFor(`${theme} === 'light' && ${scheme} === 'light' && ${toggleName} === 'Switch to dark mode'
      && ${palette} !== ${JSON.stringify(dark)}`,
      'keyboard toggle shows a visibly different light theme');
    const light = await evaluate(palette);
    const started = await evaluate('performance.timeOrigin');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`performance.timeOrigin !== ${started} && Boolean(${themeButton}) &&
      ${theme} === 'light' && ${scheme} === 'light' && ${toggleName} === 'Switch to dark mode'
      && ${palette} === ${JSON.stringify(light)}`, 'light persists through an actual reload');
    await toggleTheme();
    await waitFor(`${theme} === 'dark' && ${scheme} === 'dark' && ${toggleName} === 'Switch to light mode'
      && ${palette} === ${JSON.stringify(dark)}`, 'dark theme restored');
    const changed = await evaluate('performance.timeOrigin');
    await send('Page.reload', {ignoreCache: true});
    await waitFor(`performance.timeOrigin !== ${changed} && Boolean(${themeButton}) &&
      ${theme} === 'dark' && ${scheme} === 'dark' && ${toggleName} === 'Switch to light mode'
      && ${palette} === ${JSON.stringify(dark)}`, 'explicit dark also persists through reload');
    await waitFor(`document.fonts.status === 'loaded'
      && Array.from(document.fonts).some(face => /Inter/i.test(face.family) && face.status === 'loaded')
      && /Inter/i.test(getComputedStyle(document.body).fontFamily)`, 'rendered page actually loads its local Inter font');
    const fonts = await evaluate(`performance.getEntriesByType('resource').map(entry => entry.name)
      .filter(url => /\.woff2?(?:[?#]|$)/i.test(url))`);
    assert(fonts.length > 0 && fonts.every(url => new URL(url).origin === origin), 'Inter should come from bundled assets');

    const fontTypes = await evaluate(`Promise.all(${JSON.stringify(fonts)}.map(url =>
      fetch(url).then(response => ({status: response.status, content: response.headers.get('Content-Type')}))))`);
    assert(fontTypes.every(({status, content}) => status === 200 && /^font\/woff2?(?:;|$)/i.test(content)),
      'The bundled Inter resource must be served with its font MIME type');

    const rawPolicy = await evaluate(`fetch(location.pathname).then(response => response.headers.get('Content-Security-Policy'))`);
    assert(rawPolicy, 'Content Security Policy is required for both local surfaces');
    const policy = new Map(rawPolicy.split(';').map(text => text.trim().split(/\s+/))
      .filter(parts => parts[0]).map(([name, ...values]) => [name, values]));
    assert.deepEqual(policy.get('script-src') || policy.get('default-src'), ["'self'"], 'Scripts must use only same-origin assets');
    assert.deepEqual(policy.get('font-src') || policy.get('default-src'), ["'self'"], 'Fonts must use only same-origin assets');
    assert.deepEqual(policy.get('object-src') || policy.get('default-src'), ["'none'"], 'Object embedding must stay disabled');
    assert.deepEqual(policy.get('frame-ancestors'), ["'none'"], 'Framing must stay disabled');
    assert.deepEqual(policy.get('base-uri'), ["'none'"], 'Base URL changes must stay disabled');

    const bodyFits = 'document.documentElement.scrollWidth <= innerWidth + 2';
    for (const modeTheme of ['dark', 'light']) {
      if (modeTheme === 'light') await toggleTheme();
      await waitFor(`${theme} === '${modeTheme}' && ${scheme} === '${modeTheme}'`, `rendered ${modeTheme} theme`);
      for (const width of [1440, 360]) {
        await send('Emulation.setDeviceMetricsOverride', {width, height: 900, deviceScaleFactor: 1, mobile: false});
        await waitFor(`innerWidth === ${width} && ${bodyFits} && Boolean(${themeButton})`,
          `theme control fits ${modeTheme} at ${width}px`);
        const bounds = await evaluate(`(() => {
          const rect = ${themeButton}.getBoundingClientRect();
          return {left: rect.left, right: rect.right, width: rect.width, height: rect.height};
        })()`);
        assert(bounds.left >= 0 && bounds.right <= width + 1 && bounds.width >= 24 && bounds.height >= 24,
          'Theme control needs a usable target across screen sizes');
        if (sampleData.evidence) {
          const screen = await send('Page.captureScreenshot', {format: 'png', fromSurface: true});
          const name = `${mode}-${modeTheme}-${width}.png`;
          require('node:fs').writeFileSync(require('node:path').join(sampleData.evidence, name),
            Buffer.from(screen.data, 'base64'));
        }
      }
    }
"""


def evidence_fixture():
    target = os.environ.get("PROJECT_OS_ORBIT_SCREENSHOT_DIR")
    if not target:
        return "{}"
    return json.dumps({"evidence": str(Path(target).resolve(strict=True))})


def keel_actions(actions):
    if os.environ.get("PROJECT_OS_ORBIT_KEEL") != "1":
        return actions
    return with_visual_policy(actions + KEEL_VISUAL, SURFACE_PROBES)


@unittest.skipUnless(ENABLED and os.environ.get("PROJECT_OS_ORBIT_CHROMIUM"),
                     "set PROJECT_OS_ORBIT_ACCEPT and PROJECT_OS_ORBIT_CHROMIUM")
class OrbitBrowser(workspace_fixture.InstalledWorkspace):
    def test_dashboard_loads_local_orbit_brand_and_remains_usable_when_narrow(self):
        if os.environ.get("PROJECT_OS_ORBIT_BOUNDARIES") == "1":
            self.draft_thread("layout-fixture", "Review the fictional Orbit layout fixture.")
        browser = Path(os.environ["PROJECT_OS_ORBIT_CHROMIUM"]).resolve(strict=True)
        node = shutil.which("node")
        self.assertTrue(node, "Rendered acceptance requires Node.js 22 or newer")
        driver = browser_fixture.workspace_driver(keel_actions(ORBIT_CONTROLS))
        run = subprocess.run(
            [node, "-e", driver, str(browser), str(self.base / "Browser Profile"), self.origin, evidence_fixture(), "orbit"],
            env=self.env, cwd=self.base, capture_output=True, text=True, timeout=60,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.read_console()["project_id"], "candidate")
        self.assert_no_worker()


ORBIT_MONITOR = r"""
    await send('Security.setIgnoreCertificateErrors', { ignore: true });
    await send('Emulation.setDeviceMetricsOverride', { width: 360, height: 800, deviceScaleFactor: 1, mobile: false });
    await send('Page.navigate', {url: origin + '/'});
    await waitFor(`document.title.includes('Orbit') && document.querySelector('header')?.innerText.includes('Orbit')
      && document.querySelector('#unlock')?.getClientRects().length > 0`, 'Orbit HTTPS monitor and token form');
    const mark = `document.querySelector('header img[src*="orbit.svg"]')`;
    await waitFor(`Boolean(${mark}?.complete && ${mark}.naturalWidth > 0)`, 'monitor loads its local mark');
    assert(!/Project OS/.test(await evaluate('document.body.innerText')), 'Legacy brand remains visible');
    const code = await evaluate(`fetch('/api/monitor').then(response => response.status)`);
    assert.equal(code, 403, 'Branding must leave the prior bearer gate in place');
"""


@unittest.skipUnless(ENABLED and os.environ.get("PROJECT_OS_ORBIT_CHROMIUM"),
                     "set PROJECT_OS_ORBIT_ACCEPT and PROJECT_OS_ORBIT_CHROMIUM")
class OrbitMonitor(CandidateFixture):
    def test_https_monitor_renders_orbit_under_its_real_content_policy(self):
        self.setup_project("--no-launch")
        token = "orbit-local-test-bearer-with-no-real-scope"
        expires = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat().replace("+00:00", "Z")
        allowed = self.cli("command", body=json.dumps({"action": "governance.monitor", "request_id": "orbit-monitor",
            "payload": {"enabled": True, "token_digest": sha256(token.encode()).hexdigest(), "expires": expires}}))
        self.assertTrue(allowed["ok"], allowed)
        browser = Path(os.environ["PROJECT_OS_ORBIT_CHROMIUM"]).resolve(strict=True)
        node, openssl = shutil.which("node"), shutil.which("openssl")
        self.assertTrue(node and openssl, "Rendered monitor acceptance requires Node.js 22 or newer and OpenSSL")
        config, cert, key = (self.base / name for name in ("x509.conf", "local-cert.pem", "local-key.pem"))
        config.write_text("[req]\ndistinguished_name=dn\nx509_extensions=ext\nprompt=no\n"
                          "[dn]\nCN=127.0.0.1\n[ext]\nsubjectAltName=IP:127.0.0.1\n", encoding="ascii")
        subprocess.run([openssl, "req", "-newkey", "rsa:2048", "-x509", "-sha256", "-nodes", "-days", "1",
                        "-config", str(config), "-keyout", str(key), "-out", str(cert)],
                       cwd=self.base, env=self.env, check=True, capture_output=True, timeout=15)
        key.chmod(0o600)
        child = subprocess.Popen(
            [sys.executable, "-I", "-B", str(self.install / "orbit"), "remote-monitor", "serve",
             "--root", str(self.workspace), "--bind", "127.0.0.1", "--peer", "127.0.0.1", "--port", "0",
             "--cert", str(cert), "--key", str(key)],
            cwd=self.base, env=self.env, text=True, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                self.assertTrue(selector.select(timeout=8), "Orbit HTTPS monitor did not start")
                origin = child.stdout.readline().strip().rstrip("/")
            self.assertRegex(origin, r"^https://127\.0\.0\.1:[1-9][0-9]*$")
            driver = browser_fixture.workspace_driver(keel_actions(ORBIT_MONITOR)).replace(
                r"^http:\/\/127", r"^https:\/\/127", 1)
            run = subprocess.run(
                [node, "-e", driver, str(browser), str(self.base / "Monitor Browser"), origin, evidence_fixture(), "orbit-monitor"],
                env=self.env, cwd=self.base, capture_output=True, text=True, timeout=60,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
        finally:
            if child.poll() is None:
                child.terminate()
            child.communicate(timeout=8)
        self.assert_no_worker()
