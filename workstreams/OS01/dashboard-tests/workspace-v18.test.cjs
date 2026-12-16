const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const assert = require("node:assert/strict");
const test = require("node:test");

const source = readFileSync(join(__dirname, "../dashboard/workspace-v18.js"), "utf8");

function loadWorkspace(overrides = {}) {
  const state = {data: {project_id: "fixture"}};
  const mount = {replaceChildren() {}};
  const context = {
    currentConsole: () => state, route: () => ["workspace"], byId: () => mount, clearTimeout,
    writeToken: () => "synthetic-csrf", list: (value) => Array.isArray(value) ? value : [],
    ...overrides
  };
  const helpers = runInNewContext(`${conversationHelpers}\n${source}
    ({workspaceStarter, workspacePriorityRows, workspaceSelection, workspaceClient, clearWorkspaceView, loadWorkspaceThread,
      workspaceApproved, workspaceRunSummary, workspaceAutoDrives, workspaceWakeSummary, workspaceRowLabel, v17GoalLabel})`, context);
  return {state, ...helpers};
}

// Only the pure title helpers from conversation-v17.js, so the test needs no DOM.
const conversationSource = readFileSync(join(__dirname, "../dashboard/conversation-v17.js"), "utf8");
const conversationHelpers = ["v17SafeTitle", "v17GoalLabel"].map((name) => {
  const start = conversationSource.indexOf(`function ${name}(`);
  return conversationSource.slice(start, conversationSource.indexOf("\n}\n", start) + 3);
}).join("\n");

test("goal labels keep explicit titles and fall back safely without reading private goal text", () => {
  const {v17GoalLabel, workspaceRowLabel} = loadWorkspace();
  assert.equal(v17GoalLabel({id: "goal-86733382ae127f6546", custom_title: "Ship billing", goal: "secret"}), "Ship billing");
  assert.equal(v17GoalLabel({id: "goal-86733382ae127f6546", title: "Release notes"}), "Release notes");
  const dated = v17GoalLabel({id: "goal-86733382ae127f6546", title: "goal-86733382ae127f6546", goal: "private text", created_at: "2026-12-16T15:20:00Z"});
  assert.match(dated, /^Goal · /);
  assert.doesNotMatch(dated, /private|86733382|Invalid/);
  assert.equal(v17GoalLabel({id: "goal-86733382ae127f6546", created_at: "not a date"}), "Goal · 6546");
  assert.equal(v17GoalLabel({}), "Goal");
  assert.equal(workspaceRowLabel({kind: "orchestrator", id: "w1", source_id: "run-abcdef123", title: "run-abcdef123"}), "Goal · w1");
  assert.equal(workspaceRowLabel({kind: "session", id: "s1", title: "Fix bug"}), "Fix bug");
});

test("goal labels hide 'Run goal-<hex>' generated titles with or without a row id", () => {
  const {v17GoalLabel} = loadWorkspace();
  const title = "Run goal-2324cd6d347b6a6454";
  const withId = v17GoalLabel({id: "goal-2324cd6d347b6a6454", title, goal: "private text", created_at: "2026-12-16T15:20:00Z"});
  const withoutId = v17GoalLabel({title, goal: "private text", created_at: "2026-12-16T15:20:00Z"});
  for (const label of [withId, withoutId]) {
    assert.match(label, /^Goal · /);
    assert.doesNotMatch(label, /Run|2324cd|private/);
  }
  assert.equal(v17GoalLabel({id: "goal-2324cd6d347b6a6454", title}), "Goal · 6454");
  assert.equal(v17GoalLabel({title}), "Goal");
  assert.equal(v17GoalLabel({title: "Run goal-2324cd6d347b6a6454", custom_title: "Run payroll"}), "Run payroll");
  assert.equal(v17GoalLabel({title: "Run the release checklist"}), "Run the release checklist");
});

test("automatic progress off is a single state with one enable action", () => {
  const {workspaceWakeSummary} = loadWorkspace();
  const view = workspaceWakeSummary({id: "run-a", status: "ready"}, {state: "off"});
  assert.equal(view.text, "Automatic progress is off.");
  assert.equal(view.prompt.label, "Copy prompt to enable");
});

