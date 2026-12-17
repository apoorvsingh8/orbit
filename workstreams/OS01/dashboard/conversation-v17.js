"use strict";

const v17Clients = new WeakMap();
let v17Connection = null;

function v17Client(state) {
  if (!v17Clients.has(state)) {
    v17Clients.set(state, {cursor: "", connection: "idle", events: [], active: "", details: new Map(), runEvents: new Map(),
      loading: false, error: "", revision: 0, draft: "", repo: "", filters: {}});
  }
  return v17Clients.get(state);
}

function v17Items(state, key) {
  const view = consoleSection(state, key);
  return {available: Boolean(view) && view.available !== false, ...view, items: list(view?.items)};
}

function v17Label(value) {
  if (typeof value !== "string") return "";
  const label = value.replace(/[_-]+/g, " ");
  return label ? label[0].toUpperCase() + label.slice(1) : "";
}

function v17EventUrl(project, cursor) {
  const params = new URLSearchParams();
  if (project) params.set("project", project);
  if (cursor) params.set("after", cursor);
  const query = params.toString();
  return query ? `/api/events?${query}` : "/api/events";
}

function parseV17Event(type, raw, project) {
  if (!["ready", "update", "reset"].includes(type)) return null;
  let body;
  try { body = JSON.parse(raw); } catch { return null; }
  if (!body || body.schema_version !== 1 || body.project_id !== project
      || typeof body.cursor !== "string" || !body.cursor || body.cursor.length > 80) return null;
  if (type !== "update") return {cursor: body.cursor};
  if (typeof body.action !== "string" || !/^[a-z][a-z0-9_.-]{1,120}$/.test(body.action)) return null;
  return {cursor: body.cursor, action: body.action,
    state: typeof body.state === "string" ? body.state.slice(0, 40) : "",
    status: typeof body.status === "number" ? body.status : undefined};
}

function disconnectV17Events() {
  if (!v17Connection) return;
  v17Connection.source.close();
  clearTimeout(v17Connection.timer);
  v17Client(v17Connection.state).connection = "idle";
  v17Connection = null;
}

function connectV17Events(state) {
  if (typeof EventSource !== "function") return;
  const supported = ["workspace", "orchestrator", "sessions", "repository", "portfolio"].some((key) => v17Items(state, key).available);
  if (!supported || !state.data?.project_id) return;
  if (v17Connection?.state === state) return;
  disconnectV17Events();
  const client = v17Client(state);
  const projectId = state.data.project_id;
  const connection = {state, source: new EventSource(v17EventUrl(state.scope, client.cursor)), timer: null, ready: false};
  v17Connection = connection;
  const active = () => connection === v17Connection && state === currentConsole();
  client.connection = "connecting";

  const refreshChanged = () => {
    clearTimeout(connection.timer);
    connection.timer = setTimeout(() => {
      if (!active()) return;
      refreshConsole();
      if (typeof refreshWorkspaceThreads === "function") refreshWorkspaceThreads(state);
      if (route()[0] === "orchestrator" && client.active) loadV17Conversation(state, client.active);
    }, 120);
  };

  for (const type of ["ready", "update", "reset"]) {
    connection.source.addEventListener(type, (event) => {
      if (!active()) return;
      const row = parseV17Event(type, event.data, projectId);
      if (!row) return;
      client.connection = "live";
      connection.ready = true;
      client.cursor = row.cursor;
      if (type === "reset") {
        client.events = [];
        clearEvidenceViews(state);
      }
      if (type === "update" && evidenceMutation(row.action)) clearEvidenceViews(state);
      if (type === "update" && !client.events.some((item) => item.cursor === row.cursor)) {
        client.events.unshift({...row, observed: new Date().toISOString()});
        if (client.events.length > 40) client.events.pop();
      }
      updateV17View(state);
      refreshChanged();
    });
  }
  connection.source.addEventListener("open", () => {
    if (!active() || !client.cursor) return;
    client.connection = "live";
    updateV17View(state);
    refreshChanged();
  });
  connection.source.addEventListener("error", () => {
    if (!active() || client.connection === "reconnecting") return;
    client.connection = "reconnecting";
    updateV17View(state);
  });
}

function v17ViewRevision(state, page) {
  if (!["agents", "sessions", "activity", "tasks", "inbox"].includes(page)) return null;
  return v17Client(state).revision;
}

function updateV17View(state) {
  if (state !== currentConsole()) return;
  v17Client(state).revision += 1;
  renderCommandCenter(route()[0]);
}

async function readV17Action(state, action, args) {
  const token = writeToken(state);
  if (!token || state !== currentConsole()) return null;
  const id = crypto.randomUUID();
  const projectId = state.data.project_id;
  const payload = state.scope ? {...args, _project: state.scope} : args;
  const response = await fetch("/api/commands", {
    method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(8000),
    headers: {"Content-Type": "application/json", "X-Project-OS-CSRF": token},
    body: JSON.stringify({action, request_id: id, payload})
  });
  const data = await response.json();
  if (!response.ok || data.ok !== true) throw new Error("The record could not be loaded.");
  if (data.action !== action || data.request_id !== id || data.project_id !== projectId) {
    throw new Error("The response does not match this project and request.");
  }
  return data.result;
}

function conversationIdentity(row) {
  return typeof row?.id === "string" ? row.id : "";
}

async function loadV17Conversation(state, id) {
  const client = v17Client(state);
  if (!id || client.loading || !writeToken(state)) return;
  client.loading = true;
  try {
    const current = client.runEvents.get(id);
    const [details, events] = await Promise.allSettled([
      readV17Action(state, "orchestrator.show", {id, conversation: true}),
      readV17Action(state, "orchestrator.events", {id, limit: 80, ...(current?.cursor ? {after: current.cursor} : {})})
    ]);
    if (details.status === "rejected") throw details.reason;
    if (details.value) {
      client.details.set(id, details.value);
      client.error = "";
    }
    if (events.status === "fulfilled" && events.value) {
      client.runEvents.set(id, {...events.value, items: [...list(current?.items), ...list(events.value.items)].slice(-120)});
    }
  } catch (error) {
    client.error = error.message;
  } finally {
    client.loading = false;
    updateV17View(state);
  }
}

function v17Messages(row) {
  return list(row?.messages || row?.conversation?.messages);
}

function visibleV17Runs(state) {
  const model = v17Items(state, "orchestrator");
  const rows = new Map(model.items.filter(conversationIdentity).map((row) => [row.id, row]));
  const saved = state.history.filter(({action}) => ["orchestrator.plan", "orchestrator.show"].includes(action));
  for (const {result} of saved) {
    const row = result?.run || result?.plan || result;
    if (conversationIdentity(row) && !rows.has(row.id)) rows.set(row.id, row);
  }
  return [...rows.values()];
}

