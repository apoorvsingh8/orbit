#!/usr/bin/env node
"use strict";
/*
 * Browser regression: a project with completed work and one remaining ready task, but no goal and no
 * sessions, must surface the remaining task on #workspace (before completed work) instead of a generic
 * "No active goal" state. Runs the real local project_os dashboard against a disposable project.
 *
 * Usage (from the repository root):
 *   NODE_PATH=<dir containing node_modules> ORBIT_QA_PYTHON=<python3> node tests/pulse_dashboard.cjs
 *
 * Optional environment (same as tests/goal_dashboard.cjs):
 *   ORBIT_QA_CHROME   Chrome/Chromium executable (default: Chrome channel, then macOS path, then bundled)
 *   ORBIT_QA_PYTHON   Python 3 executable (default: python3)
 *   ORBIT_QA_SCREENS  Existing directory to keep screenshots in (default: new dir under the OS temp dir)
 *
 * Everything except the screenshot directory is removed on exit. All non-loopback browser requests are
 * aborted and counted as failures. No provider, network, or real workspace is used. Assertions use ids,
 * hrefs and DOM order, not exact UI wording.
 */
const assert = require("node:assert/strict");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const repo = path.resolve(__dirname, "..");
const python = process.env.ORBIT_QA_PYTHON || "python3";
const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "orbit-pulse-qa-")));
const screens = process.env.ORBIT_QA_SCREENS
  ? fs.realpathSync(process.env.ORBIT_QA_SCREENS)
  : fs.mkdtempSync(path.join(os.tmpdir(), "orbit-pulse-qa-shots-"));
const project = path.join(temp, "project");
const failures = [];
let server = null;
let browser = null;

const DONE = [["done-one", "Finished alpha fixture"], ["done-two", "Finished beta fixture"], ["done-three", "Finished gamma fixture"]];
const REMAINING = { id: "remaining-task", title: "Remaining pulse fixture" };

const STEP_TIMEOUT = 10000;
const CHECK_TIMEOUT = 60000;
const SUITE_TIMEOUT = 300000;

function check(name, fn) {
  let timer;
  const limit = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`timed out after ${CHECK_TIMEOUT / 1000}s`)), CHECK_TIMEOUT);
  });
  return Promise.race([Promise.resolve().then(fn), limit]).then(
    () => console.log(`ok   ${name}`),
    (error) => {
      const line = String(error && error.message || error).split("\n")[0];
      failures.push(`${name}: ${line}`);
      console.log(`FAIL ${name}\n     ${line}`);
    }).finally(() => clearTimeout(timer));
}

function run(command, args, options = {}) {
  const env = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith("GIT_")));
  const result = spawnSync(command, args, {
    cwd: options.cwd || repo, env: { ...env, PYTHONDONTWRITEBYTECODE: "1", HOME: temp,
      GIT_CONFIG_GLOBAL: "/dev/null", GIT_CONFIG_SYSTEM: "/dev/null" },
    input: options.input, encoding: "utf8", timeout: 60000 });
  if (!options.soft && result.status !== 0) {
    throw new Error(`${command} ${args.join(" ")} failed: ${(result.stderr || result.stdout || "").trim()}`);
  }
  return result;
}

const orbit = (...args) => run(python, ["-B", "-m", "project_os", "--root", project, ...args]);

function seedProject() {
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, "README.md"), "# Fictional fixture\n");
  const git = (...args) => run("git", ["-C", project, "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", ...args]);
  git("init", "-q");
  git("add", "README.md");
  git("commit", "-q", "-m", "fixture");
  orbit("init", "pulse-qa");
  // Synthetic worker: a valid registration needs a session reference and a write grant.
  orbit("agent", "register", "qa-worker", "--provider", "claude", "--capability", "general",
    "--session-ref", "qa-worker-ref", "--scope", ".");
  for (const [id, title] of DONE) {
    const scope = `work/${id}`;
    orbit("task", "add", id, title, "--scope", scope);
    const assigned = orbit("assign", id, "qa-worker").stdout;
    let claim;
    try { claim = JSON.parse(assigned).claim; } catch (_) { claim = (/"claim"\s*:\s*"([^"]+)"/.exec(assigned) || [])[1]; }
    assert(claim, `could not read claim for ${id} from: ${assigned.slice(0, 160)}`);
    // Completion requires artifact evidence: record one real file inside the task scope.
    fs.mkdirSync(path.join(project, scope), { recursive: true });
    fs.writeFileSync(path.join(project, scope, "result.txt"), `synthetic result for ${id}\n`);
    orbit("evidence", id, "--claim", claim, `${scope}/result.txt`);
    orbit("complete", id, "--claim", claim);
  }
  // Remaining task stays unassigned, with no scope, so it is ready and has no worker.
  orbit("task", "add", REMAINING.id, REMAINING.title);
}

