"use strict";

// Kanban board for #tasks/board. Columns are derived only from recorded state:
// the task ledger (status, ready, stale) and the optional worker queue fields
// (queue_state, queue_paused, queue_session). Nothing here moves a task: there is
// no drag, so a card can never skip the evidence the ledger requires.

const taskViews = ["list", "board", "graph"];
const taskQueueStates = ["queued", "dispatching", "dispatched", "completed", "failed"];
const taskBoardColumns = [
  {id: "backlog", title: "Backlog / Waiting", empty: "Nothing waiting."},
  {id: "ready", title: "Ready", empty: "Nothing ready."},
  {id: "progress", title: "In progress", empty: "Nothing in progress."},
  {id: "review", title: "Review", empty: "Nothing to review."},
  {id: "done", title: "Done", empty: "Nothing done yet."}
];

function taskQueueState(task) {
  return taskQueueStates.includes(task?.queue_state) ? task.queue_state : "";
}

// Where a task sits and how to describe it honestly. "Queued" is not started and
// "paused" is not running; only a completed ledger entry is Done.
function taskBoardState(task) {
  const status = taskStatus(task);
  const queue = taskQueueState(task);
  const paused = task.queue_paused === true;
  if (status === "completed") return {column: "done", key: "completed", label: "Done", note: "Completed in the task ledger."};
  if (queue === "completed") {
    return {column: "review", key: "review", label: "Needs review",
      note: "The worker finished, but the ledger has no completed entry yet. Review the result and record evidence."};
  }
  if (queue === "failed") return {column: "review", key: "failed", label: "Failed", note: "The worker run failed. Review before retrying."};
  if (paused && (queue === "queued" || queue === "dispatching")) {
    return {column: status === "blocked" ? "backlog" : "ready", key: "paused", label: "Queue paused",
      note: "Queued but not started. Nothing runs until the queue is resumed."};
  }
  if (queue === "dispatching") {
    return {column: "progress", key: "dispatching", label: "Dispatching", note: "Being handed to a worker. Not confirmed running."};
  }
  if (queue === "dispatched") {
    return {column: "progress", key: paused ? "paused" : "dispatched", label: paused ? "Dispatched · paused" : "Dispatched",
      note: paused ? "Handed to a worker session. The queue is paused, so nothing new starts."
        : "Handed to a worker session. Progress is not confirmed here."};
  }
  if (status === "assigned" || status === "stale") {
    return {column: "progress", key: status, label: status === "stale" ? "Stale heartbeat" : "Assigned",
      note: status === "stale" ? "Assigned, but the heartbeat is stale." : "Assigned. Not confirmed running."};
  }
  if (queue === "queued") {
    return {column: status === "blocked" ? "backlog" : "ready", key: "queued", label: "Queued", note: "Queued for a worker. Not started."};
  }
  if (status === "ready") return {column: "ready", key: "ready", label: "Ready", note: "Ready to start. No worker has started it."};
  if (status === "blocked") return {column: "backlog", key: "blocked", label: "Waiting", note: "Waiting on prerequisites."};
  return {column: "backlog", key: "pending", label: "Backlog", note: "Not ready to start."};
}

function taskBoardText(task) {
  return [task.id, task.title, task.agent, task.milestone, task.role, task.session_type, task.queue_session, task.queue_provider, task.queue_model]
    .map((value) => value == null ? "" : String(value).toLowerCase()).join("\n");
}

// Shared by the list and the board so both honor the same search and status filter.
function taskBoardMatches(task, search, filter) {
  if (search && !taskBoardText(task).includes(search)) return false;
  if (!filter || filter === "all") return true;
  const state = taskBoardState(task);
  return taskStatus(task) === filter || task.status === filter || state.key === filter || state.column === filter;
}