function v17LinkedConversation() {
  const match = /^#orchestrator\/([^/]+)$/.exec(location.hash);
  if (!match) return "";
  try { return decodeURIComponent(match[1]); } catch { return ""; }
}

function v17Repositories(state) {
  const catalog = v17Items(state, "repository");
  if (list(catalog.repositories).length) return catalog.repositories;
  const inspected = recentCommand(state, "repository.inspect");
  return inspected?.repository_id ? [{id: inspected.repository_id, label: inspected.target || "Workspace repository"}] : [];
}

function v17ConversationIsWritable(state) {
  return Boolean(writeToken(state) && !state.hold && !state.retry && !state.pending);
}

function renderV17Conversation(state, page) {
  const mount = byId("conversation-v17");
  const model = v17Items(state, "orchestrator");
  mount.hidden = page !== "orchestrator" || !model.available;
  if (mount.hidden) return;
  const client = v17Client(state);
  const runs = visibleV17Runs(state);
  if (client.active && !runs.some(({id}) => id === client.active)) client.active = "";
  const requested = v17LinkedConversation();
  if (requested === "new") client.active = "";
  if (requested !== "new" && requested && requested !== client.active && runs.some(({id}) => id === requested)) {
    client.active = requested;
    queueMicrotask(() => loadV17Conversation(state, requested));
  }
  const chosen = runs.find(({id}) => id === client.active);
  const detail = client.details.get(client.active);
  const active = chosen && (Date.parse(chosen.updated_at) > Date.parse(detail?.updated_at)
    ? {...detail, ...chosen} : {...chosen, ...detail});
  if (active && !active.approval && !v17Approved(active)) {
    const approval = list(client.runEvents.get(active.id)?.items).findLast((row) => row.kind === "authorized");
    if (approval && Date.parse(approval.expires) > Date.now()) active.approval = {digest: approval.digest, expires: approval.expires};
  }
  const repositories = v17Repositories(state);

  if (!mount.parts || mount.parts.state !== state) {
    const shell = element("div", null, "v17-conversation");
    const sidebar = element("aside", null, "v17-thread-sidebar");
    sidebar.setAttribute("aria-label", "Project conversations");
    const main = element("div", null, "v17-thread-main");
    const header = element("div", null, "v17-thread-heading");
    const log = element("div", null, "v17-message-log");
    log.setAttribute("role", "log");
    log.setAttribute("aria-label", "Conversation messages");
    log.setAttribute("aria-live", "polite");
    log.tabIndex = 0;
    const actions = element("div", null, "v17-thread-actions");
    const composer = element("div", null, "v17-compose");
    main.append(header, log, actions, composer);
    shell.append(sidebar, main);
    mount.replaceChildren(shell);
    mount.parts = {state, sidebar, header, log, actions, composer};
  }
  const {sidebar, header, log, actions, composer} = mount.parts;
  const threadLinkKey = JSON.stringify([client.active, runs.map(({id, title, custom_title, status, goal}) => [id, custom_title, title, status, goal])]);
  if (sidebar.key !== threadLinkKey) {
    sidebar.key = threadLinkKey;
    sidebar.replaceChildren(element("h2", "Conversations"));
    const add = element("button", "New conversation");
    add.type = "button";
    add.className = "v17-new-thread";
    add.disabled = !client.active;
    add.addEventListener("click", () => selectV17Conversation(state, "", true));
    sidebar.append(add);
    for (const row of runs) {
      const button = element("button", v17GoalLabel(row), "v17-thread-link");
      button.type = "button";
      button.setAttribute("aria-pressed", String(row.id === client.active));
      button.addEventListener("click", () => selectV17Conversation(state, row.id));
      sidebar.append(button);
    }
    if (!runs.length) sidebar.append(element("p", "Your conversations will appear here.", "subtle"));
  }

  const feedLabels = {live: "Live updates", connecting: "Connecting…", reconnecting: "Reconnecting · using saved state", idle: "Saved state"};
  const title = active ? v17GoalLabel(active) :"Start with your goal";
  const headingKey = JSON.stringify([title, client.connection, active?.status]);
  if (header.key !== headingKey) {
    header.key = headingKey;
    const group = element("div", null, "v17-thread-title");
    const heading = element("h2", title);
    heading.tabIndex = -1;
    group.append(heading);
    if (active?.status) group.append(badge(active.status, v17Label(active.status)));
    const live = element("span", feedLabels[client.connection] || "Saved state", `v17-feed-state ${client.connection}`);
    live.setAttribute("role", "status");
    header.replaceChildren(group, live);
  }
  const messages = v17Messages(active);
  const goalFromRun = active?.goal && !messages.some((item) => ["user", "operator"].includes(item.author || item.role));
  const messageKey = JSON.stringify([client.active, goalFromRun, active?.goal, messages]);
  if (log.key !== messageKey) {
    const nearEnd = log.scrollHeight - log.clientHeight - log.scrollTop < 110;
    const changedThread = log.thread !== client.active;
    log.thread = client.active;
    log.key = messageKey;
    const parts = [];
    if (goalFromRun) parts.push(renderV17Message({role: "user", text: active.goal, at: active.created_at}));
    for (const message of messages) {
      const bubble = renderV17Message(message);
      if (bubble) parts.push(bubble);
    }
    if (!parts.length) {
      const line = active ? "Saved conversation messages appear here." : "Describe the outcome you want to review.";
      parts.push(element("p", line, "v17-empty-message subtle"));
    }
    log.replaceChildren(...parts);
    if (changedThread || nearEnd) log.scrollTop = log.scrollHeight;
  }

  const actionKey = JSON.stringify([active, client.runEvents.get(active?.id)?.cursor, state.revision, state.pending?.request_id, client.error, Boolean(writeToken(state)), state.hold?.request_id, state.retry?.request_id]);
  const editingAction = actions.contains(document.activeElement) && document.activeElement?.matches("input, textarea, select");
  if (actions.key !== actionKey && (!editingAction || state.pending)) {
    actions.key = actionKey;
    actions.replaceChildren(...(active ? renderV17RunControls(state, active) : []));
    if (client.error) {
      const error = element("p", client.error, "notice");
      error.setAttribute("role", "status");
      actions.append(error);
    }
  }

  renderV17Composer(state, client, active, repositories, composer);
}

function selectV17Conversation(state, id, focusComposer = false) {
  const client = v17Client(state);
  client.active = id;
  history.replaceState(null, "", id ? `#orchestrator/${encodeURIComponent(id)}` : "#orchestrator");
  client.error = "";
  client.draft = "";
  updateV17View(state);
  const mount = byId("conversation-v17");
  if (focusComposer) mount.querySelector("textarea, select")?.focus();
  else mount.querySelector(".v17-thread-title h2")?.focus({preventScroll: true});
  if (id) loadV17Conversation(state, id);
}

