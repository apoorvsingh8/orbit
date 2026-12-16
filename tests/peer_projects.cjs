#!/usr/bin/env node
"use strict";
/*
 * Browser regression for peer projects in a disposable *installed* Orbit setup.
 *
 * Usage (from the repository root):
 *   NODE_PATH=<dir containing node_modules> ORBIT_QA_PYTHON=<python3> node tests/peer_projects.cjs
 *
 * Optional environment: ORBIT_QA_CHROME, ORBIT_QA_PYTHON (default python3), ORBIT_QA_SCREENS (same as tests/goal_dashboard.cjs).
 *
 * What it does, all under one temp dir (HOME is pointed there; removed on exit except screenshots):
 *   1. Runs setup.py (--no-launch --no-browser) for two independent sibling workspaces into one installation,
 *      relying on automatic discovery (no --project-hub), then seeds one distinct task in each.
 *   2. Serves each workspace with the *installed* release code (discovery only resolves from an installed release).
 *   3. Checks the Projects screen from both serving contexts, and again after switching to the non-serving project:
 *      both projects are listed as peers, one is current, no "Host workspace" / "(host)" wording, no --project-hub
 *      recommendation, and the New project / Add existing project prompts copied to the clipboard do not depend on
 *      project names or paths (identical in every context).
 *   4. Checks that switching projects switches task data without leaking the other project's tasks.
 * Browser requests to non-loopback hosts are aborted and counted as failures. No provider, network or real data is used.
 */
const assert = require("node:assert/strict");
const { spawn, spawnSync } = require("node:child_process");
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const repo = path.resolve(__dirname, "..");
const python = process.env.ORBIT_QA_PYTHON || "python3";
const temp = fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(), "orbit-peer-qa-")));
const screens = process.env.ORBIT_QA_SCREENS
  ? fs.realpathSync(process.env.ORBIT_QA_SCREENS)
  : fs.mkdtempSync(path.join(os.tmpdir(), "orbit-peer-qa-shots-"));
const installDir = path.join(temp, "install");
const A = { id: "peer-alpha", dir: path.join(temp, "work", "peer-alpha-folder"), task: "Alpha only fixture task" };
const B = { id: "peer-beta", dir: path.join(temp, "work", "peer-beta-folder"), task: "Beta only fixture task" };
const failures = [];
const servers = [];
let browser = null;
let release = null;

const STEP_TIMEOUT = 10000;
const CHECK_TIMEOUT = 60000;
const SUITE_TIMEOUT = 600000;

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
    input: options.input, encoding: "utf8", timeout: 120000 });
  if (result.status !== 0) {
    throw new Error(`${command} ${args.join(" ")} failed: ${(result.stderr || result.stdout || "").trim().slice(0, 300)}`);
  }
  return result;
}

function setup(project) {
  fs.mkdirSync(project.dir, { recursive: true });
  const out = run(python, ["-B", "setup.py", "--workspace", project.dir, "--install-dir", installDir,
    "--project-id", project.id, "--no-launch", "--no-browser"]);
  const result = JSON.parse(out.stdout);
  assert.equal(result.discovery && result.discovery.status, "listed", `${project.id} was not auto-discovered: ${JSON.stringify(result.discovery)}`);
}

function seedTask(project) {
  run(python, ["-B", "-m", "project_os", "--root", project.dir, "task", "add", project.id + "-task", project.task], { cwd: release });
}

function startServer(project) {
  // Run the installed release so automatic discovery (which refuses checkouts) is active.
  const code = "import sys\nfrom project_os.dashboard import serve\nserve(sys.argv[1], 0, settings_writes=True)";
  const child = spawn(python, ["-B", "-c", code, project.dir], { cwd: release, stdio: ["ignore", "pipe", "pipe"],
    env: { ...process.env, PYTHONDONTWRITEBYTECODE: "1", HOME: temp } });
  servers.push(child);
  let stderr = "";
  child.stderr.on("data", (chunk) => { stderr += chunk; });
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("dashboard did not start: " + stderr.slice(0, 300))), 15000);
    child.stdout.on("data", (chunk) => {
      const match = /http:\/\/127\.0\.0\.1:\d+/.exec(String(chunk));
      if (match) { clearTimeout(timer); resolve(match[0]); }
    });
    child.on("exit", (code) => reject(new Error(`dashboard exited ${code}: ${stderr.slice(0, 300)}`)));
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

