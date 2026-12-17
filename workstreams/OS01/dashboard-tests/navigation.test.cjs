const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const dashboard = join(__dirname, "../dashboard");
const markup = readFileSync(join(dashboard, "index.html"), "utf8");
const styles = readFileSync(join(dashboard, "styles.css"), "utf8");

test("the responsive drawer shares the desktop sidebar's 25 unique routes", () => {
  const [navigation] = /<nav id="primary-nav"[\s\S]+?<\/nav>/.exec(markup);
  const hashes = [...navigation.matchAll(/href="#([^"]+)"/g)].map(([, hash]) => hash);
  assert.deepEqual(new Set(hashes), new Set([
    "workspace", "overview", "orchestrator", "tasks", "tasks/board", "inbox", "deliverables",
    "projects", "portfolio", "agents", "sessions", "capabilities", "marketplace", "knowledge", "settings",
    "review", "missions", "evidence", "queue", "automation", "activity", "desktop", "blockers", "recovery", "budgets"
  ]));
  assert.equal(hashes.length, 25);
  assert.equal(markup.match(/id="primary-nav"/g).length, 1);
  assert.match(markup, /<dialog id="mobile-nav-drawer"/);
});

test("reduced motion disables disclosure and drawer transitions", () => {
  assert.match(styles, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^{}]*\.nav-panel,\s*\.nav-drawer,\s*\.nav-drawer::backdrop\s*\{\s*transition:\s*none/);
});

test("work and project links are outside disclosures, with visible labels for every icon", () => {
  const [nav] = /<nav id="primary-nav"[\s\S]+?<\/nav>/.exec(markup);
  const links = (group) => [...group.matchAll(/<a href="#([^"]+)"/g)].map(([, route]) => route);
  assert.deepEqual(links(/nav-primary[\s\S]+?<\/div>/.exec(nav)[0]),
    ["workspace", "inbox", "tasks", "tasks/board", "sessions", "orchestrator", "deliverables"]);
  assert.deepEqual(links(/nav-utilities[\s\S]+?<\/div>/.exec(nav)[0]), ["projects", "settings"]);
  assert.equal(nav.match(/<svg class="nav-icon"[^>]+aria-hidden="true">.*?<\/svg><span>[^<]+<\/span>/g).length, 28);
  assert.equal(markup.match(/id="project-select"/g).length, 1);
  assert.equal(markup.match(/href="#projects"/g).length, 1);
});

test("each disclosure owns one distinct panel and starts outside keyboard navigation", () => {
  const toggles = [...markup.matchAll(/<button id="([^"]+)" class="nav-toggle" type="button" aria-expanded="false" aria-controls="([^"]+)"/g)];
  assert.equal(toggles.length, 3);
  assert.equal(new Set(toggles.map(([, , panel]) => panel)).size, 3);
  for (const [, toggle, panel] of toggles) {
    assert.ok(markup.includes('role="group" aria-labelledby="' + toggle + '"'));
    assert.ok(markup.includes('id="' + panel + '" class="nav-panel" aria-hidden="true" inert'));
  }
});

test("one active destination follows the selected task view and nested routes", () => {
  const current = runInNewContext(readFileSync(join(dashboard, "navigation.js"), "utf8") + "\nnavigationRoute");
  assert.equal(current("tasks", "board"), "tasks/board");
  for (const view of ["graph", "list", undefined]) assert.equal(current("tasks", view), "tasks");
  assert.equal(current("sessions", "board"), "sessions");
  assert.equal(current("onboarding"), "settings");
});