function renderV17Message(row) {
  const message = typeof row?.text === "string" ? row.text : typeof row?.content === "string" ? row.content : null;
  if (!message) return null;
  const roles = {user: "You", assistant: "Orchestrator", controller: "Orchestrator", system: "Orbit", worker: "Worker", operator: "You"};
  const author = row.author || row.role;
  const role = Object.hasOwn(roles, author) ? author : "system";
  const bubble = element("article", null, `v17-message v17-message-${role}`);
  const heading = element("div", null, "v17-message-heading");
  heading.append(element("strong", roles[role]));
  if (row.at || row.created_at) heading.append(element("span", at(row.at || row.created_at), "subtle"));
  bubble.append(heading, element("p", message));
  return bubble;
}

function renderV17Composer(state, client, active, repositories, panel) {
  const canWrite = v17ConversationIsWritable(state);
  const options = repositories.filter((item) => typeof item.id === "string");
  const composerKey = JSON.stringify([client.active, canWrite, options.map(({id, label, name}) => [id, label, name]),
    active?.status, list(active?.questions), recentCommand(state, "repository.inspect")?.base,
    lastV17Suggestion(state, active?.id), Boolean(state.pending)]);
  if (panel.key === composerKey) return;
  panel.key = composerKey;
  panel.replaceChildren();
  if (active) {
    const input = conversationInput(state, active);
    if (input) panel.append(input);
    return;
  }

  if (!options.length) {
    panel.append(element("p", "Inspect the selected workspace repository to open the conversation.", "subtle"),
      consoleAction("Inspect workspace repository", "repository.inspect", {}, {primary: true}),
      pageLink("Open repository review", "#review"));
    return;
  }
  const form = element("form", null, "v17-compose-form");
  const repo = element("select");
  repo.required = true;
  const repoLabel = element("label", "Workspace repository");
  const placeholder = element("option", "Select a repository");
  placeholder.value = "";
  repo.append(placeholder);
  for (const item of options) {
    const option = element("option", item.label || item.name || item.id);
    option.value = item.id;
    repo.append(option);
  }
  repo.value = options.some(({id}) => id === client.repo) ? client.repo : "";
  if (options.length === 1 && !repo.value) repo.value = options[0].id;
  repo.disabled = !canWrite;
  repo.addEventListener("change", () => { client.repo = repo.value; });
  repoLabel.append(repo);
  const label = element("label", "Your goal");
  const field = element("textarea");
  field.rows = 3;
  field.required = true;
  field.maxLength = 6000;
  field.placeholder = "One or two sentences: what should be done?";
  field.value = client.draft;
  field.disabled = !canWrite;
  field.addEventListener("input", () => { client.draft = field.value; });
  label.append(field);
  const submit = element("button", "Start goal", "primary-button");
  submit.disabled = !canWrite;
  field.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && (event.ctrlKey || event.metaKey) && !event.isComposing) {
      event.preventDefault();
      form.requestSubmit();
    }
  });
  const titleLabel = element("label", "Short title (optional)");
  const titleField = element("input");
  titleField.type = "text";
  titleField.maxLength = 80;
  titleField.placeholder = "Shown instead of the run ID";
  titleField.value = client.titleDraft || "";
  titleField.disabled = !canWrite;
  titleField.addEventListener("input", () => { client.titleDraft = titleField.value; });
  titleLabel.append(titleField);
  form.append(repoLabel, titleLabel, label, submit);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const goal = field.value.trim();
    if (!goal || !repo.value || !v17ConversationIsWritable(state) || state !== currentConsole()) return;
    // Single printable line of at most 80 characters, matching the server rule; omitted when blank.
    const title = v17SafeTitle(titleField.value);
    const reply = await submitConsoleCommand("orchestrator.plan", {goal, repository_id: repo.value, ...(title ? {title} : {})});
    const saved = reply?.run || reply?.plan || reply;
    const id = conversationIdentity(saved);
    if (id && state === currentConsole()) {
      client.titleDraft = "";
      client.details.set(id, saved);
      selectV17Conversation(state, id);
    }
  });
  if (!canWrite && !writeToken(state)) panel.append(element("p", "Open the installed dashboard to submit a goal.", "subtle"));
  panel.append(form);
}

function v17SafeTitle(value) {
  return String(value ?? "").replace(/[^\P{C}]/gu, " ").replace(/\s+/g, " ").trim().slice(0, 80).trim();
}

// Readable label for a goal/run. Explicit titles win; generated ids and missing titles
// fall back to "Goal · <local date>" (or a short id suffix). Never reads goal text or messages.
function v17GoalLabel(row) {
  const ids = [row?.id, row?.source_id].filter((v) => typeof v === "string" && v);
  const clean = (value) => v17SafeTitle(value);
  const generated = (value) => !value || ids.includes(value) || /^(?:(?:run|goal|orchestrator)[\s_:-]+)+(?=[0-9a-f]*\d)[0-9a-f]{6,}$/i.test(value) || /^[0-9a-f]{12,}$/i.test(value);
  for (const candidate of [row?.custom_title, row?.title]) {
    const text = clean(candidate);
    if (text && !generated(text)) return text;
  }
  for (const stamp of [row?.created_at, row?.created, row?.started_at, row?.updated_at, row?.at]) {
    const time = typeof stamp === "string" || typeof stamp === "number" ? new Date(stamp).getTime() : NaN;
    if (Number.isFinite(time) && time > 0) {
      try {
        return `Goal · ${new Date(time).toLocaleString([], {month: "short", day: "numeric", hour: "numeric", minute: "2-digit"})}`;
      } catch { /* fall through to id suffix */ }
    }
  }
  const tail = String(ids[0] || "").replace(/[^0-9a-z]/gi, "").slice(-4);
  return tail ? `Goal · ${tail}` : "Goal";
}

// list_runs exposes a flat approval_expires; run detail carries approval.expires.
function v17ApprovalExpiry(run) {
  return run?.approval?.expires || run?.approval_expires || "";
}

function v17Approved(run) {
  return Date.parse(v17ApprovalExpiry(run)) > Date.now();
}

function conversationInput(state, run) {
  const question = list(run.questions).find((row) => row.status === "open" || (row.answer == null && row.status !== "answered"));
  if (!question || typeof question.id !== "string") return null;
  const group = element("div", null, "console-rows");
  group.append(consoleForm(state, "orchestrator.answer", "Send answer", [
    {id: "answer", label: question.text || question.question || "Answer the open question", maxLength: 4000, multiline: true}
  ], ({answer}) => ({id: run.id, question_id: question.id, answer})));
  if (!run.approval && !run.approval_digest) group.append(disclosed("Specify repository scope and routes", renderV17Policy(state, run, question)));
  return group;
}

