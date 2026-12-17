"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const {runInNewContext} = require("node:vm");

const dashboard = path.join(__dirname, "../dashboard");
const boardSource = readFileSync(path.join(dashboard, "board-v20.js"), "utf8");
const dashboardSource = readFileSync(path.join(dashboard, "dashboard.js"), "utf8");
const markup = readFileSync(path.join(dashboard, "index.html"), "utf8");
const workspaceSource = readFileSync(path.join(dashboard, "workspace-v18.js"), "utf8");

// Pure helpers lifted from dashboard.js so the board is tested against the real ledger rules.
function lift(name) {
  const start = dashboardSource.indexOf(`function ${name}(`);
  assert.notEqual(start, -1, name);
  return dashboardSource.slice(start, dashboardSource.indexOf("\n}\n", start) + 3);
}

function load(hash = "") {
  const labels = {completed: 1, stale: 1, assigned: 1, ready: 1, blocked: 1, pending: 1, queued: 1, review: 1};
  return runInNewContext(`${boardSource}\n${["taskStatus", "route", "taskRouteView"].map(lift).join("\n")}
    ({taskBoardState, taskBoardModel, taskBoardMatches, taskBoardColumns, route, taskRouteView})`, {
    labels, pages: {tasks: 1, overview: 1, workspace: 1}, location: {hash}
  });
}

const column = (model, id) => model.columns.find((entry) => entry.id === id);
const ids = (entry) => Array.from(entry.items, ({task}) => task.id);

test("board has the five columns with counts and reflects ledger status", () => {
  const {taskBoardModel} = load();
  const model = taskBoardModel([
    {id: "a", status: "pending", ready: false, dependencies: ["z"]},
    {id: "b", status: "pending"},
    {id: "c", status: "pending", ready: true},
    {id: "d", status: "assigned", agent: "w"},
    {id: "e", status: "assigned", stale: true},
    {id: "f", status: "completed"}
  ]);
  assert.deepEqual(Array.from(model.columns, (entry) => entry.title), ["Backlog / Waiting", "Ready", "In progress", "Review", "Done"]);
  assert.deepEqual(ids(column(model, "backlog")), ["a", "b"]);
  assert.deepEqual(ids(column(model, "ready")), ["c"]);
  assert.deepEqual(ids(column(model, "progress")), ["d", "e"]);
  assert.deepEqual(ids(column(model, "done")), ["f"]);
  assert.equal(column(model, "review").total, 0);
  assert.equal(model.total, 6);
});

test("a completed queue without a completed ledger entry is Review, never Done", () => {
  const {taskBoardState, taskBoardModel} = load();
  for (const status of ["pending", "assigned"]) {
    const state = taskBoardState({id: "t", status, queue_state: "completed"});
    assert.equal(state.column, "review");
    assert.equal(state.key, "review");
    assert.match(state.note, /no completed entry yet/);
  }
  assert.equal(taskBoardState({id: "t", status: "completed", queue_state: "completed"}).column, "done");
  const model = taskBoardModel([{id: "t", status: "pending", queue_state: "completed"}]);
  assert.deepEqual(ids(column(model, "review")), ["t"]);
  assert.equal(column(model, "done").items.length, 0);
});

test("queued and paused work is not shown as running or as untouched ready work", () => {
  const {taskBoardState} = load();
  const queued = taskBoardState({id: "q", status: "pending", ready: true, queue_state: "queued"});
  assert.deepEqual([queued.column, queued.key], ["ready", "queued"]);
  assert.match(queued.note, /Not started/);
  const paused = taskBoardState({id: "p", status: "pending", ready: true, queue_state: "queued", queue_paused: true});
  assert.deepEqual([paused.column, paused.key], ["ready", "paused"]);
  assert.match(paused.note, /Nothing runs until the queue is resumed/);
  const pausedDispatching = taskBoardState({id: "p", status: "pending", queue_state: "dispatching", queue_paused: true});
  assert.equal(pausedDispatching.column, "ready");
  const dispatching = taskBoardState({id: "d", status: "pending", queue_state: "dispatching"});
  assert.deepEqual([dispatching.column, dispatching.key], ["progress", "dispatching"]);
  assert.match(dispatching.note, /Not confirmed running/);
  const dispatched = taskBoardState({id: "d", status: "pending", queue_state: "dispatched"});
  assert.equal(dispatched.column, "progress");
  assert.doesNotMatch(`${dispatched.label} ${dispatched.note}`, /\brunning\b(?!\.)/i);
  const pausedDispatched = taskBoardState({id: "d", status: "pending", queue_state: "dispatched", queue_paused: true});
  assert.equal(pausedDispatched.key, "paused");
  assert.match(pausedDispatched.note, /queue is paused/);
  assert.equal(taskBoardState({id: "f", status: "pending", queue_state: "failed"}).column, "review");
  // Unknown queue values are ignored rather than trusted.
  assert.equal(taskBoardState({id: "u", status: "pending", ready: true, queue_state: "bogus"}).column, "ready");
  assert.equal(taskBoardState({id: "b", status: "pending", ready: false, queue_state: "queued"}).column, "backlog");
});