async function openPage(origin, issues) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, colorScheme: "light", deviceScaleFactor: 1 });
  await context.grantPermissions(["clipboard-read", "clipboard-write"], { origin }).catch(() => {});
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
  return { context, page };
}

async function go(page, hash) {
  await page.evaluate((value) => { location.hash = value; }, hash);
  await page.waitForFunction((value) => location.hash === value, hash);
  await page.waitForTimeout(250);
}

const shot = (page, name) => page.screenshot({ path: path.join(screens, name + ".png") }).catch(() => {});

// The Projects page body, once both peers are listed (discovery is read asynchronously).
async function projectsText(page, ids) {
  await go(page, "#projects");
  await page.waitForFunction(([want]) => {
    const text = document.body.innerText;
    return want.every((id) => text.includes(id));
  }, [ids]);
  return page.evaluate(() => document.body.innerText);
}

const openButton = (page, id) => page.getByRole("button", { name: new RegExp("^Open project\\s+" + id + "$", "i") });

// Rows are scoped to the Projects list card so the project selector's "Current project" option or any other page text cannot match.
const projectRows = (page) => page.locator('[aria-label="All projects"] .console-record');
const projectRow = (page, id) => projectRows(page).filter({ has: page.getByText(id, { exact: true }) });
const currentBadge = (scope) => scope.getByText("Current project", { exact: true });

async function assertCurrentProject(page, current, other, where) {
  await projectRow(page, current.id).first().waitFor({ state: "visible" });
  assert.equal(await projectRows(page).count(), 2, `${where}: expected exactly two project rows`);
  assert.equal(await projectRow(page, current.id).count(), 1, `${where}: expected one row for ${current.id}`);
  assert.equal(await projectRow(page, other.id).count(), 1, `${where}: expected one row for ${other.id}`);
  assert.equal(await currentBadge(projectRows(page)).count(), 1, `${where}: expected exactly one "Current project" badge in the list`);
  assert.equal(await currentBadge(projectRow(page, current.id)).count(), 1, `${where}: ${current.id} row lacks the "Current project" badge`);
  assert.equal(await currentBadge(projectRow(page, other.id)).count(), 0, `${where}: ${other.id} row wrongly shows "Current project"`);
  assert.equal(await openButton(page, other.id).count(), 1, `${where}: ${other.id} row lacks its Open project button`);
  assert.equal(await projectRow(page, other.id).getByRole("button", { name: /^Open project/i }).count(), 1, `${where}: Open project button not in the ${other.id} row`);
  assert.equal(await projectRow(page, current.id).getByRole("button", { name: /Open project/i }).count(), 0, `${where}: ${current.id} row offers Open project`);
}

function assertPeerWording(text, where) {
  assert(!/host workspace/i.test(text), `${where}: page says "Host workspace"`);
  assert(!/\(host\)/i.test(text), `${where}: page shows a "(host)" label`);
  assert(!/--project-hub/.test(text), `${where}: page mentions --project-hub`);
  assert(/New project/.test(text) && /Add existing project/.test(text), `${where}: New project / Add existing project entries missing`);
}

async function copyPrompt(page, buttonName) {
  await page.evaluate(() => navigator.clipboard.writeText("sentinel-before-copy"));
  await page.getByRole("button", { name: buttonName }).first().click();
  await page.waitForFunction(() => navigator.clipboard.readText().then((v) => v !== "sentinel-before-copy", () => false));
  return page.evaluate(() => navigator.clipboard.readText());
}