function renderV17RunControls(state, run) {
  const cards = [];
  const summary = consoleCard("Workflow");
  summary.append(consoleFields(run, [["repository_id", "Repository"], ["phase", "Phase"], ["revision", "Revision"], ["repair_count", "Repair attempts"]]));
  if (v17ApprovalExpiry(run)) summary.append(element("p", `Workflow authority ${v17Approved(run) ? "expires" : "expired"} ${at(v17ApprovalExpiry(run))}.`, "subtle"));
  summary.append(element("p", "To change this goal or queue more work, send your coding agent a message in chat.", "subtle"));
  if (run.attention) summary.append(renderV17Decision(state, run));
  const continuityStatus = typeof renderContinuityStatus === "function" ? renderContinuityStatus(run) : null;
  if (continuityStatus) summary.append(continuityStatus);
  if (run.policy && run.approval_digest) summary.append(renderV17PolicyReview(state, run));
  if (["clarifying", "held", "awaiting_review", "paused"].includes(run.status)
      && !run.operation && run.replan_available !== false) {
    summary.append(disclosed("Revise the workflow", consoleForm(state, "orchestrator.replan", "Start a new revision", [
      {id: "instruction", label: "What should change in the next revision?", maxLength: 4000, multiline: true}
    ], ({instruction}) => ({id: run.id, instruction}))));
  }
  if (list(run.requirements).length) summary.append(disclosed("Reviewed requirements",
    consoleRows(run.requirements, "", (requirement) => element("p", requirement))));
  cards.push(summary);
  const controls = renderV17RunActions(state, run);
  if (controls.childElementCount) cards.push(controls);
  if (list(run.tasks).length) cards.push(renderV17Team(run));
  const timeline = v17Client(state).runEvents.get(run.id);
  if (list(timeline?.items).length) {
    const activity = consoleCard("Workflow timeline");
    activity.append(consoleRows(timeline.items.slice(-10).reverse(), "", (row) => consoleRecord(
      v17Label(row.kind), [v17Label(row.phase), v17Label(row.reason), at(row.at)].filter(Boolean).join(" · "))));
    if (timeline.has_more) {
      const more = element("button", "Read more workflow events");
      more.type = "button";
      more.addEventListener("click", () => loadV17Conversation(state, run.id));
      activity.append(more);
    }
    cards.push(disclosed("Workflow activity", activity));
  }
  if (list(run.receipts).length) {
    const card = consoleCard("Recorded evidence");
    card.append(consoleRows(run.receipts, "", (receipt) => consoleRecord(
      v17Label(receipt.type || receipt.kind || receipt.action || "Receipt"),
      [receipt.id || receipt.run_id, receipt.sha256 || receipt.digest].filter(Boolean).join(" · "),
      v17Label(receipt.status || receipt.outcome))));
    cards.push(card);
  }
  return cards;
}

function renderV17Decision(state, run) {
  const attention = run.attention;
  const card = consoleCard("Needs review", attention.message || attention.text);
  card.append(consoleFields(attention, [["kind", "Decision"], ["reason", "Reason"], ["id", "Decision ID"], ["digest", "Review digest"]]));
  const scope = attention.scope;
  if (scope && typeof scope === "object") card.append(consoleFields(scope, [
    ["provider", "Provider"], ["worker", "Worker"], ["model", "Model"], ["tool", "Tool"],
    ["target", "Target"], ["effect", "Effect"], ["digest", "Scope digest"]
  ]));
  if (attention.estimate) card.append(v17BudgetFields(attention.estimate));
  if (run.status === "awaiting_review" && attention.digest) {
    const approved = v17Approved(run) ? v17ApprovalExpiry(run) : "";
    card.append(pageLink("Inspect repository diff and independent checks", "#review"),
      consoleForm(state, "orchestrator.release", "Authorize verified release", [
        {id: "reviewer", label: "Independent reviewer ID", maxLength: 80},
        ...(approved ? [] : [{id: "expires", label: "Release authority expiry (UTC ISO)", maxLength: 40}])
      ], ({reviewer, expires}) => ({id: run.id, digest: attention.digest, reviewer, expires: approved || expires})));
  }
  return card;
}

function renderV17RunActions(state, run) {
  const controls = element("div", null, "console-actions");
  const allowed = [];
  if (run.status === "ready" && v17Approved(run)) allowed.push("tick", "pause");
  if (run.status === "awaiting_review") allowed.push("pause");
  if (run.status === "paused") allowed.push("resume");
  if (run.operation && ["held", "uncertain"].includes(run.status)) allowed.push("reconcile");
  if (["clarifying", "ready", "awaiting_review", "paused", "held", "uncertain"].includes(run.status)) allowed.push("cancel");
  const labels = {pause: "Pause", resume: "Resume", cancel: "Cancel goal",
    start: "Start reviewed workflow", reconcile: "Reconcile recorded state"};
  for (const operation of Object.keys(labels)) {
    if (!allowed.includes(operation)) continue;
    const action = consoleAction(labels[operation], `orchestrator.${operation}`, {id: run.id}, {primary: ["resume", "start"].includes(operation)});
    controls.append(operation === "cancel" ? disclosed("Cancellation", action) : action);
  }
  if (allowed.includes("tick")) {
    const manual = element("div", null, "console-rows");
    manual.append(element("p", "Optional manual step, only needed when automatic progress is off. It runs once when you choose it.", "subtle"),
      consoleAction("Advance one step", "orchestrator.tick", {id: run.id}, {}),
      consoleAction("Advance up to 6 steps", "orchestrator.tick", {id: run.id, steps: 6}, {}));
    controls.append(disclosed("Advanced: manual stepping", manual));
  }
  return controls;
}

function renderV17Team(run) {
  const card = consoleCard("Delegated work");
  const tasks = list(run.tasks);
  card.append(consoleRows(tasks, "The planner has yet to record tasks.", (task) => {
    const row = consoleRecord(task.title || task.id, [v17Label(task.role), task.worker].filter(Boolean).join(" · "), v17Label(task.status));
    const deps = list(task.dependencies);
    const scope = list(task.scope);
    row.firstElementChild.append(element("p", deps.length ? `Needs ${deps.join(", ")}` : "No prerequisites", "subtle"));
    if (scope.length) row.firstElementChild.append(element("p", `Files · ${scope.join(", ")}`, "subtle"));
    if (task.reason || task.selection_reason) row.firstElementChild.append(element("p", task.reason || task.selection_reason, "subtle"));
    return row;
  }));
  return card;
}

function v17BudgetFields(estimate) {
  return consoleFields(estimate, [["cost_microusd", "Cost (µUSD)"], ["tokens", "Token estimate"],
    ["wall_seconds", "Wall time (seconds)"], ["slots", "Worker slots"]]);
}

