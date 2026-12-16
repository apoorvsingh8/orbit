"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../dashboard/command-center.js"), "utf8");

function fixture(fetch) {
  let counter = 0;
  const context = vm.createContext({
    selectedProject: "",
    fetch,
    crypto: {randomUUID: () => `request-${++counter}`},
    AbortSignal,
    route: () => ["orchestrator"],
    refresh: () => {},
    byId: () => ({textContent: ""})
  });
  return (expression) => vm.runInContext(script + "\nrenderCommandCenter = () => {};\n" + expression, context);
}

test("an ambiguous command can be retried only with the same scoped envelope", async () => {
  const requests = [];
  const run = fixture(async (url, options) => {
    assert.equal(url, "/api/commands");
    requests.push(JSON.parse(options.body));
    if (requests.length === 1) throw Error("response lost");
    return {ok: true, json: async () => ({ok: true, request_id: "request-1", project_id: "child", result: {}})};
  });
  await run(`(async () => {
    selectedProject = "child";
    const state = currentConsole();
    state.data = {writable: true, csrf_token: "fixture", project_id: "child"};
    await submitConsoleCommand("planning.draft", {goal: "sample"});
    await submitConsoleCommand("planning.draft", {goal: "another"});
    await submitConsoleCommand(state.retry.action, state.retry.payload, state.retry);
  })()`);
  assert.equal(requests.length, 2);
  assert.deepEqual(requests[0], {action: "planning.draft", request_id: "request-1", payload: {goal: "sample", _project: "child"}});
  assert.deepEqual(requests[1], requests[0]);
});

test("an unconfirmed server intent remains scoped when switching workspaces", async () => {
  const run = fixture(async () => ({ok: false, json: async () => ({ok: false, error: {code: "outcome_unconfirmed"}})}));
  const found = await run(`(async () => {
    selectedProject = "child";
    const child = currentConsole();
    child.data = {writable: true, csrf_token: "fixture", project_id: "child"};
    await submitConsoleCommand("parallel.execute", {plan_id: "plan"});
    selectedProject = "";
    const hostHold = currentConsole().hold;
    selectedProject = "child";
    return [hostHold, currentConsole().hold?.request_id];
  })()`);
  assert.deepEqual(Array.from(found), [null, "request-1"]);
});

test("a mismatched project response disables commands", async () => {
  const run = fixture(async () => ({ok: true, json: async () => ({
    schema_version: 1, project_id: "host", writable: true, csrf_token: "fixture"
  })}));
  const observed = await run(`(async () => {
    selectedProject = "child";
    await refreshConsole();
    return [currentConsole().fault, writeToken(currentConsole())];
  })()`);
  assert.deepEqual(Array.from(observed), ["The console returned a different project.", ""]);
});
