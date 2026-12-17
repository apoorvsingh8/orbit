#!/usr/bin/env node
"use strict";
/*
 * Browser regression for the real local Orbit dashboard, run against a disposable project.
 *
 * Usage (from the repository root):
 *   NODE_PATH=<dir containing node_modules> node tests/goal_dashboard.cjs
 *
 * Optional environment:
 *   ORBIT_QA_CHROME   Chrome/Chromium executable (default: installed Google Chrome channel, then macOS path)
 *   ORBIT_QA_PYTHON   Python 3 executable (default: python3)
 *   ORBIT_QA_SCREENS  Existing directory to keep screenshots in (default: new dir under the OS temp dir)
 *
 * Everything except the screenshot directory is removed on exit. The dashboard is the real
 * project_os server bound to 127.0.0.1; all non-loopback browser requests are aborted and counted as failures.
 * No provider, network, or real workspace is used. Selectors are routes and semantics (hashes, roles, ids).
 */
const assert = require("node:assert/strict");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const repo = path.resolve(__dirname, "..");
const python = process.env.ORBIT_QA_PYTHON || "python3";
const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "orbit-goal-qa-")));
const screens = process.env.ORBIT_QA_SCREENS
  ? fs.realpathSync(process.env.ORBIT_QA_SCREENS)
  : fs.mkdtempSync(path.join(os.tmpdir(), "orbit-goal-qa-shots-"));
const project = path.join(temp, "project");
const GOAL = "Add a fictional greeting page to the disposable fixture.";
const failures = [];
let server = null;
let browser = null;

const STEP_TIMEOUT = 10000;   // default for every Playwright action and wait
const CHECK_TIMEOUT = 60000;  // hard ceiling for one check
const SUITE_TIMEOUT = 600000; // hard ceiling for the whole run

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
  orbit("init", "goal-qa");
  orbit("task", "add", "base-task", "Prepare the base fixture");
  orbit("task", "add", "dependent-task", "Build on the base fixture", "--depends-on", "base-task");
  orbit("agent", "register", "qa-worker", "--provider", "claude", "--capability", "general");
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
  await setTheme(page, theme);
  return { context, page };
}

async function setTheme(page, theme) {
  const current = await page.evaluate(() => document.documentElement.dataset.theme);
  if (current !== theme) await page.locator("#theme-toggle").click();
  await page.waitForFunction((want) => document.documentElement.dataset.theme === want, theme);
}

async function go(page, hash) {
  await page.evaluate((value) => { location.hash = value; }, hash);
  await page.waitForFunction((value) => location.hash === value, hash);
  await page.waitForTimeout(250);
}

const fits = (page) => page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, width: innerWidth }));
const shot = (page, name) => page.screenshot({ path: path.join(screens, name + ".png") });