function renderV17Timeline(state) {
  const client = v17Client(state);
  const card = consoleCard("Live activity");
  card.append(consoleRows(client.events, "No new commands observed in this view.", (row) => consoleRecord(
    v17Label(row.action.replaceAll(".", " · ")), `Seen ${at(row.observed)}`, v17Label(row.state))));
  return card;
}

const v17SessionProviders = [["codex-subscription", "Codex"], ["claude-subscription", "Claude Code"]];

function renderV17Sessions(state, page) {
  const sessions = v17Items(state, "sessions");
  const runs = visibleV17Runs(state);
  if (page === "tasks") return runs.filter((run) => list(run.tasks).length).map(renderV17Team);
  if (page === "inbox") {
    const rows = runs.filter((run) => run.attention || list(run.questions).some((q) => q.status === "open"));
    if (!rows.length) return [];
    const panel = consoleCard("Workflow decisions");
    panel.append(consoleRows(rows, "", (row) => {
      const card = consoleRecord(row.title || row.id, row.attention?.message || list(row.questions).find((q) => q.status === "open")?.text, v17Label(row.status));
      card.append(pageLink("Open conversation", `#orchestrator/${encodeURIComponent(row.id)}`));
      return card;
    }));
    return [panel];
  }
  if (page === "activity") return [renderV17Timeline(state)];
  if (page === "agents") {
    if (!sessions.available) return [];
    const card = consoleCard("Session activity");
    card.append(pageLink("Open Sessions", "#sessions"),
      consoleRows(sessions.items, "No project sessions recorded.", (row) => {
        const entry = consoleRecord(row.id, [v17Label(row.provider), row.worker].filter(Boolean).join(" · "), v17Label(row.status));
        entry.append(sessionTypeBadge(row.session_type));
        return entry;
      }));
    return [card];
  }
  const work = consoleCard("Project work");
  const tasks = list(snapshot?.tasks);
  const byTask = new Map(sessions.items.filter(row => row.task_id).map(row => [row.task_id, row]));
  const taskRows = consoleRows(tasks, "No tasks recorded yet.", task => {
    const row = element("div", null, "console-record");
    const worker = byTask.get(task.id);
    row.append(taskButton(task), badge(taskStatus(task)));
    appendTaskType(row, task, worker);
    if (worker) row.append(pageLink("View worker", "#sessions/" + encodeURIComponent(worker.id), "secondary-link"));
    else if (task.agent) row.append(element("span", task.agent, "subtle"));
    const evidence = list(task.evidence).length;
    if (evidence) row.append(badge("current", evidence + (evidence === 1 ? " artifact" : " artifacts")));
    return row;
  });
  work.append(taskRows);
  for (const run of runs) {
    const row = consoleRecord(run.title || run.id, "Workflow", v17Label(run.status));
    row.append(pageLink("View workflow", "#orchestrator/" + encodeURIComponent(run.id), "secondary-link"));
    work.append(row);
  }
  if (!sessions.available) return [consoleCard("Sessions unavailable"), work];

  const card = consoleCard("Project sessions");
  const target = consoleRoutePart(1);
  const entries = target ? sessions.items.filter(({id}) => id === target) :
    [...sessions.items].sort((a, b) => String(b.updated_at).localeCompare(String(a.updated_at)));
  const client = v17Client(state);
  const results = element("div", null, "session-results");
  const renderEntries = () => {
    const filter = !target && client.sessionType;
    const visible = filter ? entries.filter(({session_type}) =>
      (sessionTypes.has(session_type) ? session_type : "unknown") === filter) : entries;
    const empty = target ? "This session is unavailable in this workspace."
      : filter ? "No sessions match this type." : "No sessions recorded in this workspace.";
    results.replaceChildren(consoleRows(visible, empty, (row) => renderV17SessionRow(state, row)));
  };
  if (target) {
    const all = pageLink("All sessions", "#sessions");
    all.addEventListener("click", () => { client.sessionType = ""; });
    card.append(all);
  } else if (entries.length || client.sessionType) {
    const label = element("label", "Session type", "session-filter");
    const select = element("select");
    for (const [value, name] of [["", "All types"], ...sessionTypes, ["unknown", "Unclassified"]]) {
      select.append(new Option(name, value));
    }
    select.value = client.sessionType || "";
    select.addEventListener("change", () => {
      client.sessionType = select.value;
      renderEntries();
    });
    label.append(select);
    card.append(label);
  }
  renderEntries();
  card.append(results);
  card.append(disclosed("Adopt a session reference", consoleForm(state, "sessions.adopt", "Adopt reference", [
    {id: "id", label: "Project session ID", maxLength: 80},
    {id: "provider", label: "Observed provider", options: v17SessionProviders, value: "codex-subscription"},
    {id: "reference", label: "Provider session reference", maxLength: 80}
  ])));
  const draft = consoleCard("Start a managed session", "Review the turn, then obtain a grant.");
  draft.append(disclosed("Preview a new session", renderV17SessionForm(state, "start")));
  return [card, ...(!target && (tasks.length || runs.length) ? [work] : []), draft,
    ...renderV17SessionPreview(state), renderV17Timeline(state)];
}

function renderV17SessionRow(state, row) {
  const card = consoleCard();
  const header = element("div", null, "work-detail-heading");
  const latest = list(row.turns).at(-1);
  const team = row.managed && row.worker === row.id && /^team-.+-[a-f0-9]{10}$/.test(row.id);
  const task = row.task_id && list(snapshot?.tasks).find(item => item.id === row.task_id);
  const title = task?.title || (team ? row.id.slice(5, -11) : row.id);
  header.classList.add("session-heading");
  header.append(element("h2", title), sessionTypeBadge(row.session_type), badge(row.status, v17Label(row.status) || "Unknown"));
  if (!row.managed) header.append(badge("current", "Chat reference"));
  if (task) header.append(action("Task details", button => openDetail("task", task.id, button)), badge(taskStatus(task)));
  if (latest) header.append(badge(latest.status,
    latest.status === "completed" ? "Result ready" : v17Label(latest.status)));
  card.append(header, consoleFields(row, [["provider", "Provider"], ["model", "Model"], ["worker", "Worker"],
    ["source", "Source"], ["freshness", "Freshness"], ["reason", "Reason"]]));
  if (row.observed_at) card.append(element("p", `Observed ${at(row.observed_at)}`, "subtle"));
  if (list(row.capabilities).length) card.append(element("p", list(row.capabilities).map(v17Label).join(" · "), "subtle"));
  const turns = list(row.turns);
  const controls = element("div", null, "work-detail-group");
  controls.setAttribute("role", "group");
  controls.setAttribute("aria-label", "Session controls");
  if (turns.length) {
    const timeline = consoleRows(turns, "", (turn) => consoleRecord(turn.id,
      [v17Label(turn.operation), turn.run_id, turn.reason].filter(Boolean).join(" · "), v17Label(turn.status)));
    card.append(disclosed("Recorded turns", timeline));
    const candidate = turns.findLast((turn) => turn.status === "completed" && (turn.result?.sha256 || turn.result?.candidate_sha256));
    if (row.managed && candidate) controls.append(disclosed("Preview a provider handoff", renderV17SessionForm(state, "handoff", row, candidate)));
  }
  if (!row.managed) return card;
  if (row.status === "idle" && list(row.capabilities).includes("resume")) {
    controls.append(disclosed("Preview a follow-up turn", renderV17SessionForm(state, "resume", row)));
  }
  if (["idle", "running"].includes(row.status) && list(row.capabilities).some((cap) => cap.includes("steer"))) {
    controls.append(disclosed("Preview session steering", renderV17SessionForm(state, "steer", row)));
  }
  if (["idle", "running", "starting"].includes(row.status) && list(row.capabilities).includes("cancel")) {
    controls.append(disclosed("Cancel managed session", consoleAction("Request cancellation", "sessions.cancel", {id: row.id})));
  }
  if (["unconfirmed", "uncertain"].includes(row.status)) {
    controls.append(consoleAction("Reconcile session status", "sessions.recover", {id: row.id}));
  }
  if (controls.childElementCount) card.append(controls);
  return card;
}

