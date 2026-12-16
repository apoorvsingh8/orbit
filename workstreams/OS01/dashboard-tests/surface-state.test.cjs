"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const script = readFileSync(join(__dirname, "../dashboard/surface-state.js"), "utf8");
const readState = runInNewContext(script + "\ndashboardReadState");

test("Workspace waits for its console without making unrelated status reads a prerequisite", () => {
  assert.equal(readState("workspace", true, null, "", {data: null, fault: ""}), "loading");
  assert.equal(readState("workspace", true, null, "", {data: {workspace: []}, fault: ""}), "ready");
  assert.equal(readState("workspace", true, null, "", {data: null, fault: "offline"}), "ready");
});

test("independent onboarding and cached route views stay available during other reads", () => {
  const initial = {data: null, fault: ""};
  assert.equal(readState("onboarding", false, null, "", initial), "ready");
  assert.equal(readState("evidence", false, null, "", initial), "loading");
  assert.equal(readState("evidence", false, null, "offline", initial), "ready");
  assert.equal(readState("tasks", true, {tasks: []}, "", {data: {planning: []}, fault: ""}), "ready");
});