function startServer() {
  const code = "import sys\nfrom project_os.dashboard import serve\nserve(sys.argv[1], 0, settings_writes=True)";
  server = spawn(python, ["-B", "-c", code, project], { cwd: repo, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", HOME: temp } });
  let stderr = "";
  server.stderr.on("data", (chunk) => { stderr += chunk; });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("dashboard did not start: " + stderr.slice(0, 300))), 15000);
    server.stdout.on("data", (chunk) => {
      const match = /http:\/\/127\.0\.0\.1:\d+/.exec(String(chunk));
      if (match) { clearTimeout(timer); resolve(match[0]); }
    });
    server.on("exit", (code) => reject(new Error(`dashboard exited ${code}: ${stderr.slice(0, 300)}`)));
  });
}

async function launch(playwright) {
  const explicit = process.env.ORBIT_QA_CHROME;
  const attempts = explicit ? [{ executablePath: explicit }]
    : [{ channel: "chrome" }, { executablePath: "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" }, {}];
  let last;
  for (const option of attempts) {
    try { return await playwright.chromium.launch({ headless: true, ...option }); } catch (error) { last = error; }
  }
  throw last;
}

async function openPage(origin, issues, { width, height, theme, mobile }) {
  const context = await browser.newContext({ viewport: { width, height }, isMobile: Boolean(mobile), hasTouch: Boolean(mobile),
    colorScheme: theme, deviceScaleFactor: 1 });
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.hostname === "127.0.0.1" || url.protocol === "data:" || url.protocol === "blob:") return route.continue();
    issues.push(`blocked external request ${url.origin}`);
    return route.abort();
  });
  context.setDefaultTimeout(STEP_TIMEOUT);
  context.setDefaultNavigationTimeout(STEP_TIMEOUT);
  const page = await context.newPage();
  page.on("pageerror", (error) => issues.push(`pageerror: ${error.message}`));
  page.on("console", (message) => { if (message.type() === "error") issues.push(`console error: ${message.text()}`); });
  await page.goto(origin + "/", { waitUntil: "load" });
  await page.waitForFunction(() => document.querySelector("#connection") && !/Connecting/i.test(document.querySelector("#connection").textContent));
  const current = await page.evaluate(() => document.documentElement.dataset.theme);
  if (current !== theme) await page.locator("#theme-toggle").click();
  await page.waitForFunction((want) => document.documentElement.dataset.theme === want, theme);
  return { context, page };
}

async function go(page, hash) {
  await page.evaluate((value) => { location.hash = value; }, hash);
  await page.waitForFunction((value) => location.hash === value, hash);
  await page.waitForTimeout(250);
}

const shot = (page, name) => page.screenshot({ path: path.join(screens, name + ".png"), fullPage: true });

