"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../dashboard/command-center.js"), "utf8");

function fixture(fetch, page = "orchestrator") {
  let counter = 0;
  const context = vm.createContext({
    selectedProject: "",
    list: (value) => Array.isArray(value) ? value : [],
    fetch,
    crypto: {randomUUID: () => `request-${++counter}`},
    AbortSignal,
    route: () => [page],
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

test("authorized excerpts never enter history and a dropped view fences late replies", async () => {
  const run = fixture(async () => ({
    ok: true,
    json: async () => ({ok: true, request_id: "request-1", project_id: "host",
      result: {items: [{id: "note", excerpt: "synthetic approved excerpt"}]}})
  }), "knowledge");
  const states = await run(`(async () => {
    const state = currentConsole();
    state.data = {writable: true, csrf_token: "fixture", project_id: "host"};
    await submitConsoleCommand("intelligence.reuse", {source_project: "source", grant_id: "grant", query: "note"});
    const recorded = [state.history.length, recentCommand(state, "intelligence.reuse").items.length];
    clearEvidenceViews(state);
    const delayed = storeEvidenceView(state, 0, {action: "intelligence.reuse", payload: {}, result: {items: ["blurred"]}});
    selectedProject = "child";
    const child = currentConsole();
    selectedProject = "";
    return [recorded, delayed, Boolean(recentCommand(child, "intelligence.reuse")),
      Boolean(recentCommand(currentConsole(), "intelligence.reuse"))];
  })()`);
  assert.deepEqual(JSON.parse(JSON.stringify(states)), [[0, 1], false, false, false]);
});

test("a revoked incoming share is removed by access revalidation", async () => {
  const run = fixture(async () => ({}), "knowledge");
  const states = await run(`(async () => {
    const state = currentConsole();
    state.data = {writable: true, csrf_token: "fixture", project_id: "host"};
    storeEvidenceView(state, 0, {action: "intelligence.reuse", payload: {grant_id: "fixture"},
      result: {items: [{excerpt: "known"}]}});
    state.evidenceViews[0].checkedAt = 0;
    await refreshEvidenceViews(state, async (_state, action, args) => {
      if (action !== "intelligence.reuse" || args.grant_id !== "fixture") throw Error("wrong access check");
      throw Error("share revoked");
    });
    return [state.evidenceViews.length, state.history.length, state.evidenceVersion];
  })()`);
  assert.deepEqual(Array.from(states), [0, 0, 2]);
});

test("a result received for an old scope never enters either project's view", async () => {
  let resolveResponse;
  const run = fixture(() => new Promise((resolve) => { resolveResponse = resolve; }), "knowledge");
  const inFlight = run(`(async () => {
    const state = currentConsole();
    state.data = {writable: true, csrf_token: "fixture", project_id: "host"};
    const pending = submitConsoleCommand("intelligence.search", {query: "note"});
    clearEvidenceViews(state);
    selectedProject = "child";
    await pending;
    return [Boolean(recentCommand(state, "intelligence.search")), Boolean(recentCommand(currentConsole(), "intelligence.search"))];
  })()`);
  resolveResponse({ok: true, json: async () => ({ok: true, request_id: "request-1", project_id: "host", result: {items: ["private"]}})});
  assert.deepEqual(Array.from(await inFlight), [false, false]);
});
