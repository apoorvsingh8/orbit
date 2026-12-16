const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");

const dashboard = join(__dirname, "../dashboard");
const markup = readFileSync(join(dashboard, "index.html"), "utf8");
const styles = readFileSync(join(dashboard, "styles.css"), "utf8");

test("the responsive drawer shares the desktop sidebar's 24 unique routes", () => {
  const [navigation] = /<nav id="primary-nav"[\s\S]+?<\/nav>/.exec(markup);
  const hashes = [...navigation.matchAll(/href="#([^"]+)"/g)].map(([, hash]) => hash);
  assert.deepEqual(new Set(hashes), new Set([
    "workspace", "overview", "orchestrator", "tasks", "inbox", "deliverables",
    "projects", "portfolio", "agents", "sessions", "capabilities", "marketplace", "knowledge", "settings",
    "review", "missions", "evidence", "queue", "automation", "activity", "desktop", "blockers", "recovery", "budgets"
  ]));
  assert.equal(hashes.length, 24);
  assert.equal(markup.match(/id="primary-nav"/g).length, 1);
  assert.match(markup, /<dialog id="mobile-nav-drawer"/);
});

test("reduced motion disables disclosure and drawer transitions", () => {
  assert.match(styles, /@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{[^{}]*\.nav-panel,\s*\.nav-drawer,\s*\.nav-drawer::backdrop\s*\{\s*transition:\s*none/);
});