async function main() {
  const playwright = require("playwright");
  seedProject();
  const origin = await startServer();
  browser = await launch(playwright);
  console.log(`dashboard ${origin}\nscreenshots ${screens}`);

  await check("API: three tasks completed, one ready and unassigned, no sessions needed", async () => {
    const response = await fetch(origin + "/api/v1/status", { signal: AbortSignal.timeout(STEP_TIMEOUT) });
    assert.equal(response.status, 200);
    const data = await response.json();
    const tasks = Object.fromEntries(data.tasks.map((task) => [task.id, task]));
    for (const [id] of DONE) assert.equal(tasks[id] && tasks[id].status, "completed", `${id} not completed`);
    assert.equal(tasks[REMAINING.id].ready, true, "remaining task must be ready");
    assert.notEqual(tasks[REMAINING.id].status, "completed");
    assert(!tasks[REMAINING.id].agent && !tasks[REMAINING.id].assignment, "remaining task must be unassigned");
  });

  const matrix = [
    { name: "desktop", width: 1440, height: 900, mobile: false },
    { name: "mobile", width: 390, height: 844, mobile: true }];

  for (const view of matrix) {
    for (const theme of ["light", "dark"]) {
      const label = `${view.name}/${theme}`;
      const issues = [];
      const { context, page } = await openPage(origin, issues, { ...view, theme });
      try {
        await go(page, "#workspace");
        await page.waitForSelector("#workspace-v18:not([hidden])");
        await page.waitForFunction((title) => document.getElementById("workspace-v18")?.innerText.includes(title), REMAINING.title);

        await check(`${label}: remaining task is surfaced before completed tasks`, async () => {
          const info = await page.evaluate(({ remaining, done }) => {
            const root = document.getElementById("workspace-v18");
            const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
            const first = { };
            for (let node = walker.nextNode(); node; node = walker.nextNode()) {
              const el = node.parentElement;
              if (!el || el.closest("[hidden]")) continue;
              const style = getComputedStyle(el);
              if (style.display === "none" || style.visibility === "hidden") continue;
              for (const title of [remaining, ...done]) {
                if (!(title in first) && node.textContent.includes(title)) first[title] = el;
              }
            }
            const pos = (el) => el ? el.getBoundingClientRect().top + scrollY : null;
            const before = (a, b) => Boolean(a.compareDocumentPosition(b) & Node.DOCUMENT_POSITION_FOLLOWING);
            return {
              remainingFound: Boolean(first[remaining]),
              remainingTop: pos(first[remaining]),
              doneTops: done.map((title) => pos(first[title])),
              orderOk: first[remaining] ? done.every((title) => !first[title] || before(first[remaining], first[title])) : false,
              visible: first[remaining] ? (() => { const r = first[remaining].getBoundingClientRect(); return r.width > 0 && r.height > 0; })() : false
            };
          }, { remaining: REMAINING.title, done: DONE.map(([, title]) => title) });
          assert(info.remainingFound, "remaining task title is not rendered in #workspace");
          assert(info.visible, "remaining task has no layout box");
          assert(info.orderOk, "a completed task appears before the remaining task in document order");
          for (const top of info.doneTops) {
            if (top !== null) assert(info.remainingTop <= top, "completed task is rendered above the remaining task");
          }
        });

        await check(`${label}: no generic "No active goal" state`, async () => {
          const text = await page.locator("#workspace-v18").innerText();
          assert(!/No active goal/i.test(text), "workspace still shows the generic No active goal state");
        });

        await check(`${label}: Up next shows Ready to start, no worker, and a copy request`, async () => {
          const lead = page.locator("#workspace-v18 .project-task-lead").filter({ hasText: REMAINING.title }).first();
          await lead.waitFor({ state: "visible" });
          const text = await lead.innerText();
          assert(/Ready to start/.test(text), `Ready to start missing: ${text}`);
          assert(/No worker assigned/.test(text), `No worker assigned missing: ${text}`);
          const copy = page.locator("#workspace-v18 .workspace-starter button", { hasText: /Copy request for this task/ }).first();
          await copy.waitFor({ state: "visible" });
          const box = await copy.boundingBox();
          assert(box && box.width > 0 && box.height > 0, "copy request button has no layout box");
        });

        await check(`${label}: task button opens that task's detail dialog`, async () => {
          await go(page, "#workspace");
          await page.waitForSelector("#workspace-v18:not([hidden])");
          const button = page.locator("#workspace-v18 .project-task-lead button.link-button", { hasText: REMAINING.title }).first();
          await button.waitFor({ state: "visible" });
          assert.equal(await page.locator("#detail[open]").count(), 0, "dialog open before click");
          await shot(page, `${label.replace("/", "-")}-before-task-click`);
          await button.click();
          await page.waitForSelector("#detail[open]");
          await page.waitForFunction((title) => document.getElementById("detail-title")?.textContent === title, REMAINING.title);
          const body = await page.locator("#detail-body").innerText();
          assert(body.includes(REMAINING.id), `dialog body does not show task id ${REMAINING.id}: ${body.slice(0, 120)}`);
          for (const [, title] of DONE) {
            assert.notEqual(await page.locator("#detail-title").innerText(), title, "dialog opened a different task");
          }
          await shot(page, `${label.replace("/", "-")}-task-dialog`);
          await page.locator("#detail button[aria-label='Close details']").click();
          await page.waitForFunction(() => !document.getElementById("detail").open);
        });

        await check(`${label}: screenshot and no horizontal overflow`, async () => {
          await go(page, "#workspace");
          await page.waitForSelector("#workspace-v18:not([hidden])");
          const { scroll, width, wide } = await page.evaluate(() => {
            const root = document.getElementById("workspace-v18");
            const limit = innerWidth + 1;
            const wide = [...root.querySelectorAll("*")].filter((el) => {
              const r = el.getBoundingClientRect();
              return r.width > 0 && r.right > limit;
            }).slice(0, 3).map((el) => `${el.tagName.toLowerCase()}${el.className ? "." + String(el.className).split(" ")[0] : ""}`);
            return { scroll: document.documentElement.scrollWidth, width: innerWidth, wide };
          });
          await shot(page, `${label.replace("/", "-")}-workspace`);
          assert(scroll <= width + 1, `page scrolls horizontally ${scroll}>${width}`);
          assert.deepEqual(wide, [], "workspace elements extend past the viewport");
        });

        await check(`${label}: no JavaScript errors or external requests`, async () => {
          assert.deepEqual(issues, []);
        });
      } finally {
        await context.close();
      }
    }
  }
}

async function cleanup() {
  if (browser) await Promise.race([browser.close().catch(() => {}), new Promise((resolve) => setTimeout(resolve, 5000))]);
  if (server && server.exitCode === null) {
    server.removeAllListeners("exit");
    server.kill("SIGTERM");
    await new Promise((resolve) => { const t = setTimeout(() => { server.kill("SIGKILL"); resolve(); }, 3000); server.once("exit", () => { clearTimeout(t); resolve(); }); });
  }
  fs.rmSync(temp, { recursive: true, force: true });
}

const watchdog = new Promise((_, reject) => {
  setTimeout(() => reject(new Error(`suite exceeded ${SUITE_TIMEOUT / 1000}s`)), SUITE_TIMEOUT).unref();
});

Promise.race([main(), watchdog]).catch((error) => {
  failures.push("setup: " + error.message);
  console.error(`SETUP FAILED: ${error && error.stack || error}`);
}).finally(async () => {
  await cleanup();
  if (failures.length) {
    console.log(`\n${failures.length} failure(s); screenshots kept in ${screens}`);
    process.exitCode = 1;
  } else {
    console.log(`\nall checks passed; screenshots in ${screens}`);
  }
  process.exit(process.exitCode || 0);
});