function renderV17SessionForm(state, operation, row, source) {
  const fields = [];
  if (!row) fields.push({id: "id", label: "New session ID", maxLength: 80});
  if (source) fields.push({id: "target", label: "Handoff session ID", maxLength: 80});
  if (!row || source) {
    const providers = v17SessionProviders.filter(([id]) => id !== row?.provider);
    fields.push({id: "provider", label: "Provider", options: providers, value: providers[0]?.[0]},
      {id: "model", label: "Exact model", maxLength: 150}, {id: "worker", label: "Registered worker ID", maxLength: 80});
  }
  fields.push({id: "instruction", label: "Turn instruction", maxLength: 10000, multiline: true},
    {id: "tokens", label: "Maximum tokens", type: "number"},
    {id: "seconds", label: "Time limit (seconds)", type: "number"});
  const form = consoleForm(state, "sessions.preview", "Preview session turn", fields,
    ({tokens, seconds, ...values}) => ({
      ...values, operation, id: row?.id || values.id, turn_id: `turn-${crypto.randomUUID()}`,
      ...(source ? {source_run_id: source.run_id, candidate_sha256: source.result.sha256 || source.result.candidate_sha256} : {}),
      estimate: {cost_microusd: 0, tokens: Number(tokens), wall_seconds: Number(seconds), slots: 1}
    }));
  const limits = form.querySelectorAll('input[type="number"]');
  for (const [input, maximum] of [[limits[0], 100000], [limits[1], 120]]) {
    input.min = "1";
    input.max = String(maximum);
    input.step = "1";
  }
  return form;
}

function renderV17SessionPreview(state) {
  const selected = state.history.findLast(({action}) => action === "sessions.preview");
  if (!selected?.result?.scope) return [];
  const {scope, estimate, run_id} = selected.result;
  const {operation, ...body} = selected.payload;
  const card = consoleCard("Reviewed session turn");
  card.append(consoleFields(scope, [["provider", "Provider"], ["model", "Model"], ["worker", "Worker"], ["target", "Target"], ["digest", "Review digest"]]),
    v17BudgetFields(estimate), element("p", body.instruction));
  const grants = list(consoleSection(state, "governance")?.approvals).filter((row) =>
    sameScope(row.scope, scope) && sameScope(row.estimate, estimate));
  const granted = grants.find((row) => row.status === "approved" && Date.parse(row.expires) > Date.now());
  const pending = grants.find((row) => row.status === "pending");
  const handled = recentCommand(state, `sessions.${operation}`, ({payload}) => payload.turn_id === body.turn_id);
  if (handled) {
    card.append(consoleRecord("Recorded turn", run_id, v17Label(handled.status)));
  } else if (granted) {
    card.append(consoleAction("Send approved session turn", `sessions.${operation}`, {...body, grant_id: granted.id}, {primary: true}));
  } else if (pending) {
    card.append(pageLink("Review session grant in Inbox", `#inbox/${encodeURIComponent(pending.id)}`, "console-primary-link"));
  } else {
    card.append(consoleAction("Request session grant", "governance.request", () => ({
      id: `grant-${crypto.randomUUID()}`, scope, estimate, max_runs: 1
    }), {primary: true}));
  }
  return [card];
}

function lastV17Suggestion(state, id) {
  return recentCommand(state, "orchestrator.suggest", ({payload}) => payload.id === id);
}

