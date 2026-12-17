#!/usr/bin/env node
"use strict";
/*
 * Browser regression for the task board at #tasks/board. A disposable real workspace is planned through the
 * agent CLI (`python -m project_os --root PROJECT backlog plan`, JSON on stdin) with two tasks, one waiting
 * on the other. The board is opened by direct route and from the project overview link, in desktop/mobile and
 * light/dark. Checks: both tasks visible, the dependent task shows its prerequisite, task details open, the
 * private brief never reaches the page, dialog, or status API, screenshots, and no horizontal overflow.
 *
 * Usage (from the repository root):
 *   NODE_PATH=<dir containing node_modules> ORBIT_QA_PYTHON=<python3> node tests/backlog_board.cjs
 *
 * Optional environment (same as tests/pulse_dashboard.cjs):
 *   ORBIT_QA_CHROME   Chrome/Chromium executable (default: Chrome channel, then macOS path, then bundled)
 *   ORBIT_QA_PYTHON   Python 3 executable (default: python3)
 *   ORBIT_QA_SCREENS  Existing directory to keep screenshots in (default: new dir under the OS temp dir)
 *
 * Everything except the screenshot directory is removed on exit. Non-loopback browser requests are aborted
 * and counted as failures. No provider, network, or real workspace is used. Assertions scope titles, prerequisites and actions to their own cards.
 */
const assert = require("node:assert/strict");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const repo = path.resolve(__dirname, "..");
const python = process.env.ORBIT_QA_PYTHON || "python3";
const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "orbit-board-qa-")));
const screens = process.env.ORBIT_QA_SCREENS
  ? fs.realpathSync(process.env.ORBIT_QA_SCREENS)
  : fs.mkdtempSync(path.join(os.tmpdir(), "orbit-board-qa-shots-"));
const project = path.join(temp, "project");
const failures = [];
let server = null;
let browser = null;

const BRIEF_MARKER = "PRIVATE-BRIEF-MARKER-7f3a91";
const FIRST = { id: "board-foundation", title: "Forge harbor ledger fixture" };
const SECOND = { id: "board-followup", title: "Polish lantern index fixture" };
const PLAN = { tasks: [
  { id: FIRST.id, title: FIRST.title, brief: `Do the first step. ${BRIEF_MARKER}-one`, role: "build",
    scopes: ["work/foundation"], dependencies: [], milestone: "Harbor", acceptance: "Ledger fixture exists" },
  { id: SECOND.id, title: SECOND.title, brief: `Do the second step. ${BRIEF_MARKER}-two`, role: "build",
    scopes: ["work/followup"], dependencies: [FIRST.id], milestone: "Harbor", acceptance: "Index fixture exists" }] };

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
      const line = String(error && error.message || error).slice(0, 600);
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

const orbit = (options, ...args) => run(python, ["-B", "-m", "project_os", "--root", project, ...args], options);