function taskBoardModel(tasks, search = "", filter = "all") {
  const index = new Map(tasks.map((task) => [task.id, task]));
  const columns = taskBoardColumns.map((column) => ({...column, items: [], total: 0}));
  const byColumn = new Map(columns.map((column) => [column.id, column]));
  for (const task of tasks) {
    const state = taskBoardState(task);
    const column = byColumn.get(state.column);
    column.total += 1;
    if (!taskBoardMatches(task, search, filter)) continue;
    column.items.push({task, state, prerequisites: taskBoardPrerequisites(task, index)});
  }
  return {columns, total: tasks.length, shown: columns.reduce((sum, column) => sum + column.items.length, 0)};
}

function taskBoardPrerequisites(task, index) {
  return (Array.isArray(task.dependencies) ? task.dependencies : []).map((id) => {
    const found = index.get(id);
    return {id, title: found?.title || id, done: found ? taskStatus(found) === "completed" : false, known: Boolean(found)};
  });
}

function taskBoardCard(item) {
  const {task, state, prerequisites} = item;
  const card = element("article", null, `board-card board-card-${state.key}`);
  const head = element("div", null, "board-card-head");
  head.append(element("h3", task.title || task.id), badge(state.key, state.label));
  card.append(head);
  if (task.title && task.title !== task.id) card.append(element("p", task.id, "subtle board-id"));
  card.append(element("p", state.note, "subtle board-note"));
  const meta = [["Milestone", task.milestone], [task.queue_session ? "Worker session" : "Agent", task.queue_session || task.agent],
    ["Provider", task.queue_provider], ["Selected model", task.queue_model]]
    .filter(([, value]) => value);
  const chips = element("p", null, "board-meta");
  appendTaskType(chips, task);
  if (meta.length || chips.childElementCount) {
    for (const [name, value] of meta) chips.append(element("span", `${name}: ${value}`, "board-chip"));
    card.append(chips);
  }
  if (prerequisites.length) {
    const open = prerequisites.filter((req) => !req.done);
    const line = open.length
      ? `Waiting for ${open.map((req) => req.known ? req.title : `${req.title} (no record)`).join(", ")}`
      : `Prerequisites done: ${prerequisites.map((req) => req.title).join(", ")}`;
    card.append(element("p", line, "subtle board-prerequisites"));
  }
  if (task.acceptance) {
    const details = element("details", null, "board-acceptance");
    details.append(element("summary", "Acceptance"), element("p", String(task.acceptance)));
    card.append(details);
  }
  const actions = element("div", null, "board-actions");
  if (task.planId) actions.append(pageLink("View plan", "#orchestrator", "secondary-link"));
  else {
    const open = element("button", "Task details", "link-button");
    open.type = "button";
    open.setAttribute("aria-label", `Task details: ${task.title || task.id}`);
    open.addEventListener("click", () => openDetail("task", task.id, open));
    actions.append(open);
  }
  if (task.queue_session) actions.append(pageLink("Open session", `#sessions/${encodeURIComponent(task.queue_session)}`, "secondary-link"));
  if (state.column === "review") actions.append(pageLink("Open review", "#review", "secondary-link"));
  card.append(actions);
  return card;
}

function taskBoardView(tasks, search = "", filter = "all") {
  const model = taskBoardModel(tasks, search, filter);
  const board = element("div", null, "task-kanban");
  board.setAttribute("role", "group");
  board.setAttribute("aria-label", "Task board");
  for (const column of model.columns) {
    const lane = element("section", null, `board-column board-column-${column.id}`);
    lane.setAttribute("aria-label", `${column.title}, ${column.items.length} tasks`);
    const head = element("h2", column.title);
    head.append(element("span", column.items.length === column.total ? String(column.total) : `${column.items.length} of ${column.total}`, "board-count"));
    lane.append(head);
    if (!column.items.length) lane.append(element("p", column.total ? "No tasks match these filters." : column.empty, "subtle"));
    for (const item of column.items) lane.append(taskBoardCard(item));
    board.append(lane);
  }
  const wrap = element("div", null, "board-wrap");
  wrap.append(board, element("p", "Cards move only when recorded state changes. A finished worker run stays in Review until the ledger records completion.", "subtle board-footnote"));
  return wrap;
}