function renderV17Policy(state, run, question) {
  const panel = element("div", null, "console-rows");
  const inspected = recentCommand(state, "repository.inspect");
  panel.append(element("p", "Choose a clean baseline, files, and workers before approval.", "subtle"));
  if (!inspected || inspected.clean !== true || inspected.repository_id !== run.repository_id) {
    panel.append(consoleAction("Inspect repository baseline", "repository.inspect", {}));
    if (inspected?.clean === false) panel.append(element("p", "The repository has changes. Review the baseline before continuing.", "subtle"));
    return panel;
  }
  panel.append(consoleFields(inspected, [["repository_id", "Repository"], ["target", "Branch"], ["base", "Inspected commit"]]));
  const suggestion = lastV17Suggestion(state, run.id);
  panel.append(consoleForm(state, "orchestrator.suggest", "Suggest scope and team", [
    {id: "codex", label: "Codex model for suggestions (optional)", maxLength: 150, required: false},
    {id: "claude", label: "Claude model for suggestions (optional)", maxLength: 150, required: false,
      pattern: "claude-[a-z]+-(?:[a-z]+-)*[0-9]+(?:-[0-9]+)*"}
  ], (values) => ({id: run.id, models: Object.fromEntries(Object.entries(values)
    .map(([provider, model]) => [`${provider}-subscription`, model]))})));
  if (suggestion) panel.append(renderV17Suggestion(suggestion));
  const inferred = suggestion?.base === inspected.base ? suggestion.policy : null;
  const form = element("form", null, "v17-compose-form");
  const paths = element("textarea");
  paths.placeholder = "One workspace-relative file per line";
  paths.required = true;
  paths.maxLength = 12000;
  paths.rows = 4;
  if (suggestion?.base === inspected.base) paths.value = list(suggestion.scope).join("\n");
  const source = v17Labeled("Allowed files", paths);
  const profile = v17Select([
    ["", "Select a check"], ...v17Items(state, "quality").items.filter((row) => row.available === true)
      .map((row) => [row.id, row.title || row.name || row.id])
  ]);
  profile.required = true;
  if (inferred?.profile) profile.value = inferred.profile;
  const planner = makeV17Worker("Planning worker", false, inferred?.planner);
  const workers = element("div", null, "console-rows");
  const workerForms = [];
  const addWorker = element("button", "Add another execution worker");
  addWorker.type = "button";
  function add(route) {
    const entry = makeV17Worker(`Execution worker ${workerForms.length + 1}`, true, route);
    workerForms.push(entry);
    workers.append(entry.fieldset);
    addWorker.disabled = workerForms.length >= 12;
    return entry;
  }
  for (const route of list(inferred?.workers).length ? inferred.workers : [null]) add(route);
  addWorker.addEventListener("click", () => add().fieldset.querySelector("select")?.focus());
  const repairs = element("input");
  repairs.type = "number";
  repairs.min = "0";
  repairs.max = "3";
  repairs.value = String(inferred?.max_repairs ?? 1);
  repairs.required = true;
  const assertions = element("div", null, "console-rows");
  const assertionForms = [];
  const moreChecks = element("button", "Add file assertion");
  moreChecks.type = "button";
  moreChecks.addEventListener("click", () => {
    const row = element("fieldset", null, "v17-policy-group");
    row.append(element("legend", `Assertion ${assertionForms.length + 1}`));
    const path = element("input");
    const contains = element("input");
    path.maxLength = 180;
    contains.maxLength = 256;
    row.append(v17Labeled("File", path), v17Labeled("Expected literal text", contains));
    assertionForms.push({path, contains});
    assertions.append(row);
    path.focus();
    moreChecks.disabled = assertionForms.length >= 16;
  });
  const reviewer = element("input");
  reviewer.maxLength = 80;
  reviewer.value = inferred?.release_reviewer || "";
  const browser = createV17BrowserScenario(consoleSection(state, "quality")?.browser_configured === true, inferred?.browser);
  const release = element("div", null, "console-rows");
  release.append(element("p", "Enter a reviewer for automatic merge after checks pass. Leave blank for manual review.", "subtle"),
    v17Labeled("Automatic release reviewer ID (optional)", reviewer));
  const continuity = typeof createV18Continuity === "function" && consoleSection(state, "subscriptions")?.available !== false
    && consoleSection(state, "subscriptions")
    ? createV18Continuity(state, () => [planner.values(), ...workerForms.map((worker) => worker.values())], inferred?.continuity)
    : null;
  const submit = element("button", "Save reviewed scope", "primary-button");
  const validation = element("p", "", "subtle");
  validation.setAttribute("role", "status");
  form.append(source, v17Labeled("Independent check profile", profile), planner.fieldset, workers, addWorker,
    v17Labeled("Maximum repair attempts", repairs), assertions, moreChecks, browser.node,
    disclosed("Release approval options", release), ...(continuity ? [continuity.node] : []), submit, validation);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled || !v17ConversationIsWritable(state) || state !== currentConsole()) return;
    const scope = paths.value.split(/\r?\n/).map((path) => path.trim()).filter(Boolean);
    const team = workerForms.map((worker) => worker.values());
    if (!scope.length || scope.length > 32 || new Set(scope).size !== scope.length
        || new Set(team.map((item) => item.worker)).size !== team.length || team.some((worker) => !worker.roles.length)) {
      validation.textContent = "Choose up to 32 distinct files and give each distinct execution worker at least one role.";
      return;
    }
    const checks = assertionForms.map(({path, contains}) => ({path: path.value.trim(), contains: contains.value}))
      .filter(({path, contains}) => path || contains);
    if (checks.some(({path, contains}) => !scope.includes(path) || !contains)) {
      validation.textContent = "Each assertion needs a file in scope and the exact expected text.";
      return;
    }
    const scenario = browser.review(profile.value, scope);
    if (scenario === false) return;
    let fallback;
    try { fallback = continuity?.value(); }
    catch (error) { validation.textContent = error.message; return; }
    const policy = {base: inspected.base, scope, planner: planner.values(), workers: team,
      ...(fallback ? {continuity: fallback} : {}),
      profile: profile.value, max_repairs: Number(repairs.value),
      ...(checks.length ? {assertions: checks} : {}),
      ...(scenario ? {browser: scenario} : {}),
      ...(reviewer.value.trim() ? {release_reviewer: reviewer.value.trim()} : {})};
    submit.disabled = true;
    validation.textContent = "Checking file evidence at the inspected commit…";
    try {
      const models = Object.fromEntries([policy.planner, ...team].map(({provider, model}) => [provider, model]));
      const evidence = await readV17Action(state, "orchestrator.suggest", {id: run.id, scope, models});
      if (state !== currentConsole() || route()[0] !== "orchestrator" || v17Client(state).active !== run.id
          || !form.isConnected || !v17ConversationIsWritable(state)) return;
      const confirmed = list(evidence?.scope);
      const basis = evidence?.basis ?? evidence?.policy?.basis;
      if (evidence?.base !== inspected.base || confirmed.length !== scope.length
          || scope.some((path) => !confirmed.includes(path)) || !basis || Array.isArray(basis)
          || Object.entries(basis).some(([path, digest]) => !scope.includes(path) || !/^[a-f0-9]{64}$/.test(digest))) {
        validation.textContent = "File evidence changed or is unavailable. Inspect the baseline and review the scope again.";
        return;
      }
      if (fallback && Object.keys(basis).length) {
        validation.textContent = "Automatic continuity supports new files only. Choose a new-file scope or turn off continuity.";
        return;
      }
      validation.textContent = "";
      await submitConsoleCommand("orchestrator.answer", {
        id: run.id, question_id: question.id, answer: "Use the reviewed repository scope, worker routes, and check profile.",
        policy: {...policy, basis}
      });
    } catch {
      validation.textContent = "File evidence could not be checked. Inspect the baseline and try again.";
    } finally {
      submit.disabled = !v17ConversationIsWritable(state);
    }
  });
  for (const control of form.querySelectorAll("input, select, button, textarea")) control.disabled = !v17ConversationIsWritable(state);
  panel.append(form);
  return panel;
}

function v17Labeled(title, control) {
  const label = element("label", title);
  label.append(control);
  return label;
}

function v17Select(options) {
  const select = element("select");
  for (const [value, title] of options) {
    const option = element("option", title);
    option.value = value;
    select.append(option);
  }
  return select;
}

