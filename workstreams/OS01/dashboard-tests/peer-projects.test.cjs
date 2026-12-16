"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../dashboard/command-center.js"), "utf8");

function node(tag, text, className) {
  const self = {
    tag, text, className, children: [], classList: {add(name) { self.className = `${self.className || ""} ${name}`.trim(); }},
    append(...items) { self.children.push(...items); },
    after() {}, setAttribute() {}, addEventListener() {},
    get firstElementChild() { return { after: (item) => self.children.splice(1, 0, item) }; }
  };
  return self;
}

function run() {
  const starters = [];
  const context = vm.createContext({
    selectedProject: "", hostProject: "host", projectDirectory: [],
    list: (value) => Array.isArray(value) ? value : [],
    element: node, badge: (text) => node("span", text),
    workspaceStarter: (...args) => { starters.push(args); return node("section", args[1]); }
  });
  vm.runInContext(script + "\nconsoleCard = (title) => element('article', title);\nglobalThis.out = consoleProjects();", context);
  return {starters, card: context.out};
}

test("project prompts are compact, keep labels and never mention the project hub flag", () => {
  const {starters} = run();
  assert.equal(starters.length, 2);
  assert.deepEqual(starters.map((args) => [args[1], args[2], args[3]]), [
    ["New project", "Copy new project prompt", true],
    ["Add existing project", "Copy add existing prompt", true]
  ]);
  for (const [prompt] of starters) {
    assert.ok(!prompt.includes("--project-hub"));
    assert.match(prompt, /--workspace FOLDER --no-launch/);
  }
  assert.ok(!script.slice(script.indexOf("function consoleProjects"), script.indexOf("function consoleTaskControls")).includes("--project-hub"));
});

test("starters use a responsive grid and project tools are scoped by name", () => {
  const {card} = run();
  assert.ok(card.children.some((child) => child.className === "console-rows" || child.className === "project-starters"));
  const groups = card.children.filter((child) => child.className === "project-starters");
  assert.equal(groups.length, 1);
  assert.equal(groups[0].children.length, 2);
  assert.match(script, /consoleCard\("Current project tools", `Apply only to \$\{scope\}/);
  assert.match(readFileSync(path.join(__dirname, "../dashboard/styles.css"), "utf8"), /\.project-starters \{[^}]*auto-fit[^}]*minmax\(min\(100%, 240px\)/);
});