test("unsnoozed decisions surface before pinned threads without pending input", () => {
  const {workspacePriorityRows} = loadWorkspace();
  const result = workspacePriorityRows([
    {id: "snoozed", pinned: true, attention: true, snoozed_until: "2099-12-01T00:00:00Z"},
    {id: "plain", pinned: false}, {id: "needs-input", attention: true}
  ]);
  assert.equal(result.map(({id}) => id).join(","), "needs-input,snoozed,plain");
});

test("compare keeps a primary and only one secondary thread", () => {
  const {workspaceSelection} = loadWorkspace();
  const paired = workspaceSelection(["primary"], "secondary", true);
  assert.equal(paired.join(","), "primary,secondary");
  assert.equal(workspaceSelection(paired, "replacement", true).join(","), "primary,replacement");
  assert.equal(workspaceSelection(paired, "secondary", false).join(","), "secondary");
});

test("clearing a project view fences delayed detail responses before any transcript read", async () => {
  let resolve;
  const actions = [];
  const {state, workspaceClient, clearWorkspaceView, loadWorkspaceThread} = loadWorkspace({
    readV17Action(_state, action) {
      actions.push(action);
      return new Promise((finish) => { resolve = finish; });
    }
  });
  const client = workspaceClient(state);
  client.selected = ["thread-a"];
  const request = loadWorkspaceThread(state, "thread-a");
  clearWorkspaceView(state);
  resolve({project_id: "fixture", thread: {id: "thread-a", kind: "orchestrator", source_id: "run-a"}});
  await request;
  assert.deepEqual(actions, ["workspace.show"]);
  assert.equal(client.details.size, 0);
});

test("approval_expires from list_runs counts as approval and scheduler suppresses manual advance", () => {
  const {workspaceApproved, workspaceRunSummary, workspaceAutoDrives} = loadWorkspace({v17Label: (value) => value});
  const future = new Date(Date.now() + 3600e3).toISOString();
  const past = new Date(Date.now() - 3600e3).toISOString();
  const run = {id: "run-a", status: "ready", approval_expires: future};
  assert.equal(workspaceApproved(run), true);
  assert.equal(workspaceApproved({approval: {expires: future}}), true);
  assert.equal(workspaceApproved({approval_expires: past}), false);
  assert.match(workspaceRunSummary(run, null).text, /choose Advance/);
  const wake = {state: "enabled", runner_active: true, scope: []};
  assert.equal(workspaceAutoDrives(run, wake), true);
  assert.doesNotMatch(workspaceRunSummary(run, wake).text, /choose Advance/);
  assert.equal(workspaceAutoDrives(run, {...wake, runner_active: false}), false);
  assert.equal(workspaceAutoDrives(run, {...wake, scope: ["other"]}), false);
});

test("the starter copies the visible agent request and supports manual copying after denial", async () => {
  let clipboard = "";
  let denied = false;
  const {workspaceStarter} = loadWorkspace({
    element(tag, text) {
      return {
        tag, textContent: text, children: [],
        append(...children) { this.children.push(...children); },
        setAttribute() {},
        focus() { this.focused = true; },
        select() { this.selected = true; }
      };
    },
    action: (textContent, click) => ({textContent, click}),
    navigator: {
      clipboard: {
        async writeText(text) {
          if (denied) throw new Error("Clipboard blocked");
          clipboard = text;
        }
      }
    }
  });
  const [, prompt, manual, controls] = workspaceStarter().children;
  const [copy, status] = controls.children;
  assert.equal(manual.hidden, true);
  await copy.click();
  assert.equal(clipboard, prompt.textContent);
  assert.match(clipboard, /installed Orbit.*before starting work/);
  assert.equal(status.textContent, "Copied.");
  denied = true;
  await copy.click();
  assert.equal(manual.hidden, false);
  assert.equal(manual.value, prompt.textContent);
  assert.equal(manual.focused && manual.selected, true);
  assert.equal(status.textContent, "Copy the selected prompt.");
});