function makeV17Worker(title, withRoles, initial = null) {
  const fieldset = element("fieldset", null, "v17-policy-group");
  fieldset.append(element("legend", title));
  const grid = element("div", null, "v17-policy-grid");
  const provider = v17Select([["", "Select a provider"], ...v17SessionProviders]);
  const workers = list(snapshot?.agents).filter((row) => list(row.capabilities).includes("session-worker"));
  const worker = v17Select([["", "Select a registered worker"]]);
  const model = element("input");
  model.maxLength = 150;
  const updateWorkers = (chosen = "") => {
    const key = provider.value === "claude-subscription" ? "claude" : provider.value === "codex-subscription" ? "codex" : "";
    const options = workers.filter((row) => !key || row.provider === key);
    worker.replaceChildren(...v17Select([["", "Select a registered worker"], ...options.map((row) => [row.id, row.name || row.id])]).children);
    worker.value = options.some(({id}) => id === chosen) ? chosen : "";
  };
  function applyProvider(selectedWorker) {
    updateWorkers(selectedWorker);
    if (provider.value === "claude-subscription") {
      model.pattern = "claude-[a-z]+-(?:[a-z]+-)*[0-9]+(?:-[0-9]+)*";
    } else {
      model.removeAttribute("pattern");
    }
  }
  provider.addEventListener("change", () => applyProvider(worker.value));
  if (initial?.provider) provider.value = initial.provider;
  applyProvider(initial?.worker);
  const tokens = element("input");
  const seconds = element("input");
  for (const [input, maximum] of [[tokens, 100000], [seconds, 120]]) {
    input.type = "number";
    input.min = "1";
    input.max = String(maximum);
    input.step = "1";
  }
  if (initial) {
    model.value = initial.model || "";
    tokens.value = String(initial.estimate?.tokens ?? "");
    seconds.value = String(initial.estimate?.wall_seconds ?? "");
  }
  for (const control of [provider, worker, model, tokens, seconds]) control.required = true;
  grid.append(v17Labeled("Provider", provider), v17Labeled("Registered worker", worker), v17Labeled("Exact model", model),
    v17Labeled("Token estimate", tokens), v17Labeled("Time limit (seconds)", seconds));
  fieldset.append(grid);
  const choices = [];
  if (withRoles) {
    const roles = element("fieldset", null, "v17-policy-group");
    roles.append(element("legend", "Allowed roles"));
    const models = element("div", null, "v17-policy-roles");
    for (const role of ["research", "design", "backend", "frontend", "documentation", "implementation"]) {
      const input = element("input");
      input.type = "checkbox";
      input.value = role;
      input.checked = list(initial?.roles).includes(role);
      choices.push(input);
      models.append(v17Labeled(v17Label(role), input));
    }
    roles.append(models);
    fieldset.append(roles);
  }
  return {fieldset, values: () => ({
    provider: provider.value, worker: worker.value, model: model.value.trim(),
    estimate: {cost_microusd: 0, tokens: Number(tokens.value), wall_seconds: Number(seconds.value), slots: 1},
    ...(withRoles ? {roles: choices.filter((input) => input.checked).map((input) => input.value)} : {})
  })};
}

function renderV17PolicyReview(state, run) {
  const card = consoleCard("Approve execution scope", "Approval is specific to this revision and expires after 30 minutes.");
  card.append(consoleFields(run.policy, [["base", "Repository baseline"], ["profile", "Check profile"],
    ["max_repairs", "Maximum repair attempts"], ["release_reviewer", "Automatic release reviewer"]]),
    element("p", `Files · ${list(run.policy.scope).join(", ")}`, "subtle"));
  const routes = [["Planning worker", run.policy.planner], ...list(run.policy.workers).map((worker) => [worker.worker, worker])];
  card.append(consoleRows(routes, "", ([title, route]) => {
    const row = consoleRecord(title, [route.provider, route.model, ...list(route.roles)].filter(Boolean).join(" · "));
    row.firstElementChild.append(v17BudgetFields(route.estimate));
    return row;
  }));
  if (run.policy.continuity) {
    const bindings = consoleRows(run.policy.continuity.fallbacks, "", (binding) => {
      const route = binding.route;
      const row = consoleRecord(`${binding.from} → ${route.worker}`,
        [route.provider, route.model, `${binding.from_account} → ${binding.account}`,
          binding.switch_before_exhaustion ? "May switch before exhaustion" : "Switch only after exhaustion", ...list(route.roles)].filter(Boolean).join(" · "));
      row.firstElementChild.append(v17BudgetFields(route.estimate), consoleFields(binding, [
        ["complexity", "Workload"], ["from_estimated_percent", "Primary quota estimate (%)"], ["estimated_percent", "Alternate quota estimate (%)"]
      ]));
      return row;
    });
    card.append(disclosed("Automatic continuity in this approval", bindings));
  }
  if (Object.keys(run.policy.basis || {}).length) {
    card.append(disclosed("Reviewed file digests", consoleRows(Object.entries(run.policy.basis), "",
      ([path, digest]) => consoleRecord(path, digest))));
  }
  if (list(run.policy.assertions).length) card.append(consoleRows(run.policy.assertions, "", (assertion) =>
    consoleRecord(assertion.path, assertion.contains)));
  if (run.policy.browser) {
    const steps = consoleRows(run.policy.browser.steps, "", (step) =>
      consoleRecord(step.text ? "Expect visible text" : "Click test ID", step.text || step.click));
    card.append(disclosed(`Browser scenario · ${run.policy.browser.entry}`, steps));
  }
  card.append(consoleFields({digest: run.approval_digest}, [["digest", "Approval digest"]]));
  card.append(consoleAction("Authorize reviewed workflow", "orchestrator.start", () => ({
    id: run.id, digest: run.approval_digest, expires: planApprovalEnd()
  }), {primary: true}));
  return card;
}

function afterV17Command(state, action) {
  const client = v17Client(state);
  if (route()[0] === "orchestrator" && client.active && (action.startsWith("orchestrator.") || action === "repository.inspect")) {
    loadV17Conversation(state, client.active);
  }
}

function renderV17Suggestion(suggestion) {
  const panel = consoleCard("Suggested plan", suggestion.scope_source === "authored"
    ? "File paths come from the goal or reviewed scope." : "File paths are inferred. Confirm each one before approving.");
  panel.append(consoleFields(suggestion, [["available_tokens", "Remaining token budget"], ["base", "Inspected commit"]]));
  if (list(suggestion.requirements).length) panel.append(consoleRows(suggestion.requirements, "", (item) =>
    element("p", v17Label(item), "subtle")));
  const workers = list(suggestion.worker_recommendations);
  if (workers.length) panel.append(consoleRows(workers, "", (row) => consoleRecord(row.worker,
    [v17Label(row.provider), row.model, ...list(row.roles).map(v17Label), v17Label(row.evidence)].filter(Boolean).join(" · "),
    row.busy ? "Busy" : row.eligible_for_review ? "Eligible for review" : "Needs configuration")));
  return panel;
}
