const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const script = readFileSync(join(__dirname, "../dashboard/theme.js"), "utf8");

function mountTheme(storage) {
  const label = {};
  const attributes = {};
  const handlers = {};
  const root = {dataset: {}};
  const button = {
    addEventListener(name, handler) { handlers[name] = handler; },
    querySelector() { return label; },
    setAttribute(name, value) { attributes[name] = value; }
  };
  const meta = {setAttribute(name, value) { this[name] = value; }};
  const document = {documentElement: root, readyState: "complete", getElementById: () => button, querySelector: () => meta};
  runInNewContext(script, {document, window: {localStorage: storage}});
  return {root, meta, label, attributes, click: () => handlers.click()};
}

test("theme starts dark and applies the locally saved light preference before display", () => {
  const persisted = new Map();
  const storage = {getItem: (key) => persisted.get(key), setItem: (key, value) => persisted.set(key, value)};
  const first = mountTheme(storage);
  assert.equal(first.root.dataset.theme, "dark");
  assert.equal(first.meta.content, "#080A0D");
  assert.equal(first.attributes["aria-label"], "Switch to light mode");
  first.click();
  assert.equal(persisted.get("orbit-theme"), "light");
  const reloaded = mountTheme(storage);
  assert.equal(reloaded.root.dataset.theme, "light");
  assert.equal(reloaded.meta.content, "#F4F4F6");
  assert.equal(reloaded.attributes["aria-label"], "Switch to dark mode");
  reloaded.click();
  assert.equal(persisted.get("orbit-theme"), "dark");
});

test("blocking local storage still permits switching the current page", () => {
  const denied = () => { throw new Error("No storage"); };
  const page = mountTheme({getItem: denied, setItem: denied});
  assert.equal(page.root.dataset.theme, "dark");
  page.click();
  assert.equal(page.root.dataset.theme, "light");
  assert.equal(page.label.textContent, "Dark");
});
