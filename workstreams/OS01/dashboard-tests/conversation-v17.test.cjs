"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../dashboard/conversation-v17.js"), "utf8");

function seed(extra = {}) {
  const state = vm.createContext({URLSearchParams, ...extra});
  vm.runInContext(script, state);
  return (expression) => vm.runInContext(expression, state);
}

test("stream routing scopes a resume cursor to its selected workspace", () => {
  const run = seed();
  assert.equal(run('v17EventUrl("child-project", "opaque.2")'), "/api/events?project=child-project&after=opaque.2");
  assert.equal(run('v17EventUrl("", "")'), "/api/events");
});

test("stream ignores a different project, rejects malformed data, and retains only public metadata", () => {
  const run = seed();
  assert.equal(run('parseV17Event("ready", "bad-json", "child")'), null);
  assert.equal(run('parseV17Event("update", `{"schema_version":1,"project_id":"host","cursor":"host.1","action":"foo.bar"}`, "child")'), null);
  const received = run(`parseV17Event("update", JSON.stringify({schema_version: 1, project_id: "child",
    cursor: "child.2", action: "orchestrator.tick", state: "completed", status: 200, text: "never keep"}), "child")`);
  assert.deepEqual(JSON.parse(JSON.stringify(received)), {
    cursor: "child.2", action: "orchestrator.tick", state: "completed", status: 200
  });
});