function assertNameFree(prompt, where) {
  assert(prompt.length > 40, `${where}: copied prompt is empty or too short`);
  for (const token of [A.id, B.id, "peer-alpha", "peer-beta", path.basename(A.dir), path.basename(B.dir), temp, "alpha", "beta"]) {
    assert(!prompt.toLowerCase().includes(String(token).toLowerCase()), `${where}: copied prompt depends on project name/path "${token}"`);
  }
  // The prompt may forbid --project-hub, but must never instruct using it.
  for (const match of prompt.matchAll(/--project-hub/g)) {
    assert(/(not|never|don't)\s+use\s+$/i.test(prompt.slice(Math.max(0, match.index - 20), match.index)), `${where}: prompt recommends --project-hub`);
  }
  assert(!/host workspace|\(host\)/i.test(prompt), `${where}: prompt uses host wording`);
}

async function main() {
  const playwright = require("playwright");
  setup(A);
  setup(B);
  release = path.join(installDir, "releases", fs.readFileSync(path.join(installDir, "current"), "utf8").trim());
  assert(fs.statSync(release).isDirectory(), "installed release directory missing");
  seedTask(A);
  seedTask(B);
  const originA = await startServer(A);
  const originB = await startServer(B);
  browser = await launch(playwright);
  console.log(`serving ${A.id} ${originA}\nserving ${B.id} ${originB}\nscreenshots ${screens}`);

  const issues = [];
  const prompts = {};
  const both = [A.id, B.id];

  for (const [serving, other, origin] of [[A, B, originA], [B, A, originB]]) {
    const { context, page } = await openPage(origin, issues);
    const label = `serving ${serving.id}`;
    try {
      await check(`${label}: Projects lists both as peers and marks one current`, async () => {
        const text = await projectsText(page, both);
        assertPeerWording(text, label);
        await assertCurrentProject(page, serving, other, label);
        await assert.doesNotReject(openButton(page, other.id).waitFor({ state: "visible" }), "no Open project button for the other project");
        assert.equal(await openButton(page, serving.id).count(), 0, "serving project offers to open itself");
        await shot(page, `${serving.id}-projects`);
      });

      await check(`${label}: copied project prompts are name-independent`, async () => {
        await projectsText(page, both);
        prompts[`${serving.id}:new`] = await copyPrompt(page, /copy.*new project/i);
        prompts[`${serving.id}:existing`] = await copyPrompt(page, /copy.*existing/i);
        assertNameFree(prompts[`${serving.id}:new`], `${label} new`);
        assertNameFree(prompts[`${serving.id}:existing`], `${label} existing`);
        assert.notEqual(prompts[`${serving.id}:new`], prompts[`${serving.id}:existing`], "both buttons copied the same prompt");
      });

      await check(`${label}: tasks show only this project`, async () => {
        await go(page, "#tasks");
        await page.waitForFunction((t) => document.getElementById("task-list")?.innerText.includes(t), serving.task);
        assert(!(await page.locator("#task-list").innerText()).includes(other.task), "other project's task leaked");
      });

      await check(`${label}: switching to the non-serving project, Projects and tasks stay correct`, async () => {
        await projectsText(page, both);
        await openButton(page, other.id).click();
        await page.waitForFunction((id) => document.getElementById("project-select")?.value === id, other.id);
        await go(page, "#tasks");
        await page.waitForFunction((t) => document.getElementById("task-list")?.innerText.includes(t), other.task);
        const switched = await page.locator("#task-list").innerText();
        assert(!switched.includes(serving.task), `${serving.id} task leaked after switching to ${other.id}`);

        const text = await projectsText(page, both);
        assertPeerWording(text, `${label} after switch`);
        await assertCurrentProject(page, other, serving, `${label} after switch`);
        assert.equal(await openButton(page, other.id).count(), 0, "switched-to project still offers Open project");
        await assert.doesNotReject(openButton(page, serving.id).waitFor({ state: "visible" }), "no way back to the serving project");
        const fresh = await copyPrompt(page, /copy.*new project/i);
        const existing = await copyPrompt(page, /copy.*existing/i);
        assertNameFree(fresh, `${label} after switch new`);
        assertNameFree(existing, `${label} after switch existing`);
        assert.equal(fresh, prompts[`${serving.id}:new`], "new project prompt changed after switching project");
        assert.equal(existing, prompts[`${serving.id}:existing`], "add existing prompt changed after switching project");
        await shot(page, `${serving.id}-projects-after-switch`);

        // Return to the serving project: its own data is back and the other's is gone.
        await openButton(page, serving.id).click();
        await page.waitForFunction(() => document.getElementById("project-select")?.value === "");
        await go(page, "#tasks");
        await page.waitForFunction((t) => document.getElementById("task-list")?.innerText.includes(t), serving.task);
        assert(!(await page.locator("#task-list").innerText()).includes(other.task), "other project's task leaked after switching back");
      });
    } finally {
      await context.close();
    }
  }

  await check("prompts are identical whichever project is serving", async () => {
    assert.equal(prompts[`${A.id}:new`], prompts[`${B.id}:new`], "new project prompt differs between contexts");
    assert.equal(prompts[`${A.id}:existing`], prompts[`${B.id}:existing`], "add existing prompt differs between contexts");
  });

  await check("no JavaScript errors or external requests", async () => {
    assert.deepEqual(issues, []);
  });
}

async function cleanup() {
  if (browser) await Promise.race([browser.close().catch(() => {}), new Promise((resolve) => setTimeout(resolve, 5000))]);
  for (const server of servers) {
    if (server.exitCode !== null) continue;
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