async function main() {
  const playwright = require("playwright");
  seedProject();
  const origin = await startServer();
  browser = await launch(playwright);
  console.log(`dashboard ${origin}\nscreenshots ${screens}`);

  await check("API: dependent task is blocked, base task is not", async () => {
    const response = await fetch(origin + "/api/v1/status", { signal: AbortSignal.timeout(STEP_TIMEOUT) });
    assert.equal(response.status, 200, "status endpoint did not return 200");
    const data = await response.json();
    const tasks = Object.fromEntries(data.tasks.map((task) => [task.id, task]));
    assert(tasks["base-task"] && tasks["dependent-task"], "seeded tasks missing from status");
    assert.deepEqual(tasks["dependent-task"].dependencies, ["base-task"]);
    // The API has no "blocked" task status: a task whose dependencies are incomplete stays "pending"
    // with ready=false; the dashboard derives the "Waiting" (blocked) state from exactly that pair.
    assert.equal(tasks["dependent-task"].status, "pending");
    assert.equal(tasks["dependent-task"].ready, false, "dependent task must not be ready");
    assert.equal(tasks["base-task"].status, "pending");
    assert.equal(tasks["base-task"].ready, true, "base task must be ready");
    assert.equal(data.project && data.project.id, "goal-qa", "unexpected project id");
    assert.equal(data.agents.some((agent) => agent.id === "qa-worker"), true, "registered agent missing");
  });

  const matrix = [
    { name: "desktop", width: 1440, height: 900, mobile: false },
    { name: "mobile", width: 390, height: 844, mobile: true }];
  const routes = ["workspace", "overview", "orchestrator", "orchestrator/new", "tasks", "sessions", "agents", "inbox", "deliverables"];

  for (const view of matrix) {
    for (const theme of ["dark", "light"]) {
      const label = `${view.name}/${theme}`;
      const issues = [];
      const { context, page } = await openPage(origin, issues, { ...view, theme });
      try {
        await check(`${label}: primary navigation reaches each work route`, async () => {
          if (view.mobile) {
            await page.locator("#mobile-nav-toggle").click();
            await page.waitForSelector("#mobile-nav-drawer[open]");
          }
          // navigation.js moves #primary-nav into the mobile drawer, so the same id covers both layouts.
          const scope = "#primary-nav";
          const links = await page.locator(`${scope} a[href^="#"]`).evaluateAll((nodes) => nodes.map((n) => n.getAttribute("href")));
          for (const need of ["#workspace", "#orchestrator", "#tasks", "#inbox", "#deliverables"]) {
            assert(links.includes(need), `primary navigation lacks ${need}`);
          }
          const expected = { "#tasks": "Tasks", "#orchestrator": "Goals", "#workspace": "Project" };
          for (const href of ["#tasks", "#orchestrator", "#workspace"]) {
            await page.locator(`${scope} a[href="${href}"]`).first().click();
            await page.waitForFunction((value) => location.hash === value, href);
            await page.waitForFunction(([want]) => document.getElementById("page-title").textContent.trim() === want, [expected[href]]);
            if (view.mobile) {
              // Following a link closes the drawer; reopen it for the next hop.
              await page.waitForSelector("#mobile-nav-drawer:not([open])", { state: "attached" });
              if (href !== "#workspace") {
                await page.locator("#mobile-nav-toggle").click();
                await page.waitForSelector("#mobile-nav-drawer[open]");
              }
            }
          }
        });

        await check(`${label}: tasks page shows dependency blocking`, async () => {
          await go(page, "#tasks");
          await page.waitForSelector("#task-list", { state: "visible" });
          const switcher = page.getByRole("group", { name: "Task view" });
          assert(await switcher.evaluate(node => node.getBoundingClientRect().bottom <= document.querySelector("#task-list").getBoundingClientRect().top));
          await switcher.getByRole("button", { name: "Kanban" }).click();
          await page.locator(".task-kanban").waitFor();
          assert.equal(await page.locator("#page-title").innerText(), "Kanban");
          await switcher.getByRole("button", { name: "List" }).click();
          await page.locator("#task-list").waitFor();
          const body = await page.locator("#task-list").innerText();
          assert(/Prepare the base fixture/.test(body) && /Build on the base fixture/.test(body), "seeded task titles not listed");
          await page.locator("#status-filter").selectOption("blocked");
          await page.waitForTimeout(250);
          const blocked = await page.locator("#task-list").innerText();
          assert(/Build on the base fixture/.test(blocked), "blocked filter hides the dependent task");
          assert(!/Prepare the base fixture/.test(blocked), "blocked filter includes the unblocked base task");
          await shot(page, `${label}-tasks-blocked`);
          await page.locator("#status-filter").selectOption("all");
        });

        await check(`${label}: project workspace and sessions routes render project state`, async () => {
          await go(page, "#workspace");
          await page.waitForSelector("#workspace-v18:not([hidden])");
          await page.waitForSelector('#workspace-v18 a[href="#orchestrator/new"]', { state: "attached" });
          const text = await page.locator("#workspace-v18").innerText();
          assert(/goal-qa/.test(text), "workspace summary does not name the disposable project");
          const boardLink = page.locator('#workspace-v18 a[href="#tasks/board"]');
          assert.equal(await boardLink.innerText(), "Task board · 2", "board link should count both seeded tasks");
          assert.equal(await page.locator("#workspace-v18 .project-progress progress").getAttribute("max"), "2");
          await shot(page, `${label}-workspace`);
          await go(page, "#sessions");
          assert.equal((await page.locator("#page-title").innerText()).trim(), "Sessions");
          await page.locator("#command-center .session-results").waitFor();
          for (const name of ["Prepare the base fixture", "Build on the base fixture"]) {
            await page.locator("#command-center").getByRole("button", { name, exact: true }).waitFor();
          }
          await shot(page, `${label}-sessions`);
        });

        await check(`${label}: orchestrator/new starts a goal`, async () => {
          await go(page, "#orchestrator/new");
          try {
            await page.waitForSelector("#conversation-v17:not([hidden])");
            // The composer is offered only after the browser session has inspected the workspace repository
            // (repository.list returns proposals, not a repository catalog), so do what a user does.
            if (!(await page.locator("#conversation-v17 textarea").count())) {
              await page.getByRole("button", { name: "Inspect workspace repository" }).click();
            }
            await page.waitForSelector("#conversation-v17:not([hidden]) textarea");
          } catch (error) {
            const seen = await page.evaluate(() => {
              const mount = document.getElementById("conversation-v17");
              return { hash: location.hash, title: document.getElementById("page-title")?.textContent,
                hidden: mount?.hidden, text: (mount?.innerText || "").slice(0, 300),
                loading: !document.getElementById("dashboard-loading")?.hidden,
                notice: (document.getElementById("command-recovery")?.innerText || "").slice(0, 200) };
            }).catch(() => ({}));
            await shot(page, `${label}-goal-new-failure`).catch(() => {});
            throw new Error(`${error.message.split("\n")[0]} | page state ${JSON.stringify(seen)} | issues ${JSON.stringify(issues)}`);
          }
          const select = page.locator("#conversation-v17 select").first();
          const options = await select.locator("option").evaluateAll((nodes) => nodes.map((n) => n.value).filter(Boolean));
          assert(options.length > 0, "no repository is offered for the goal (repository.inspect not surfaced)");
          const goal = `${GOAL} [${label}]`;
          await select.selectOption(options[0]);
          await page.locator("#conversation-v17 textarea").first().fill(goal);
          await shot(page, `${label}-goal-new`);
          const submit = page.locator("#conversation-v17 form.v17-compose-form button.primary-button");
          await page.waitForFunction(() => { const b = document.querySelector("#conversation-v17 form.v17-compose-form button.primary-button"); return b && !b.disabled; });
          await submit.click();
          await page.waitForFunction(() => /^#orchestrator\/(?!new$)[^/]+$/.test(location.hash), null, { timeout: 15000 });
          await page.waitForFunction((text) => document.querySelector("#conversation-v17")?.innerText.includes(text), goal, { timeout: 15000 });
          // The goal must be persisted by the real command, not merely echoed by the page.
          // orchestrator.list is a redacted index (ids, status, title; never goal text) wrapped in a command
          // envelope {ok, result}. So: take the run id from the page route, require it in the list, then read
          // that run's operator conversation with orchestrator.show and require the exact goal text there.
          const command = (action, payload, tag) => {
            const out = run(python, ["-B", "-m", "project_os", "--root", project, "command"], { soft: true, input: JSON.stringify({
              schema_version: 1, action, request_id: `qa-${tag}-${label.replace("/", "-")}`, payload }) });
            assert.equal(out.status, 0, `${action} failed: ` + String(out.stderr || out.stdout).slice(0, 160));
            const envelope = JSON.parse(out.stdout);
            assert.equal(envelope.ok, true, `${action} not ok: ` + JSON.stringify(envelope.error || envelope).slice(0, 160));
            return envelope.result;
          };
          const runId = await page.evaluate(() => decodeURIComponent(location.hash.replace(/^#orchestrator\//, "")));
          const listed = command("orchestrator.list", {}, "list");
          assert(listed.items.some((item) => item.id === runId), `run ${runId} from the page route is not in the stored workflow list`);
          const stored = command("orchestrator.show", { id: runId, conversation: true }, "show");
          assert.equal(stored.id, runId);
          assert(stored.messages.some((message) => message.author === "operator" && message.text.includes(goal)),
            "started goal text is not in the stored run's operator conversation");
          await shot(page, `${label}-goal-started`);
        });

        await check(`${label}: no horizontal overflow on any route`, async () => {
          const bad = [];
          for (const route of routes) {
            await go(page, "#" + route);
            const { scroll, width } = await fits(page);
            if (scroll > width + 1) bad.push(`#${route} ${scroll}>${width}`);
          }
          assert.deepEqual(bad, []);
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

Promise.race([main(), watchdog]).catch((error) => { failures.push("setup: " + error.message); }).finally(async () => {
  await cleanup();
  if (failures.length) {
    console.log(`\n${failures.length} failure(s); screenshots kept in ${screens}`);
    process.exitCode = 1;
  } else {
    console.log(`\nall checks passed; screenshots in ${screens}`);
  }
  process.exit(process.exitCode || 0);
});
