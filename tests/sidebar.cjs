#!/usr/bin/env node
"use strict";
// Browser checks for the project sidebar. Same environment as tests/backlog_board.cjs.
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
const SUITE_TIMEOUT = 180000;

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

async function openPage(origin, issues, { width, height, theme, mobile }) {
  const context = await browser.newContext({ viewport: { width, height }, isMobile: Boolean(mobile), hasTouch: Boolean(mobile),
    colorScheme: theme, deviceScaleFactor: 1 });
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin || url.protocol === "data:" || url.protocol === "blob:") return route.continue();
    issues.push(`blocked external request ${url.origin}`);
    return route.abort();
  });
  context.setDefaultTimeout(STEP_TIMEOUT);
  context.setDefaultNavigationTimeout(STEP_TIMEOUT);
  const page = await context.newPage();
  page.on("pageerror", (error) => issues.push(`pageerror: ${error.message}`));
  page.on("console", (message) => { if (message.type() === "error") issues.push(`console error: ${message.text()}`); });
  await page.goto(origin + "/#workspace", { waitUntil: "load" });
  await page.waitForFunction(() => document.querySelector("#connection") && !/Connecting/i.test(document.querySelector("#connection").textContent));
  const current = await page.evaluate(() => document.documentElement.dataset.theme);
  if (current !== theme) await page.locator("#theme-toggle").click();
  await page.waitForFunction((want) => document.documentElement.dataset.theme === want, theme);
  return { context, page };
}

const groups = [
  ["workspace", "inbox", "tasks", "tasks/board", "sessions", "orchestrator", "deliverables"],
  ["review", "evidence", "overview", "portfolio"],
  ["missions", "queue", "automation", "activity", "desktop", "blockers", "recovery", "budgets"],
  ["agents", "capabilities", "marketplace", "knowledge"],
  ["projects", "settings"]
];