test("search and status filters apply across milestone, role, session, and board states", () => {
  const {taskBoardModel, taskBoardMatches} = load();
  const tasks = [
    {id: "t1", title: "Design API", status: "pending", ready: true, milestone: "Alpha", role: "architect"},
    {id: "t2", title: "Build", status: "assigned", agent: "coder", queue_session: "sess-9", queue_provider: "codex-subscription", queue_model: "gpt-test-1", queue_state: "dispatched"},
    {id: "t3", title: "Ship", status: "pending", queue_state: "completed"}
  ];
  assert.equal(taskBoardMatches(tasks[0], "alpha", "all"), true);
  assert.equal(taskBoardMatches(tasks[0], "architect", "all"), true);
  assert.equal(taskBoardMatches(tasks[1], "sess-9", "all"), true);
  assert.equal(taskBoardMatches(tasks[1], "gpt-test-1", "all"), true);
  assert.equal(taskBoardMatches(tasks[1], "codex-subscription", "all"), true);
  assert.equal(taskBoardMatches(tasks[0], "sess-9", "all"), false);
  assert.equal(column(taskBoardModel(tasks, "", "review"), "review").items.length, 1);
  const filtered = taskBoardModel(tasks, "", "ready");
  assert.equal(filtered.shown, 1);
  assert.equal(column(filtered, "ready").total, 1);
  assert.equal(column(taskBoardModel(tasks, "build", "all"), "progress").items.length, 1);
  assert.equal(taskBoardModel(tasks, "zzz", "all").shown, 0);
});

test("cards resolve prerequisite titles and flag missing records", () => {
  const {taskBoardModel} = load();
  const model = taskBoardModel([
    {id: "a", title: "Design", status: "completed"},
    {id: "b", title: "Build", status: "pending", ready: false, dependencies: ["a", "c", "ghost"]},
    {id: "c", title: "Review plan", status: "pending"}
  ]);
  const [card] = column(model, "backlog").items.filter(({task}) => task.id === "b");
  assert.deepEqual(Array.from(card.prerequisites, (req) => ({...req})), [
    {id: "a", title: "Design", done: true, known: true},
    {id: "c", title: "Review plan", done: false, known: true},
    {id: "ghost", title: "ghost", done: false, known: false}
  ]);
});

test("the board has no drag or move controls that could bypass evidence", () => {
  assert.doesNotMatch(boardSource, /draggable|dragstart|ondrop|addEventListener\("drop"|submitConsoleCommand|fetch\(/);
});

test("deep links select the board view and keep status filters", () => {
  assert.equal(load("#tasks/board").taskRouteView(), "board");
  assert.deepEqual([...load("#tasks/board").route()], ["tasks", "all"]);
  assert.deepEqual([...load("#tasks/board/review").route()], ["tasks", "review"]);
  assert.equal(load("#tasks/board/review").taskRouteView(), "board");
  assert.deepEqual([...load("#tasks/ready").route()], ["tasks", "ready"]);
  assert.equal(load("#tasks/ready").taskRouteView(), "");
  assert.equal(load("#tasks/graph").taskRouteView(), "graph");
  assert.equal(load("#tasks").taskRouteView(), "");
  assert.equal(load("#overview/board").taskRouteView(), "");
});

test("the dashboard loads the board, keeps List and Dependencies, and the overview links to the board", () => {
  assert.match(markup, /<script src="\.\/board-v20\.js" defer><\/script>/);
  assert.ok(markup.indexOf("board-v20.js") < markup.indexOf("dashboard.js"));
  const command = readFileSync(path.join(dashboard, "command-center.js"), "utf8");
  assert.match(command, /\["list", "List"\], \["board", "Kanban"\], \["graph", "Dependencies"\]/);
  assert.match(workspaceSource, /pageLink\("Task board · " \+ tasks\.length, "#tasks\/board"/);
  assert.match(markup, /<option value="review">/);
});

test("overview groups queued, dispatched, paused, and review work without claiming it runs", () => {
  const state = {data: {project_id: "fixture"}};
  const {workspaceOverviewModel, workspaceClearMessage} = runInNewContext(`${workspaceSource}
    ({workspaceOverviewModel, workspaceClearMessage})`, {
    currentConsole: () => state, route: () => ["workspace"], byId: () => ({}), clearTimeout,
    writeToken: () => "", list: (value) => Array.isArray(value) ? value : []
  });
  const model = workspaceOverviewModel([
    {id: "q", status: "pending", ready: true, queue_state: "queued"},
    {id: "p", status: "pending", ready: true, queue_state: "queued", queue_paused: true},
    {id: "d", status: "pending", queue_state: "dispatched"},
    {id: "r", status: "pending", queue_state: "completed"},
    {id: "f", status: "pending", queue_state: "failed"},
    {id: "x", status: "completed", queue_state: "completed"}
  ], null);
  const group = (key) => [...model[key].map((task) => task.id)];
  assert.deepEqual(group("queued"), ["q"]);
  assert.deepEqual(group("paused"), ["p"]);
  assert.deepEqual(group("dispatched"), ["d"]);
  assert.deepEqual(group("review"), ["r"]);
  assert.deepEqual(group("needs"), ["f"]);
  assert.deepEqual(group("done"), ["x"]);
  for (const key of ["running", "ready"]) assert.equal(model[key].length, 0, key);
  const known = {sessionsKnown: true, liveSessions: 0, queued: false};
  assert.equal(workspaceClearMessage(model, known), "No open decisions recorded.");
});

test("session tags use recorded roles and keep unclassified workers distinct from planned roles", () => {
  const source = dashboardSource.slice(dashboardSource.indexOf("const sessionTypes"), dashboardSource.indexOf("function displayState"));
  const render = runInNewContext(`${source}\nappendTaskType`, {
    element: (_, label) => ({label, dataset: {}, setAttribute() {}})
  });
  const labels = [];
  const container = {append: node => labels.push(node.label)};
  render(container, {role: "build"});
  render(container, {role: "build", session_type: "test", queue_session: "t"});
  render(container, {role: "build", queue_session: "t"});
  render(container, {role: "build"}, {session_type: "orchestrator"});
  render(container, {role: "build"}, {session_type: "unknown-role"});
  render(container, {});
  assert.deepEqual(labels, ["Build", "Test", "Unclassified", "Orchestrator", "Unclassified"]);
});