function seedProject() {
  fs.mkdirSync(project);
  fs.writeFileSync(path.join(project, "README.md"), "# Fictional fixture\n");
  const git = (...args) => run("git", ["-C", project, "-c", "user.name=QA", "-c", "user.email=qa@example.invalid", ...args]);
  git("init", "-q");
  git("add", "README.md");
  git("commit", "-q", "-m", "fixture");
  orbit({}, "init", "board-qa");
  const planned = orbit({ input: JSON.stringify(PLAN) }, "backlog", "plan");
  assert(!planned.stdout.includes(BRIEF_MARKER), "backlog plan output leaked a brief");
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

async function openPage(origin, entry, issues, { width, height, theme, mobile }) {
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
  await page.goto(origin + (entry === "direct" ? "/#tasks/board" : "/"), { waitUntil: "load" });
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

async function openBoard(page, entry) {
  if (entry === "overview") {
    await go(page, "#workspace");
    await page.waitForSelector("#workspace-v18:not([hidden])");
    const link = page.locator('#workspace-v18 a[href="#tasks/board"]').first();
    await link.waitFor({ state: "visible" });
    await link.click();
  }
  await page.waitForFunction(() => location.hash === "#tasks/board");
  await page.waitForFunction((titles) => titles.every((t) => document.body.innerText.includes(t)),
    [FIRST.title, SECOND.title]);
  await page.waitForTimeout(250);
}

async function main() {
  const playwright = require("playwright");
  seedProject();
  const origin = await startServer();
  browser = await launch(playwright);
  console.log(`dashboard ${origin}\nscreenshots ${screens}`);

  await check("API: planned tasks exist, dependency recorded, brief not exposed", async () => {
    const response = await fetch(origin + "/api/v1/status", { signal: AbortSignal.timeout(STEP_TIMEOUT) });
    assert.equal(response.status, 200);
    const raw = await response.text();
    assert(!raw.includes(BRIEF_MARKER), "status API exposes a task brief");
    const tasks = Object.fromEntries(JSON.parse(raw).tasks.map((task) => [task.id, task]));
    assert(tasks[FIRST.id] && tasks[SECOND.id], "planned tasks missing from status");
    assert.deepEqual(tasks[SECOND.id].dependencies, [FIRST.id]);
  });

  const matrix = [
    { name: "desktop", width: 1440, height: 900, mobile: false },
    { name: "mobile", width: 390, height: 844, mobile: true }];

  for (const view of matrix) {
    for (const theme of ["light", "dark"]) {
      for (const entry of ["direct", "overview"]) {
        const label = `${view.name}/${theme}/${entry}`;
        const tag = label.replace(/\//g, "-");
        const issues = [];
        const { context, page } = await openPage(origin, entry, issues, { ...view, theme });
        try {
          let opened = true;
          await check(`${label}: board opens at #tasks/board`, async () => {
            try { await openBoard(page, entry); } catch (error) { opened = false; throw error; }
          });
          if (!opened) { await shot(page, `${tag}-failed`).catch(() => {}); await check(`${label}: no JavaScript errors or external requests`, async () => assert.deepEqual(issues, [])); continue; }

          const board = page.getByRole("group", { name: "Task board", exact: true });
          const ready = board.locator(".board-column-ready article");
          const waiting = board.locator(".board-column-backlog article");
          const prerequisite = waiting.locator(".board-prerequisites");
          await check(`${label}: tasks appear in the right columns with the named prerequisite`, async () => {
            assert.equal(await board.locator("article").count(), 2);
            for (const [card, task] of [[ready, FIRST], [waiting, SECOND]]) {
              assert.equal(await card.locator("h3").innerText(), task.title);
              assert.equal(await card.locator(".board-id").innerText(), task.id);
              assert(await card.isVisible());
            }
            assert.equal(await ready.locator(".board-prerequisites").count(), 0);
            assert.equal(await prerequisite.innerText(), `Waiting for ${FIRST.title}`);
          });

          await check(`${label}: blocked filter and prerequisite survive refresh`, async () => {
            const filter = page.locator("#status-filter");
            await filter.selectOption("blocked");
            await ready.waitFor({ state: "detached" });
            assert.equal(await prerequisite.innerText(), `Waiting for ${FIRST.title}`);
            await Promise.all([
              page.waitForResponse(response => new URL(response.url()).pathname === "/api/v1/status" && response.ok()),
              page.locator("#refresh").click()
            ]);
            await page.waitForSelector("#refresh:not([aria-disabled])");
            assert.equal(new URL(page.url()).hash, "#tasks/board/blocked");
            assert.equal(await filter.inputValue(), "blocked");
            assert.equal(await board.locator("article").count(), 1);
            assert.equal(await prerequisite.innerText(), `Waiting for ${FIRST.title}`);
            await filter.selectOption("all");
            await ready.waitFor();
          });

          await check(`${label}: task details open for the dependent task`, async () => {
            assert.equal(await page.locator("#detail[open]").count(), 0, "dialog open before click");
            await waiting.getByRole("button", { name: `Task details: ${SECOND.title}`, exact: true }).click();
            await page.waitForSelector("#detail[open]");
            await page.waitForFunction((title) => document.getElementById("detail-title")?.textContent === title, SECOND.title);
            const body = await page.locator("#detail-body").innerText();
            assert(body.includes(SECOND.id), `dialog does not show task id ${SECOND.id}: ${body.slice(0, 120)}`);
            assert(!body.includes(BRIEF_MARKER), "task dialog exposes the private brief");
            await shot(page, `${tag}-task-dialog`);
            await page.locator("#detail button[aria-label='Close details']").click();
            await page.waitForFunction(() => !document.getElementById("detail").open);
          });

          await check(`${label}: private brief never rendered`, async () => {
            const { text, html } = await page.evaluate(() => ({ text: document.body.innerText, html: document.documentElement.outerHTML }));
            assert(!text.includes(BRIEF_MARKER) && !html.includes(BRIEF_MARKER), "brief text appears in the page");
          });

          await check(`${label}: screenshot and no horizontal overflow`, async () => {
            await shot(page, `${tag}-board`);
            const { scroll, width, wide } = await page.evaluate(() => {
              const limit = innerWidth + 1;
              const wide = [...document.querySelectorAll("body *")].filter((el) => {
                if (el.closest("[hidden], nav, dialog:not([open])")) return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.right > limit && !el.closest("pre, table, [data-scroll]");
              }).slice(0, 3).map((el) => `${el.tagName.toLowerCase()}${el.className ? "." + String(el.className).split(" ")[0] : ""}`);
              return { scroll: document.documentElement.scrollWidth, width: innerWidth, wide };
            });
            assert(scroll <= width + 1, `page scrolls horizontally ${scroll}>${width}`);
            assert.deepEqual(wide, [], "elements extend past the viewport");
          });

          if (entry === "direct") {
            await check(`${label}: model, type badges, filtered sessions, deep link and active workspace`, async () => {
              assert.equal(await board.getByText(/Selected model:/).count(), 0);
              // Simulate a redacted status response without starting a real subscription worker.
              await page.route("**/api/v1/status*", async (route) => {
                const response = await route.fetch();
                const snapshot = await response.json();
                Object.assign(snapshot.tasks.find(task => task.id === FIRST.id), {
                  queue_session: "fixture-session", queue_state: "dispatched", session_type: "research",
                  queue_provider: "codex-subscription", queue_model: "gpt-fixture-1"
                });
                await route.fulfill({ response, json: snapshot });
              });
              const labels = ["Research", "Build", "Design", "Review", "Test", "Documentation", "Orchestrator", "Unclassified"];
              await page.route("**/api/console*", async (route) => {
                const response = await route.fetch();
                const data = await response.json();
                const items = labels.map((label, index) => ({
                  id: "fixture-" + index, provider: "codex-subscription", managed: index < 6, turns: [],
                  status: "running", session_type: index < 7 ? label.toLowerCase() : undefined
                }));
                data.sessions = { available: true, items };
                await route.fulfill({ response, json: data });
              });
              await page.locator("#refresh").click();
              const worker = board.locator(".board-column-progress article");
              await worker.getByText("Selected model: gpt-fixture-1", { exact: true }).waitFor();
              assert(await worker.getByText("Provider: codex-subscription", { exact: true }).isVisible());
              assert.equal(await waiting.getByText(/Selected model:/).count(), 0);
              assert.equal(await worker.locator(".session-type").innerText(), "Research");
              assert.equal(await waiting.locator(".session-type").innerText(), "Build");
              await shot(page, `${tag}-selected-model`);
              await worker.getByRole("button", { name: `Task details: ${FIRST.title}`, exact: true }).click();
              await page.locator("#detail[open]").getByText("gpt-fixture-1", { exact: true }).waitFor();
              assert.equal(await page.locator("#detail[open] .session-type").innerText(), "Research");
              await page.locator("#detail button[aria-label='Close details']").click();
              await go(page, "#sessions");
              const filter = page.locator(".session-filter select");
              const tags = page.locator(".session-results .session-heading .session-type");
              await filter.waitFor();
              assert.deepEqual(await tags.allInnerTexts(), labels);
              await shot(page, `${tag}-session-types`);
              assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
              for (const [value, label] of [["design", "Design"], ["unknown", "Unclassified"]]) {
                await filter.selectOption(value);
                assert.deepEqual(await tags.allInnerTexts(), [label]);
              }
              await go(page, "#sessions/fixture-6");
              assert.deepEqual(await tags.allInnerTexts(), ["Orchestrator"]);
              await page.getByRole("link", { name: "All sessions", exact: true }).click();
              await filter.waitFor();
              assert.deepEqual(await tags.allInnerTexts(), labels);
              await go(page, "#workspace");
              const active = page.locator("#workspace-v18 .session-link .session-type");
              await active.first().waitFor();
              assert.deepEqual(await active.allInnerTexts(), labels.slice(0, 5));
              await shot(page, `${tag}-workspace-types`);
            });
          }

          await check(`${label}: no JavaScript errors or external requests`, async () => {
            assert.deepEqual(issues, []);
          });
        } finally {
          await context.close();
        }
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
