const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");

const dashboard = join(__dirname, "../dashboard");
const files = [
  join(dashboard, "styles.css"),
  join(dashboard, "keel-theme.css"),
  join(__dirname, "../../../project_os/remote_monitor_page.py")
];

test("dashboard and monitor styles keep even edges without start accents or inset rails", () => {
  const physicalOrLogicalEdge = /\bborder-(?:left|right|top|bottom|inline-(?:start|end)|block-(?:start|end))(?=[\s:-])/i;
  const insetShadow = /\bbox-shadow\s*:[^;{}]*\binset\b/i;
  for (const file of files) {
    const source = readFileSync(file, "utf8");
    assert.doesNotMatch(source, physicalOrLogicalEdge, file);
    assert.doesNotMatch(source, insetShadow, file);
  }
});

test("native select and summary controls have closed and open chevrons", () => {
  const shared = readFileSync(join(dashboard, "keel-theme.css"), "utf8");
  const style = readFileSync(join(dashboard, "styles.css"), "utf8");
  assert.match(shared, /select\s*\{[^{}]*background-image:\s*var\(--chevron-down\)/);
  assert.match(style, /details > summary,[^{}]+\{[^{}]*background-image:\s*var\(--chevron-down\)/);
  assert.match(style, /details\[open\] > summary,[^{}]+\{[^{}]*background-image:\s*var\(--chevron-up\)/);
});