async function exercise(origin, width, height, theme) {
  const mobile = width <= 1024;
  const tag = (width === 320 ? "narrow" : mobile ? "mobile" : "desktop") + "-" + theme;
  const issues = [];
  const { context, page } = await openPage(origin, issues, {width, height, theme, mobile});
  const nav = page.locator("#primary-nav");
  const menu = page.locator("#mobile-nav-toggle");
  const shot = async suffix => {
    await page.waitForTimeout(250);
    await page.screenshot({path: path.join(screens, tag + suffix + ".png")});
  };
  const open = async () => {
    if (mobile) await menu.click();
    await nav.waitFor();
  };
  const current = async target => {
    await page.waitForFunction(hash => {
      const links = document.querySelectorAll("#primary-nav [aria-current=page]");
      return links.length === 1 && links[0].hash === "#" + hash && !links[0].closest("[inert]");
    }, target);
  };
  try {
    await open();
    await shot("");
    assert.deepEqual(await nav.locator(".nav-group").evaluateAll(rows => rows.map(group =>
      [...group.querySelectorAll("a")].map(a => a.hash.slice(1)))), groups);
    assert.deepEqual(await nav.locator(".nav-label").allTextContents(), ["Work", "Tools", "Manage"]);
    assert.deepEqual(await nav.locator(".nav-toggle").allTextContents(), ["Review & insights","Operations","Resources"]);
    assert.equal(await nav.locator("a > svg.nav-icon[aria-hidden=true], button > svg.nav-icon[aria-hidden=true]").count(), 28);
    await current("workspace");
    for (const toggle of await nav.locator(".nav-toggle").all()) {
      const panel = page.locator("#" + await toggle.getAttribute("aria-controls"));
      const state = async expanded => {
        assert.equal(await toggle.getAttribute("aria-expanded"), String(expanded));
        assert.equal(await panel.getAttribute("aria-hidden"), String(!expanded));
        assert.equal(await panel.evaluate(el => el.inert), !expanded);
      };
      await state(false);
      await toggle.press("Enter");
      await state(true);
      if (await toggle.getAttribute("id") === "tools-toggle") await shot("-expanded");
      await page.keyboard.press("Tab");
      assert(await panel.locator("a").first().evaluate(a => a === document.activeElement));
      await page.keyboard.press("Escape");
      if (mobile) {
        await page.waitForSelector("#mobile-nav-toggle:focus");
        await open();
        await toggle.press("Space");
      }
      await state(false);
      assert(await toggle.evaluate(el => el === document.activeElement));
      await toggle.press("Space");
      await state(true);
    }
    await page.waitForTimeout(300);
    const metrics = await nav.evaluate(el => {
      const rows = [...el.querySelectorAll("a,button")];
      const unique = values => [...new Set(values)];
      return {
        fonts: unique(rows.map(row => getComputedStyle(row.querySelector("span")).fontSize)),
        weights: unique(rows.map(row => getComputedStyle(row).fontWeight)),
        captions: unique([...el.querySelectorAll(".nav-label")].map(row => getComputedStyle(row).fontSize)),
        heights: unique(rows.map(row => row.offsetHeight)),
        clipped: rows.filter(row => {
          const text = row.querySelector("span");
          return row.scrollWidth > row.clientWidth + 1 || text.scrollWidth > text.clientWidth + 1 ||
                 text.scrollHeight > text.clientHeight + 1 || row.offsetWidth > el.clientWidth ||
                 row.getBoundingClientRect().right > innerWidth + 1;
        }).map(row => row.textContent)
      };
    });
    console.log(tag, JSON.stringify(metrics));
    assert.deepEqual(metrics.fonts, [mobile ? "14px" : "13px"]);
    assert.deepEqual(metrics.weights, ["600", mobile ? "500" : "450"]);
    assert.deepEqual(metrics.captions, ["11px"]);
    assert.deepEqual(metrics.clipped, []);
    assert(Math.min(...metrics.heights) >= (mobile ? 44 : 33));

    for (const target of groups.flat()) {
      const link = nav.locator('a[href="#' + target + '"]');
      if (await link.evaluate(node => Boolean(node.closest("[inert]")))) {
        await link.locator("xpath=ancestor::*[contains(@class,'nav-disclosure')]").locator("button").click();
        assert.equal(await nav.locator(".nav-toggle[aria-expanded=true]").count(), 1);
      }
      await link.click();
      await page.waitForURL(origin + "/#" + target);
      await current(target);
      if (mobile) await nav.waitFor({state:"hidden"});
      if (target === "tasks/board") {
        await page.locator(".task-kanban").getByText(FIRST.title, {exact:true}).first().waitFor();
        await shot("-kanban");
      }
      if (mobile) await open();
    }
    for (const [hash, target] of [["tasks/board/review","tasks/board"], ["tasks/list/ready","tasks"],
      ["tasks/graph","tasks"], ["sessions/fixture","sessions"], ["settings/subscriptions","settings"],
      ["missions/fixture","missions"]]) {
      await page.goto(origin + "/#" + hash);
      await page.reload();
      await current(target);
    }
    if (mobile && await nav.isVisible()) await page.keyboard.press("Escape");
    await open();
    const operations = page.locator("#operations-toggle");
    assert.equal(await operations.getAttribute("aria-expanded"), "true");
    await operations.press("Enter");
    await current("missions");
    await nav.locator(".nav-current-child a[href='#missions']").waitFor();
    if (mobile) {
      await page.keyboard.press("Escape");
      await page.waitForSelector("#mobile-nav-toggle:focus");
    }
    await page.click("#theme-toggle");
    assert.notEqual(await page.locator("html").getAttribute("data-theme"), theme);
    await current("missions");
    await page.setViewportSize({width:1024,height:720});
    await menu.click();
    await page.setViewportSize({width:1025,height:720});
    await page.waitForSelector("#sidebar #primary-nav a[aria-current=page]:focus");
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    assert.deepEqual(issues, []);
    console.log(tag, "25 destinations, 6 deep links, keyboard, theme and resizing passed");
  } finally {
    await context.close();
  }
}

async function main() {
  seedProject();
  const origin = await startServer();
  browser = await launch(require("playwright"));
  if (process.argv.includes("--density")) {
    const measure = require("./density.cjs");
    await measure({openPage, origin, screens, groups, failures, marker: BRIEF_MARKER});
    return;
  }
  for (const [width,height,theme] of [[1440,900,"light"],[375,812,"dark"],[1440,900,"dark"],
                                      [375,812,"light"],[320,568,"light"]]) {
    try { await exercise(origin,width,height,theme); }
    catch (error) { failures.push(error.message); console.error(width, theme, error.stack); }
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
