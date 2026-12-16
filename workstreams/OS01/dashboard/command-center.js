"use strict";

const consolePages = new Set(["workspace", "overview", "orchestrator", "projects", "tasks", "agents", "capabilities", "knowledge", "inbox", "deliverables", "settings", "portfolio", "sessions", "marketplace", "review", "activity"]);
const consoleStates = new Map();
let consoleTaskView = "list";

function currentConsole() {
  if (!consoleStates.has(selectedProject)) {
    consoleStates.set(selectedProject, {scope: selectedProject, data: null, loading: false,
      fault: "", history: [], goal: "", pending: null, retry: null, hold: null, revision: 0});
  }
  return consoleStates.get(selectedProject);
}

async function refreshConsole() {
  const state = currentConsole();
  if (state.loading) { state.refreshAgain = true; return; }
  state.loading = true;
  const suffix = state.scope ? `?project=${encodeURIComponent(state.scope)}` : "";
  try {
    const response = await fetch(`/api/console${suffix}`, {cache: "no-store", signal: AbortSignal.timeout(8000)});
    if (!response.ok) throw new Error(response.status === 404 ? "This server does not offer the command console." : "The console could not be refreshed.");
    const data = await response.json();
    if (data?.schema_version !== 1 || typeof data.project_id !== "string") throw new Error("The console response is unsupported.");
    if (state.scope && data.project_id !== state.scope) throw new Error("The console returned a different project.");
    const previousEvidence = evidenceFingerprint(state.data);
    state.data = data;
    state.fault = "";
    if (previousEvidence !== evidenceFingerprint(data)) clearEvidenceViews(state);
    if (typeof readV17Action === "function" && state === currentConsole()) refreshEvidenceViews(state, readV17Action);
    if (state === currentConsole() && typeof connectV17Events === "function") connectV17Events(state);
  } catch (error) {
    state.fault = error.message || "Console unavailable.";
    clearEvidenceViews(state);
  } finally {
    state.loading = false;
    if (state === currentConsole()) {
      const [page] = route();
      renderCommandCenter(page);
      if (page === "onboarding" && typeof renderOnboarding === "function") renderOnboarding(page);
      if (state.refreshAgain) {
        state.refreshAgain = false;
        refreshConsole();
      }
    }
  }
}

function writeToken(state) {
  const data = state.data;
  return !state.fault && data?.writable === true && typeof data.csrf_token === "string" ? data.csrf_token : "";
}

async function submitConsoleCommand(action, payload, retryEnvelope = null) {
  const state = currentConsole();
  const token = writeToken(state);
  const viewAtRequest = state.evidenceEpoch || 0;
  const evidenceRequest = evidenceReads.has(action);
  if (!token || state.pending || ((state.retry || state.hold) && !retryEnvelope && action !== "console.receipt")) return;
  const safePayload = state.scope ? {...payload, _project: state.scope} : payload;
  const envelope = retryEnvelope || {action, request_id: crypto.randomUUID(), payload: safePayload};
  state.pending = envelope;
  state.pendingLabel = {
    "orchestrator.plan": "Saving goal…", "orchestrator.answer": "Sending answer…",
    "workspace.update": "Saving thread…", "governance.answer": "Sending answer…",
    "governance.approve": "Recording approval…", "orchestrator.start": "Recording approval…"
  }[action] || "Working…";
  state.resultLabel = "";
  if (action !== "console.receipt") state.retry = null;
  state.error = "";
  renderCommandCenter(route()[0]);
  try {
    const response = await fetch("/api/commands", {
      method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(30000),
      headers: {"Content-Type": "application/json", "X-Project-OS-CSRF": token},
      body: JSON.stringify(envelope)
    });
    const reply = await response.json();
    if (!response.ok || reply.ok !== true) {
      state.error = reply.error?.message || "The command was rejected.";
      if (reply.error?.code === "command_state_unavailable" && action !== "console.receipt") state.retry = envelope;
      if (reply.error?.code === "outcome_unconfirmed") state.hold = envelope;
      return;
    }
    if (reply.request_id !== envelope.request_id || reply.project_id !== state.data.project_id) {
      throw new Error("The command receipt did not match the request.");
    }
    if (evidenceRequest) {
      if (state === currentConsole() && route()[0] === "knowledge") {
        storeEvidenceView(state, viewAtRequest, {action, payload, result: reply.result});
      }
    } else {
      const displayedPayload = ["parallel.notifications.configure", "intelligence.record", "memory.add"].includes(action) ? {} : payload;
      state.history.push({action, payload: displayedPayload, result: reply.result});
      if (state.history.length > 60) state.history.shift();
      if (evidenceMutation(action)) clearEvidenceViews(state);
    }
    state.revision += 1;
    if (action === "console.receipt") {
      if (reply.result?.state === "completed") {
        state.hold = null;
        state.retry = null;
        state.error = "The earlier command has a completed receipt. Review the updated project state.";
      } else {
        state.error = "The earlier command still needs reconciliation.";
      }
    }
    if (action === "governance.policy") {
      state.history = state.history.filter((entry) => entry.action !== "governance.status");
    }
    if (action === "planning.draft") state.goal = "";
    if (!state.error) state.resultLabel = {
      "orchestrator.plan": "Goal saved", "orchestrator.answer": "Answer sent",
      "workspace.update": "Thread updated", "governance.answer": "Answer sent",
      "governance.approve": "Approval recorded", "orchestrator.start": "Approval recorded"
    }[action] || "Request complete";
    return reply.result;
  } catch {
    state.error = "The outcome could not be confirmed. Check project activity or retry the same request.";
    if (action !== "console.receipt") state.retry = envelope;
  } finally {
    state.pending = null;
    if (state === currentConsole()) {
      renderCommandCenter(route()[0]);
      if (state.resultLabel && typeof window !== "undefined") {
        clearTimeout(state.resultTimer);
        state.resultTimer = window.setTimeout(() => {
          state.resultLabel = "";
          if (state === currentConsole()) renderCommandFeedback(state);
        }, 3600);
      }
      if (typeof afterV17Command === "function") afterV17Command(state, action);
      if (typeof refreshWorkspaceThreads === "function" && !state.error) refreshWorkspaceThreads(state);
      refresh();
    }
  }
}

function consoleCard(title, description) {
  const card = element("article", null, "console-card");
  if (title) card.append(element("h2", title));
  if (description) card.append(element("p", description, "subtle"));
  return card;
}

function consoleAction(label, action, payload, {primary = false, disabled = false} = {}) {
  const state = currentConsole();
  const button = element("button", label, primary ? "primary-button" : "secondary-button");
  button.type = "button";
  button.disabled = disabled || !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
  button.addEventListener("click", () => submitConsoleCommand(action, typeof payload === "function" ? payload() : payload));
  return button;
}

function consoleStatus(state) {
  const summary = state.error || state.fault || "";
  const node = element("div", null, "console-status");
  const status = element("p", summary, state.error || state.fault ? "notice" : "subtle");
  status.setAttribute("role", "status");
  node.append(status);
  if (state.fault && !state.pending) node.append(action("Retry controls", refreshConsole));
  if (state.hold || state.retry) {
    const inspect = element("button", "Inspect earlier command");
    inspect.disabled = !writeToken(state) || Boolean(state.pending);
    inspect.addEventListener("click", () => submitConsoleCommand("console.receipt", {id: (state.hold || state.retry).request_id}));
    node.append(inspect);
  }
  if (state.retry && !state.hold) {
    const retry = element("button", "Retry same request");
    retry.disabled = !writeToken(state) || Boolean(state.pending);
    retry.addEventListener("click", () => submitConsoleCommand(state.retry.action, state.retry.payload, state.retry));
    node.append(retry);
  }
  return node;
}

function renderGoalComposer(state) {
  const card = consoleCard("What do you want to accomplish?", "Review the plan before running it.");
  card.classList.add("goal-card");
  const form = element("form", null, "goal-form");
  const label = element("label", "Project goal");
  const goal = element("textarea");
  goal.required = true;
  goal.maxLength = 4000;
  goal.rows = 3;
  goal.value = state.goal;
  goal.placeholder = "Summarize the sample inventory and save a Markdown report";
  goal.disabled = !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
  goal.addEventListener("input", () => { state.goal = goal.value; });
  label.append(goal);
  const submit = element("button", "Draft plan", "primary-button");
  submit.disabled = goal.disabled;
  const mode = element("p", "The offline fixture produces synthetic output and uses no provider account.", "subtle");
  const routes = list(consoleSection(state, "capabilities")?.routes);
  const providerLabel = element("label", "Execution route");
  const provider = element("select");
  const models = element("label", "Exact model");
  const model = element("input");
  model.maxLength = 150;
  model.value = state.model || "";
  model.addEventListener("input", () => { state.model = model.value; });
  models.append(model);
  for (const [value, title] of [["fixture", "Offline fixture"], ...routes.filter((route) => route.selected).flatMap((route) =>
    list(route.workers).map((worker) => [worker.provider, `${codingPlans[route.plan]?.[0] || route.plan} · ${worker.provider}`]))]) {
    const option = element("option", title);
    option.value = value;
    provider.append(option);
  }
  provider.value = [...provider.options].some((option) => option.value === state.provider) ? state.provider : "fixture";
  provider.disabled = goal.disabled;
  function workerFields() {
    const useModel = provider.value !== "fixture";
    models.hidden = !useModel;
    mode.hidden = useModel;
    model.required = useModel;
    model.disabled = !useModel || goal.disabled;
  }
  provider.addEventListener("change", () => {
    state.provider = provider.value;
    state.model = "";
    model.value = "";
    workerFields();
  });
  providerLabel.append(provider);
  workerFields();
  form.append(label, providerLabel, models, mode, submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const value = goal.value.trim();
    const payload = {goal: value, provider: provider.value};
    if (provider.value !== "fixture") payload.model = model.value.trim();
    if (value && (provider.value === "fixture" || payload.model)) submitConsoleCommand("planning.draft", payload);
  });
  if (!writeToken(state) && !state.fault) {
    card.append(element("p", state.data ? "Open this dashboard through Orbit setup to submit commands." : "Checking command access…", "subtle"));
  }
  card.append(form);
  return card;
}

function consoleRows(items, empty, renderRow) {
  const group = element("div", null, "console-rows");
  if (!items.length) group.append(element("p", empty, "subtle"));
  else items.forEach((item) => group.append(renderRow(item)));
  return group;
}

function consoleRecord(title, description, chip) {
  const node = element("article", null, "console-record");
  const content = element("div");
  content.append(element("h3", title));
  if (description) content.append(element("p", description, "subtle"));
  node.append(content);
  if (chip) node.append(badge(chip, chip));
  return node;
}

function consoleProjects() {
  // The page heading already says "Projects"; the card is labelled for assistive tech without repeating it.
  const card = consoleCard();
  card.setAttribute("aria-label", "All projects");
  const setup = "Use the installed Orbit setup.py with --workspace FOLDER --no-launch (choose plans with me) and rely on automatic project discovery; never add the folder to another project's roots. Afterwards run projects overview to verify it is listed as its own project.";
  const fresh = workspaceStarter("Create a new Orbit project. Ask me for the project name and where to create it. Make a fresh, empty, independent folder outside every existing workspace, never inside or containing another project. " + setup,
    "New project", "Copy new project prompt", true);
  const existing = workspaceStarter("Add an existing folder as an Orbit project. Ask me for the folder path. It must be its own separate folder, not nested in or containing another workspace. Keep all its files, data and settings as they are; do not move, copy or reset anything. " + setup,
    "Add existing project", "Copy add existing prompt", true);
  const actions = element("div", null, "project-starters");
  fresh.firstElementChild.after(element("p", "Copy, then paste into your agent; it asks for the name and location.", "subtle"));
  existing.firstElementChild.after(element("p", "Copy, then paste into your agent; it asks for the folder path.", "subtle"));
  actions.append(fresh, existing);
  const seen = new Set();
  const projects = [{id: hostProject, label: hostProject, served: true}, ...projectDirectory.filter(({id}) => id !== hostProject)]
    .filter(({id}) => id && !seen.has(id) && seen.add(id));
  card.append(consoleRows(projects, "No projects are available yet. Use New project or Add existing project below.", (row) => {
    const active = selectedProject ? row.id === selectedProject : Boolean(row.served);
    const name = row.label || row.name || row.id;
    const node = consoleRecord(name, row.label && row.label !== row.id ? row.id : "");
    if (active) node.append(badge("current", "Current project"));
    else {
      const button = element("button", "Open project", "secondary-button");
      button.type = "button";
      button.setAttribute("aria-label", `Open project ${name}`);
      button.addEventListener("click", () => {
        switchProject({target: {value: row.served ? "" : row.id}});
        location.hash = "#workspace";
      });
      node.append(button);
    }
    return node;
  }), actions);
  return card;
}

function consoleTaskControls() {
  const node = element("div", null, "console-tabs");
  node.setAttribute("role", "group");
  node.setAttribute("aria-label", "Task view");
  for (const [id, label] of [["list", "List"], ["board", "Kanban"], ["graph", "Dependencies"]]) {
    const button = element("button", label);
    button.type = "button";
    button.setAttribute("aria-pressed", String(consoleTaskView === id));
    button.addEventListener("click", () => {
      consoleTaskView = id;
      render();
      byId("command-center").querySelector(`button[aria-pressed="true"]`)?.focus();
    });
    node.append(button);
  }
  return node;
}

function consoleTaskCard(task) {
  const card = consoleRecord(task.title || task.id, task.id, labels[taskStatus(task)] || taskStatus(task));
  if (task.planId) {
    card.firstElementChild.append(element("p", `Plan ${task.planId}`, "subtle"));
    card.append(pageLink("View plan", "#orchestrator"));
  } else {
    const link = element("button", "Task details", "link-button");
    link.addEventListener("click", () => openDetail("task", task.id, link));
    card.append(link);
  }
  return card;
}

function consoleTaskBoard(tasks) {
  const board = element("div", null, "task-board");
  const groups = [
    ["Waiting", (task) => !["ready", "assigned", "stale", "completed"].includes(taskStatus(task))],
    ["Ready", (task) => taskStatus(task) === "ready"],
    ["In progress", (task) => ["assigned", "stale"].includes(taskStatus(task))],
    ["Completed", (task) => taskStatus(task) === "completed"]
  ];
  for (const [title, filter] of groups) {
    const lane = consoleCard(title);
    lane.append(consoleRows(tasks.filter(filter), "No tasks", consoleTaskCard));
    board.append(lane);
  }
  return board;
}

function consoleTaskGraph(tasks) {
  const levels = new Map();
  const remaining = new Map(tasks.map((task) => [task.id, task]));
  while (remaining.size) {
    const ready = [...remaining.values()].filter((task) => list(task.dependencies).every((id) => !remaining.has(id)));
    if (!ready.length) break;
    for (const task of ready) {
      levels.set(task.id, Math.max(0, ...list(task.dependencies).map((id) => (levels.get(id) ?? -1) + 1)));
      remaining.delete(task.id);
    }
  }
  const card = consoleCard("Dependency graph");
  const graph = element("div", null, "task-board");
  const stages = [...new Set(levels.values())].sort((a, b) => a - b);
  if (remaining.size) stages.push(null);
  const byId = new Map(tasks.map((task) => [task.id, task]));
  for (const level of stages) {
    const title = level === null ? "Unresolved dependencies" : `Stage ${level + 1}`;
    const column = consoleCard(title);
    const items = tasks.filter((task) => (levels.get(task.id) ?? null) === level);
    column.append(consoleRows(items, "", (task) => {
      const node = consoleTaskCard(task);
      const dependencies = list(task.dependencies).map((id) => byId.get(id)?.title || id);
      node.firstElementChild.append(element("p", dependencies.length ? `Needs ${dependencies.join(", ")}` : "No prerequisites", "subtle"));
      return node;
    }));
    graph.append(column);
  }
  if (stages.length) card.append(graph);
  else card.append(element("p", "No task dependencies recorded.", "subtle"));
  return card;
}

function consoleCapabilityCard(state) {
  const card = consoleCard("Coding tools", "Execution requires approval.");
  const record = onboarding.record;
  if (!selectedProject && record) {
    const active = list(record.routes).filter((row) => row.selected && row.plan !== "none");
    card.append(consoleRows(active, "No coding plans selected.", (row) => {
      const workers = list(row.workers);
      const details = workers.map((worker) => `${worker.executable} · ${worker.installation === "detected" ? "found" : "missing"}`);
      const skill = {present: "Workspace skill present", missing: "Workspace skill missing"};
      if (row.skill_status) details.push(skill[row.skill_status] || "Workspace skill unverified");
      return consoleRecord(codingPlans[row.plan]?.[0] || row.plan, details.join(" · "), workers.length ? "Execution unverified" : "Manual");
    }));
    card.append(pageLink("Open coding plan settings", "#settings"));
  }
  const provided = consoleSection(state, "capabilities");
  if (provided?.providers) card.append(consoleRecord("Execution routes", "See provider and integration details below."));
  return card;
}

function consoleSection(state, key) {
  return state.data?.[key] || state.data?.sections?.[key];
}

function renderCommandCenter(page) {
  const state = currentConsole();
  const node = byId("command-center");
  const recovery = byId("command-recovery");
  const showCommands = consolePages.has(page);
  const loading = renderDashboardReadState(page, showCommands, snapshot, snapshotFault, state);
  renderCommandFeedback(state);
  const recoveryKey = JSON.stringify([page, state.scope, state.error, state.fault, state.retry?.request_id,
    state.hold?.request_id, state.pending?.request_id]);
  if (recovery.key !== recoveryKey) {
    recovery.key = recoveryKey;
    recovery.hidden = !showCommands || !(state.error || state.fault && !snapshotFault || state.hold || state.retry);
    if (!recovery.hidden) preserveSurfaceControls(recovery, () => recovery.replaceChildren(consoleStatus(state)));
  }
  if (loading) {
    byId("workspace-v18").hidden = true;
    byId("conversation-v17").hidden = true;
    node.hidden = true;
    return;
  }
  if (typeof renderAgentWorkspace === "function" && (!document.hidden || page !== "workspace")) renderAgentWorkspace(state, page);
  if (typeof renderV17Conversation === "function") renderV17Conversation(state, page);
  node.hidden = !showCommands;
  if (node.hidden) return;
  const inComposer = node.contains(document.activeElement) && document.activeElement?.matches("textarea, input, select");
  const evidenceUnchanged = page !== "knowledge" || node.evidenceVersion === state.evidenceVersion;
  if (inComposer && node.dataset.page === page && node.dataset.scope === state.scope && !state.pending && evidenceUnchanged) return;
  node.evidenceVersion = state.evidenceVersion;
  node.dataset.page = page;
  node.dataset.scope = state.scope;
  const tasks = list(snapshot?.tasks);
  const sourceKeys = {
    sessions: ["tasks"], overview: ["tasks", "releases"], tasks: ["tasks"], agents: ["agents", "tasks", "workstreams"],
    inbox: ["tasks", "workstreams", "queue"], deliverables: ["tasks", "releases"], settings: ["notifications"],
    knowledge: ["agents", "workstreams", "missions"]
  };
  const viewKeys = {
    orchestrator: ["planning", "capabilities", "governance", "parallel", "orchestrator", "repository", "quality"],
    tasks: ["planning", "parallel", "orchestrator"],
    capabilities: ["capabilities", "tools", "governance"], knowledge: ["memory", "planning", "intelligence"],
    inbox: ["governance", "orchestrator"], deliverables: ["planning", "repository", "quality"],
    settings: ["monitor", "notifications", "lifecycle", "integrations", "portfolio", "subscriptions"],
    portfolio: ["portfolio"], marketplace: ["integrations", "tools", "governance"],
    sessions: ["sessions", "orchestrator", "governance"], agents: ["sessions", "orchestrator"],
    activity: ["sessions", "orchestrator"], review: ["repository", "quality", "governance"]
  };
  const signature = JSON.stringify([
    page, ["inbox", "sessions", "review"].includes(page) ? location.hash : null, state.scope, Boolean(state.data), Boolean(writeToken(state)), state.fault, state.error, state.pending?.request_id,
    state.retry?.request_id, state.hold?.request_id, state.revision, page === "knowledge" ? state.evidenceVersion : null,
    ...list(sourceKeys[page]).map((key) => snapshot?.[key]),
    ...list(viewKeys[page]).map((key) => consoleSection(state, key)),
    page === "tasks" ? consoleTaskView : null,
    page === "projects" ? [hostProject, projectDirectory] : null,
    page === "capabilities" ? onboarding.record?.routes : null,
    page === "settings" ? Date.parse(monitorConfig(state)?.expires) > Date.now() : null,
    typeof v17ViewRevision === "function" ? v17ViewRevision(state, page) : null
  ]);
  if (node.renderSignature === signature) return;
  node.renderSignature = signature;
  const children = [];
  if (page === "overview") {
    if (state.data) {
      const welcome = consoleCard("Plan your next outcome", "Draft a workflow for review.");
      welcome.classList.add("console-welcome");
      welcome.append(pageLink("Open Orchestrator", "#orchestrator", "console-primary-link"));
      const stats = element("div", null, "console-metrics");
      for (const [value, title, href] of [
        [tasks.length, "Tasks", "#tasks"],
        [tasks.filter((task) => taskStatus(task) === "blocked").length, "Waiting on dependencies", "#inbox"],
        [list(snapshot?.releases).length, "Release receipts", "#deliverables"]
      ]) {
        const link = pageLink("", href, "metric");
        link.append(element("strong", String(value)), element("span", title));
        stats.append(link);
      }
      children.push(welcome, stats);
    }
  }
  if (page === "workspace") {
    if (typeof renderV17SessionPreview === "function") children.push(...renderV17SessionPreview(state));
  }
  if (page === "orchestrator") children.push(...renderOrchestrator(state));
  if (page === "projects") children.push(consoleProjects(), ...lifecyclePanels(state));
  if (page === "tasks") {
    children.push(consoleTaskControls());
    const planned = plannedTaskRows(state);
    if (consoleTaskView === "list" && planned.length) {
      const plannedList = consoleCard("Planned tasks");
      plannedList.append(consoleRows(planned, "", consoleTaskCard));
      children.push(plannedList);
    }
    if (consoleTaskView === "board") children.push(consoleTaskBoard([...tasks, ...planned]));
    if (consoleTaskView === "graph") children.push(consoleTaskGraph([...tasks, ...planned]));
  }
  if (page === "agents") {
    const card = consoleCard("Registered agents");
    card.append(consoleRows(list(snapshot?.agents), "No registered agents recorded.", (agent) =>
      consoleRecord(agent.name || agent.id, [agent.provider, agent.model].filter(Boolean).join(" · "), agent.status)));
    children.push(card);
    if (snapshot) children.push(activity(tasks, list(snapshot.workstreams)));
    children.push(pageLink("Open Desktop sync", "#desktop"));
  }
  if (page === "capabilities") children.push(consoleCapabilityCard(state), ...renderCapabilities(state));
  if (page === "knowledge") children.push(renderKnowledge(state), ...renderWorkerMemory(state));
  if (page === "inbox") {
    children.push(...renderInbox(state));
    if (snapshot) children.push(blockers(tasks, list(snapshot.workstreams)));
    children.push(pageLink("Open recovery", "#recovery"));
  }
  if (page === "deliverables") children.push(renderDeliverables(state), evidence(tasks, list(snapshot?.releases)));
  if (page === "agents") children.push(renderExecutionMetrics(state));
  if (page === "settings") children.push(...renderConsoleSettings(state));
  if (typeof renderV17Sessions === "function" && ["sessions", "agents", "activity", "tasks", "inbox"].includes(page)) {
    children.push(...renderV17Sessions(state, page));
  }
  if (typeof renderSubscriptionSettings === "function" && page === "settings") children.push(...renderSubscriptionSettings(state));
  if (typeof renderV17Review === "function") children.push(...renderV17Review(state, page));
  if (typeof renderV17Catalog === "function") children.push(...renderV17Catalog(state, page));
  node.classList.toggle("has-command-content", children.length > 0);
  const content = byId("command-content");
  if (content.dataset.view !== `${state.scope}:${page}`) content.focusBookmark = null;
  content.dataset.view = `${state.scope}:${page}`;
  preserveSurfaceControls(content, () => content.replaceChildren(...children));
}

function recentCommand(state, action, matches = () => true) {
  if (evidenceReads.has(action)) return latestEvidenceView(state, [action], matches)?.result;
  return state.history.findLast((row) => row.action === action && matches(row))?.result;
}

function consoleFields(record, fields) {
  const rows = element("dl");
  for (const [key, label] of fields) {
    if (record?.[key] === undefined || record[key] === null || record[key] === "") continue;
    rows.append(element("dt", label), element("dd", String(record[key])));
  }
  return rows;
}

function consoleForm(state, action, label, fields, payload = (input) => input) {
  const form = element("form", null, "console-form");
  const controls = new Map();
  for (const field of fields) {
    const name = element("label", field.label);
    const input = element(field.options ? "select" : field.multiline ? "textarea" : "input");
    if (field.options) {
      for (const [id, title] of field.options) {
        const option = element("option", title);
        option.value = id;
        input.append(option);
      }
    }
    input.name = field.id;
    input.required = field.required !== false;
    input.value = field.value ?? "";
    if (field.placeholder) input.placeholder = field.placeholder;
    if (field.pattern) input.pattern = field.pattern;
    if (field.type) input.type = field.type;
    if (field.maxLength) input.maxLength = field.maxLength;
    input.disabled = !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
    controls.set(field.id, input);
    name.append(input);
    form.append(name);
  }
  const submit = element("button", label, "primary-button");
  submit.disabled = !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
  form.append(submit);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = Object.fromEntries(fields.map((field) => {
      const raw = controls.get(field.id).value;
      return [field.id, field.preserveWhitespace ? raw : raw.trim()];
    }).filter(([, value]) => value));
    if (fields.some((field) => field.required !== false && !values[field.id])) return;
    const request = payload(values);
    if (typeof action === "function") action(request, form);
    else submitConsoleCommand(action, request);
  });
  return form;
}

function disclosed(title, child) {
  const node = element("details", null, "console-disclosure");
  node.append(element("summary", title), child);
  return node;
}

function planCollection(state) {
  const listed = list(consoleSection(state, "planning")?.plans);
  const results = state.history.filter(({action}) => ["planning.draft", "planning.replan", "planning.approve", "planning.expand"].includes(action));
  const plans = new Map(listed.filter((plan) => plan.id).map((plan) => [plan.id, plan]));
  for (const {result} of consoleSection(state, "planning")?.available === false ? results : []) {
    const plan = result?.plan || result;
    if (!plan?.id || !plan.digest) continue;
    const stored = plans.get(plan.id);
    if (!stored || Number(plan.revision) > Number(stored.revision)) plans.set(plan.id, plan);
  }
  const recent = new Map(results.map(({result}, index) => [(result.plan || result).id, index]));
  return [...plans.values()].sort((a, b) => (recent.get(b.id) ?? -1) - (recent.get(a.id) ?? -1));
}

function planApprovalEnd() {
  return new Date(Date.now() + 30 * 60 * 1000).toISOString();
}

function renderPlan(state, plan) {
  const card = consoleCard(plan.title || plan.goal || plan.id);
  card.classList.add("plan-review");
  card.append(consoleFields(plan, [["id", "Plan"], ["revision", "Revision"], ["status", "Status"], ["digest", "Review digest"]]));
  const questions = list(plan.questions);
  if (questions.length) {
    card.append(element("h3", "Before this plan can run"),
      consoleRows(questions, "", (question) => element("p", question.question || question.message || String(question))));
  }
  const jobs = list(plan.jobs);
  const tasks = list(plan.tasks);
  if (tasks.length) card.append(consoleRows(tasks, "", (task) => consoleRecord(task.title || task.id,
    list(task.dependencies).length ? `Needs ${task.dependencies.join(", ")}` : "")));
  if (jobs.length) {
    card.append(element("h3", "Execution scope"),
      consoleRows(jobs, "", (job) => {
        const row = consoleRecord(job.title || job.id, [job.routing?.worker || job.route?.worker, job.routing?.provider || job.route?.provider, job.routing?.model || job.route?.model].filter(Boolean).join(" · "), job.status);
        const target = job.artifact?.path || job.artifact || job.target;
        if (typeof target === "string") row.firstElementChild.append(element("code", target));
        return row;
      }));
  }
  if (plan.acceptance) {
    const notes = list(plan.acceptance).map((entry) => entry.statement || entry.description || entry.check || entry.type?.replaceAll("_", " ") || entry.id || "Acceptance check");
    if (notes.length) card.append(element("h3", "Acceptance checks"), consoleRows(notes, "", (note) => element("p", note)));
  }
  const controls = element("div", null, "console-actions");
  const approval = plan.approval;
  const approved = approval && approval.digest === plan.digest && Date.parse(approval.expires || approval.expires_at) > Date.now();
  if (approved) {
    card.append(element("p", `Plan approval expires ${at(approval.expires || approval.expires_at)}. Execution requires a matching grant.`, "subtle"));
    const planner = list(consoleSection(state, "governance")?.approvals).filter(({scope, status}) =>
      scope?.plan === plan.id && scope.digest === plan.digest && scope.tool === "goal-planner"
      && ["pending", "approved"].includes(status));
    if (!planner.length && plan.status === "approved" && !jobs.some((job) => list(job.attempts).length)) {
      card.append(disclosed("Request provider-assisted refinement", consoleForm(state, "governance.request",
        "Request refinement grant", [
          {id: "worker", label: "Registered planning specialist", maxLength: 80},
          {id: "provider", label: "Provider", options: [
            ["", "Choose provider"], ["codex-subscription", "Codex subscription"],
            ["claude-subscription", "Claude subscription"], ["ollama", "Ollama"], ["lmstudio", "LM Studio"]]},
          {id: "model", label: "Exact model", maxLength: 150},
          {id: "tokens", label: "Token estimate", type: "number"},
          {id: "seconds", label: "Time limit (seconds)", type: "number", value: "30"},
        ], (values) => ({id: `planner-${crypto.randomUUID()}`, max_runs: 1,
          scope: {plan: plan.id, digest: plan.digest, worker: values.worker, tool: "goal-planner",
            provider: values.provider, model: values.model, target: `planning/${plan.id}.json`, effect: "execute"},
          estimate: {cost_microusd: 0, slots: 1, tokens: Number(values.tokens), wall_seconds: Number(values.seconds)}}))));
    }
    for (const grant of planner) {
      const refinement = consoleCard("Provider-assisted refinement",
        `${grant.scope.worker} · ${grant.scope.provider} · ${grant.scope.model}`);
      if (grant.status === "approved" && Date.parse(grant.expires) > Date.now()) {
        refinement.append(element("p", "This runs one approved planning turn and creates a new draft for review.", "subtle"),
          consoleAction("Run approved refinement", "planning.expand",
            () => ({id: plan.id, digest: plan.digest, grant_id: grant.id, run_id: crypto.randomUUID()})));
      } else if (grant.status === "pending") refinement.append(pageLink("Review refinement grant", "#inbox"));
      card.append(refinement);
    }
    card.append(renderExecutionAuthorization(state, plan));
  } else if (!approval && jobs.length && !questions.length) {
    const review = element("p", "Plan approval is limited to this digest for 30 minutes.", "subtle");
    card.append(review);
    controls.append(consoleAction("Approve plan", "planning.approve",
      () => ({id: plan.id, digest: plan.digest, expires: planApprovalEnd()}), {primary: true}));
  }
  card.append(controls);
  card.append(consoleAction("Show requirement trace", "planning.trace", {id: plan.id}));
  if (plan.diff) card.append(disclosed("Revision impact", renderRevisionImpact(plan.diff)));
  const trace = recentCommand(state, "planning.trace", ({payload}) => payload.id === plan.id);
  if (trace) card.append(consoleRows(list(trace.traceability), "No traceability links yet.", (row) =>
    consoleRecord(row.requirement_id, [row.acceptance_id, row.task_id, row.artifact].filter(Boolean).join(" · "), row.outcome)));
  card.append(disclosed("Revise goal", consoleForm(state, "planning.replan", "Create revised plan", [
    {id: "goal", label: "Revised goal", value: plan.goal || "", multiline: true, maxLength: 4000},
    {id: "artifact", label: "Workspace-relative deliverable", required: false, value: typeof plan.artifact === "string" ? plan.artifact : ""}
  ], (values) => ({id: plan.id, expected_digest: plan.digest, ...values}))));
  const memory = renderPlanMemory(state, plan);
  if (memory) card.append(memory);
  card.append(...renderPlanRuns(state, plan));
  return card;
}

function renderOrchestrator(state) {
  const plans = planCollection(state);
  const sections = [renderGoalComposer(state)];
  for (const plan of plans) {
    const goal = plan.goal || plan.title;
    if (!goal) continue;
    const conversation = element("section", null, "console-chat");
    conversation.setAttribute("aria-label", "Goal and plan");
    const user = element("div", null, "console-chat-item");
    user.append(element("h3", "Your goal"), element("p", goal));
    conversation.append(user, renderPlan(state, plan));
    sections.push(conversation);
  }
  return sections;
}

function renderCapabilities(state) {
  const available = consoleSection(state, "capabilities");
  if (!available?.providers) return [
    consoleCard("Integration inventory", "No integration inventory is available from this workspace."),
    ...renderToolPermissions(state)
  ];
  const cards = Object.entries(available.providers).map(([provider, inventory]) => {
    const card = consoleCard(provider === "claude" ? "Claude Code integrations" : "Codex integrations", "Declared and observed integrations.");
    card.append(consoleRows(list(inventory.items), "No integrations are visible from the current discovery sources.", renderDiscoveredItem));
    card.append(renderDiscoverySources(state, provider, inventory));
    return card;
  });
  const options = list(available.routes).flatMap((route) => list(route.workers)).map(({provider}) => [provider, provider]);
  if (options.length) {
    const card = consoleCard("Check provider metadata", "May contact the selected provider to check readiness.");
    card.append(consoleForm(state, "capabilities.probe", "Check metadata", [
      {id: "provider", label: "Provider", options, value: options[0][0]},
      {id: "model", label: "Exact model", maxLength: 150}
    ]));
    const report = recentCommand(state, "capabilities.probe");
    if (report) card.append(consoleRecord(report.provider, report.reason || report.evidence, report.available ? "Metadata verified" : "Unavailable"));
    cards.push(card);
  }
  return [...cards, ...renderToolPermissions(state)];
}

function lifecyclePanels(state) {
  const scope = selectedProject || hostProject || "current project";
  const card = consoleCard("Current project tools", `Apply only to ${scope}, not to every project.`);
  card.classList.add("project-scoped");
  card.append(consoleAction("Run diagnostics", "lifecycle.diagnostics", {}));
  const report = recentCommand(state, "lifecycle.diagnostics");
  if (report) {
    const fields = Object.entries(report).filter(([, value]) => ["string", "boolean", "number"].includes(typeof value));
    card.append(consoleFields(report, fields.map(([key]) => [key, key.replaceAll("_", " ")])));
  }
  card.append(disclosed("Create workspace backup", consoleForm(state, "lifecycle.backup.create", "Create backup", [
    {id: "name", label: "Backup name", maxLength: 80}
  ])));
  const backup = recentCommand(state, "lifecycle.backup.create");
  if (backup) card.append(consoleFields(backup, [["path", "Backup"], ["sha256", "Digest"]]));
  card.append(disclosed("Restore into a new workspace slot", consoleForm(state, "lifecycle.backup.restore", "Restore to new slot", [
    {id: "name", label: "Saved backup name", maxLength: 80},
    {id: "destination", label: "New slot name", maxLength: 80}
  ])));
  const restored = recentCommand(state, "lifecycle.backup.restore");
  if (restored) card.append(consoleFields(restored, [["path", "Restored workspace"], ["status", "Status"]]));
  card.append(disclosed("Export handoff metadata", consoleForm(state, "lifecycle.handoff.export", "Export handoff", [
    {id: "name", label: "Handoff name", maxLength: 80}
  ])));
  const handoff = recentCommand(state, "lifecycle.handoff.export");
  if (handoff) card.append(consoleFields(handoff, [["path", "Handoff"]]));
  const templates = consoleCard("Project brief template", "Keeps your existing brief.");
  templates.append(consoleAction("List templates", "lifecycle.templates.list", {}));
  const choices = list(recentCommand(state, "lifecycle.templates.list")?.templates);
  if (choices.length) templates.append(consoleForm(state, "lifecycle.templates.apply", "Apply template", [
    {id: "template", label: "Template", value: choices[0], options: choices.map((key) => [key, key])}
  ]));
  const applied = recentCommand(state, "lifecycle.templates.apply");
  if (applied) templates.append(consoleFields(applied, [["path", "Brief"], ["status", "Status"]]));
  return [card, templates];
}

function renderConsoleSettings(state) {
  const card = consoleCard("Execution and workspace settings");
  const links = element("div", null, "console-actions");
  links.append(pageLink("Execution approvals", "#inbox", "secondary-link"),
    pageLink("Provider readiness", "#capabilities", "secondary-link"),
    pageLink("Budgets", "#budgets", "secondary-link"));
  card.append(links);
  const authority = consoleCard("Execution authority");
  authority.append(consoleAction("Show authority and usage", "governance.status", {}));
  const report = recentCommand(state, "governance.status");
  const savedPolicy = recentCommand(state, "governance.policy");
  if (savedPolicy) authority.append(element("p", "Policy saved. Refresh authority and usage to see limits.", "subtle"));
  if (report) {
    authority.append(consoleFields(report.policy, [["mode", "Policy mode"], ["max_dispatches", "Dispatch limit"]]));
    const limits = report.policy?.limits;
    if (limits) authority.append(consoleFields(limits, [["cost_microusd", "Cost limit (µUSD)"], ["tokens", "Token limit"], ["wall_seconds", "Time limit (seconds)"], ["slots", "Worker slots"]]));
    authority.append(consoleFields(report.usage, [["unsettled", "Unsettled runs"], ["uncertain", "Uncertain runs"]]));
    for (const [key, label] of [["used", "Used"], ["reserved", "Reserved"]]) {
      if (report.usage?.[key]) {
        authority.append(element("h3", label), consoleFields(report.usage[key], [
          ["cost_microusd", "Cost (µUSD)"], ["tokens", "Tokens"], ["wall_seconds", "Time (seconds)"], ["slots", "Slots"]
        ]));
      }
    }
    if (report.policy?.mode === "propose" && !report.policy?.tools?.length) {
      const setup = consoleCard("Enable one offline fixture run", "Set the workspace policy to Approved with one fixture dispatch, one slot, 30 seconds, and zero cost and tokens. Each run still needs an exact grant.");
      setup.append(consoleAction("Apply offline fixture policy", "governance.policy", {
        mode: "approved", limits: {cost_microusd: 0, tokens: 0, wall_seconds: 30, slots: 1},
        tools: ["fixture"], max_dispatches: 1
      }));
      authority.append(setup);
    }
    authority.append(disclosed("Edit execution policy", renderPolicyEditor(state, report.policy)));
  }
  return [card, authority, renderRemoteMonitor(state), ...renderNotificationSettings(state)];
}

function renderPlanRuns(state, plan) {
  const parallel = consoleSection(state, "parallel");
  const execution = list(parallel?.executions).find((entry) => entry.id === plan.id && entry.digest === plan.digest);
  const cards = [];
  if (execution) {
    const card = consoleCard("Execution");
    card.append(consoleFields(execution, [["status", "State"], ["workers", "Worker limit"], ["updated_at", "Last recorded update"]]));
    card.append(consoleRows(list(execution.jobs), "No job updates yet.", (job) =>
      consoleRecord(job.id, [job.path, job.reason?.replaceAll("_", " ")].filter(Boolean).join(" · "), job.stalled ? "Stalled" : job.status)));
    const controls = element("div", null, "console-actions");
    if (execution.status === "running") controls.append(consoleAction("Pause dispatch", "parallel.pause", {plan_id: plan.id}));
    if (execution.status === "paused") controls.append(consoleAction("Resume dispatch", "parallel.resume", {plan_id: plan.id}));
    if (["running", "paused"].includes(execution.status)) {
      controls.append(disclosed("Cancellation options", consoleAction("Cancel and fence publication", "parallel.cancel", {plan_id: plan.id})));
    }
    card.append(controls);
    cards.push(card);
  }
  for (const job of list(plan.jobs)) {
    for (const attempt of list(job.attempts)) {
      const card = consoleCard("Verification");
      card.append(consoleFields(attempt, [["run_id", "Run"], ["status", "State"], ["sha256", "Candidate digest"]]));
      if (attempt.status === "awaiting_verification") {
        const run = list(execution?.jobs).find((item) => item.id === job.id && item.run_id === attempt.run_id);
        const transport = run && run.status === "awaiting_verification" ? "parallel.verify" : "planning.verify";
        const args = transport === "parallel.verify" ? {plan_id: plan.id, job_id: job.id}
          : {id: plan.id, job_id: job.id, run_id: attempt.run_id};
        card.append(consoleAction("Verify and publish artifact", transport, args, {primary: true}));
      }
      card.append(...list(attempt.checks).map((check) => consoleRecord(check.id || check.kind || "Acceptance check", check.message, check.status)));
      cards.push(card);
    }
  }
  if (list(plan.jobs).some((job) => job.receipt) && plan.status !== "artifact_changed") {
    cards.push(pageLink("View verified deliverables", "#deliverables"));
  }
  return cards;
}

function renderDeliverables(state) {
  const card = consoleCard("Plan artifacts");
  const artifacts = planCollection(state).flatMap((plan) =>
    list(plan.jobs).filter((job) => job.receipt).map(({id, receipt}) => ({plan, jobId: id, receipt})));
  card.append(consoleRows(artifacts, "No plan artifact has been verified yet.", ({plan, jobId, receipt}) => {
    const current = plan.status !== "artifact_changed" || receipt.current === true;
    const node = consoleCard(receipt.path);
    node.append(element("p", current ? "Verified artifact" : "Artifact changed. This receipt describes the earlier bytes.", "subtle"));
    node.append(consoleFields(receipt, [["sha256", "SHA-256"], ["run_id", "Run"], ["verifier", "Verifier"], ["verified_at", "Verified at"]]));
    node.append(...list(receipt.checks).map((check) => consoleRecord(check.id || check.kind || "Acceptance check", check.message, check.status)));
    const output = element("p", "", "subtle");
    output.setAttribute("role", "status");
    const copy = element("button", "Copy artifact path");
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(receipt.path);
        output.textContent = "Artifact path copied.";
      } catch {
        output.textContent = receipt.path;
      }
    });
    const preview = recentCommand(state, "planning.artifact", ({payload}) => payload.id === plan.id && payload.job_id === jobId);
    if (current) node.append(consoleAction("Open verified preview", "planning.artifact", {id: plan.id, job_id: jobId}));
    if (current && preview?.artifact?.sha256 === receipt.sha256 && typeof preview.preview === "string") {
      node.append(element("pre", preview.preview, "artifact-preview"));
      if (preview.truncated) node.append(element("p", "Preview limited to 4 KiB.", "subtle"));
    }
    node.append(copy, output);
    return node;
  }));
  return card;
}

function grantRecord(state, grant) {
  const card = consoleCard(grant.id);
  card.append(consoleFields(grant, [["status", "Decision"], ["fingerprint", "Fingerprint"], ["max_runs", "Maximum runs"], ["expires", "Expires"]]));
  card.append(consoleFields(grant.scope, [
    ["plan", "Plan"], ["digest", "Plan digest"], ["worker", "Worker"], ["tool", "Tool"], ["provider", "Provider"],
    ["model", "Model"], ["target", "Target"], ["effect", "Effect"], ["artifact", "Artifact"]
  ]));
  card.append(consoleFields(grant.estimate, Object.keys(grant.estimate || {}).map((key) => [key, key.replaceAll("_", " ")])));
  if (grant.scope?.provider === "local-tool") {
    const preview = state.history.findLast((row) => row.action === "tools.preview" && sameScope(row.result?.scope, grant.scope));
    if (preview) card.append(element("h3", "Reviewed tool inputs"),
      renderExactArguments(preview.payload.arguments));
    else card.append(element("p", "Open the original tool preview to review the exact arguments for this fingerprint.", "subtle"));
  }
  if (grant.status === "pending") {
    const expires = () => ({id: grant.id, fingerprint: grant.fingerprint, expires: planApprovalEnd()});
    card.append(element("p", "Grant approval expires in 30 minutes.", "subtle"),
      consoleAction("Approve execution grant", "governance.approve", expires, {primary: true}));
  }
  if (["pending", "approved"].includes(grant.status)) {
    card.append(disclosed("Revoke grant", consoleAction("Revoke execution grant", "governance.revoke", {id: grant.id})));
  }
  return card;
}

function renderInbox(state) {
  const governance = consoleSection(state, "governance");
  const grants = consoleCard("Execution decisions", "Review scope and limits before approving.");
  const allGrants = list(governance?.approvals);
  const focused = encodeURIComponent(consoleRoutePart(1));
  const selected = allGrants.find((grant) => encodeURIComponent(grant.id) === focused);
  if (focused) grants.append(pageLink("All execution decisions", "#inbox"));
  grants.append(consoleRows(focused ? (selected ? [selected] : []) : allGrants,
    governance?.available === false ? "Execution decisions are unavailable." : focused ? "This grant is unavailable." : "No execution grant requests.",
    (grant) => grantRecord(state, grant)));
  const questions = consoleCard("Project questions");
  questions.append(consoleRows(list(governance?.questions), "No questions recorded.", (question) => {
    const card = consoleCard(question.question);
    card.dataset.orbitQuestion = question.id;
    if (question.answer) card.append(element("p", question.answer));
    else card.append(consoleForm(state, "governance.answer", "Post answer", [
      {id: "answer", label: "Your answer", multiline: true, maxLength: 1000}
    ], (values) => ({id: question.id, ...values})));
    return card;
  }));
  questions.append(disclosed("Record a project question", consoleForm(state, "governance.question", "Add question", [
    {id: "question", label: "Question", multiline: true, maxLength: 1000}
  ], (values) => ({id: `question-${crypto.randomUUID()}`, ...values}))));
  const updates = consoleCard("Run notifications");
  const notifications = recentCommand(state, "parallel.notifications");
  updates.append(consoleAction("Show run notifications", "parallel.notifications", {limit: 25}));
  if (notifications) {
    updates.append(consoleRows(list(notifications.notifications), "No run notifications on this page.", (row) =>
      consoleRecord(row.plan_id, [row.job, row.reason?.replaceAll("_", " "), row.at && at(row.at)].filter(Boolean).join(" · "), row.status)));
    if (notifications.has_more) updates.append(consoleAction("Next notifications", "parallel.notifications", {limit: 25, after: notifications.cursor}));
  }
  return [grants, questions, updates];
}

function renderKnowledge(state) {
  const memory = consoleSection(state, "memory");
  const card = consoleCard("Search project knowledge", "Search approved records and sources.");
  if (memory?.available) {
    card.append(consoleFields(memory, [["active", "Active records"], ["proposed", "Proposed decisions"]]));
  }
  card.append(consoleForm(state, "memory.search", "Search", [
    {id: "query", label: "Search terms", maxLength: 240}
  ]));
  const result = recentCommand(state, "memory.search");
  if (result) {
    const groups = list(result.groups);
    card.append(consoleRows(groups, "No matching project knowledge.", (group) => {
      const section = consoleCard(group.key, group.status === "conflict" ? "Conflicting current records" : "");
      for (const record of list(group.records)) {
        const row = consoleRecord(record.kind, record.excerpt || record.text || "", record.status);
        const citation = record.citation || record.source;
        if (citation) row.firstElementChild.append(element("code", citation.line ? `${citation.path}:${citation.line}` : citation.path));
        section.append(row);
      }
      return section;
    }));
    if (result.truncated) card.append(element("p", "Showing the first matching records. Narrow the search for more specific results.", "subtle"));
  }
  card.append(disclosed("Add a project note", consoleForm(state, "memory.add", "Save note", [
    {id: "key", label: "Topic ID", placeholder: "release-checklist", maxLength: 80}, {id: "text", label: "Note", maxLength: 4000, multiline: true}
  ], (values) => ({id: `note-${crypto.randomUUID()}`, kind: "knowledge", ...values}))));
  return card;
}

function sameScope(left, right) {
  const keys = Object.keys(left || {});
  return keys.length > 0 && keys.length === Object.keys(right || {}).length
    && keys.every((key) => left[key] === right[key]);
}

function renderExecutionAuthorization(state, plan) {
  const card = consoleCard("Authorize execution");
  const preview = recentCommand(state, "parallel.preview", ({payload, result}) =>
    payload.plan_id === plan.id && list(result?.jobs).every(({scope}) => scope?.digest === plan.digest));
  const execution = list(consoleSection(state, "parallel")?.executions).find((record) =>
    record.id === plan.id && record.digest === plan.digest);
  if (plan.status === "completed") return consoleCard("Execution complete", "See the receipt in Deliverables.");
  if (!preview) {
    card.append(consoleAction("Review execution scope", "parallel.preview", {plan_id: plan.id}, {primary: true}),
      pageLink("Check execution policy in Settings", "#settings"));
    return card;
  }
  const inbox = list(consoleSection(state, "governance")?.approvals);
  const grants = {};
  for (const job of list(preview.jobs)) {
    const {scope, estimate} = job;
    const row = consoleCard(job.id);
    row.append(consoleFields(scope, [["target", "Target"], ["effect", "Effect"], ["provider", "Provider"],
      ["worker", "Worker"], ["model", "Model"]]));
    row.append(consoleFields(estimate, [["cost_microusd", "Estimated cost (µUSD)"], ["tokens", "Tokens"],
      ["wall_seconds", "Time (seconds)"], ["slots", "Worker slots"]]));
    const matching = inbox.filter((item) => sameScope(scope, item.scope) && sameScope(estimate, item.estimate));
    const grant = matching.find((item) => item.status === "approved" && Date.parse(item.expires) > Date.now())
      || matching.find((item) => item.status === "pending");
    if (grant?.status === "approved") {
      grants[job.id] = grant.id;
      row.append(element("p", `Execution grant approved until ${at(grant.expires)}.`, "subtle"));
    } else if (grant) {
      row.append(pageLink("Review execution grant in Inbox", "#inbox", "console-primary-link"));
    } else {
      const requestGrant = () => ({id: `grant-${crypto.randomUUID()}`, scope, estimate, max_runs: 1});
      row.append(consoleAction("Request execution grant", "governance.request", requestGrant, {primary: true}));
    }
    card.append(row);
  }
  if (Object.keys(grants).length === list(preview.jobs).length && Object.keys(grants).length > 0) {
    const enabled = !execution || execution.status === "running";
    const ready = !execution || list(execution.jobs).some((job) => job.status === "queued");
    if (enabled && ready) card.append(consoleAction(execution ? "Run next job" : "Execute approved work",
      "parallel.execute", {plan_id: plan.id, grants, workers: 1, wait: true}, {primary: true}));
  }
  return card;
}

function plannedTaskRows(state) {
  const executions = list(consoleSection(state, "parallel")?.executions);
  return planCollection(state).flatMap((plan) => {
    const run = executions.find((item) => item.id === plan.id && item.digest === plan.digest);
    const fresh = plan.status !== "artifact_changed";
    const states = new Map();
    for (const job of list(plan.jobs)) {
      const observed = list(run?.jobs).find((entry) => entry.id === job.id)?.status;
      const verified = fresh && job.receipt;
      const candidate = observed === "awaiting_verification" || list(job.attempts).some((attempt) => attempt.status === "awaiting_verification");
      states.set(job.id, verified || candidate ? "completed" : observed === "running" ? "assigned" : "pending");
      states.set(job.verification_task, verified ? "completed" : candidate ? "ready" : "blocked");
    }
    return list(plan.tasks).map((task) => ({...task, planId: plan.id, id: `${plan.id}/${task.id}`,
      dependencies: list(task.dependencies).map((id) => `${plan.id}/${id}`), status: states.get(task.id) || "pending"}));
  });
}

function renderExecutionMetrics(state) {
  const card = consoleCard("Execution activity", "Today in UTC.");
  card.append(consoleAction("Show daily metrics", "parallel.summary", {timezone: "UTC"}));
  const result = recentCommand(state, "parallel.summary");
  if (result) {
    card.append(consoleFields(result, [["date", "Date"], ["dispatched_jobs", "Dispatched jobs"],
      ["mean_queue_seconds", "Mean queue time (seconds)"], ["cost_microusd", "Recorded cost (µUSD)"],
      ["tokens", "Recorded tokens"]]));
    card.append(consoleFields(result.job_transitions, Object.keys(result.job_transitions || {}).map((key) => [key, key.replaceAll("_", " ")])));
  }
  return card;
}

function renderRevisionImpact(diff) {
  const group = element("div", null, "console-rows");
  for (const [field, value] of Object.entries(diff)) {
    if (Array.isArray(value)) {
      group.append(consoleRecord(field.replaceAll("_", " "), value.length ? value.map((row) =>
        typeof row === "string" ? row : row.id || row.task_id || row.job_id || row.reason).filter(Boolean).join(" · ") : "None"));
    } else if (typeof value === "number" || typeof value === "string") {
      group.append(consoleRecord(field.replaceAll("_", " "), String(value)));
    }
  }
  return group;
}

function renderPolicyEditor(state, policy) {
  const modes = [["observe", "Observe"], ["propose", "Propose"], ["approved", "Approved"], ["unattended", "Unattended"]];
  const limit = (id, label) => ({id, label, type: "number", value: String(policy.limits?.[id] ?? 0)});
  const group = element("div", null, "console-rows");
  group.append(element("p", "Updating policy limits or allowed tools supersedes prior grants. Work still requires a matching grant.", "subtle"));
  const form = consoleForm(state, "governance.policy", "Apply reviewed policy", [
    {id: "mode", label: "Autonomy mode", options: modes, value: policy.mode},
    {id: "tools", label: "Allowed tool IDs", value: list(policy.tools).join(", "), required: false,
      placeholder: "fixture, provider, mcp-tool, plugin-tool"},
    limit("cost_microusd", "Cost limit (µUSD)"), limit("tokens", "Token limit"),
    limit("wall_seconds", "Time limit (seconds)"), limit("slots", "Worker slots"),
    {id: "max_dispatches", label: "Dispatch limit", type: "number", value: String(policy.max_dispatches ?? 0)}
  ], ({mode, tools, max_dispatches, ...limits}) => ({
    mode, max_dispatches: Number(max_dispatches),
    tools: tools ? [...new Set(tools.split(",").map((id) => id.trim()).filter(Boolean))] : [],
    limits: Object.fromEntries(Object.entries(limits).map(([key, value]) => [key, Number(value)]))
  }));
  for (const input of form.querySelectorAll('input[type="number"]')) { input.min = "0"; input.step = "1"; }
  group.append(form);
  return group;
}


const evidenceReads = new Set(["intelligence.search", "intelligence.advise", "intelligence.reuse",
  "intelligence.context-pack", "intelligence.resolve-pack", "intelligence.impact", "memory.search",
  "memory.context", "memory.resume", "memory.export-preview", "memory.export"]);

function evidenceMutation(action) {
  return /^(intelligence|memory|repository|lifecycle)\./.test(action) && !evidenceReads.has(action)
    && !["repository.inspect", "repository.show", "repository.list", "repository.pr", "lifecycle.diagnostics",
      "lifecycle.onboarding.status", "lifecycle.templates.list", "lifecycle.templates.show",
      "intelligence.list", "intelligence.status", "intelligence.performance", "memory.list", "memory.status",
      "memory.workflow-preview"].includes(action);
}

function evidenceFingerprint(data) {
  return JSON.stringify([data?.project_id, data?.intelligence, data?.memory]);
}

function clearEvidenceViews(state) {
  state.evidenceEpoch = (state.evidenceEpoch || 0) + 1;
  if (!state.evidenceViews?.length) return;
  state.evidenceViews = [];
  state.evidenceVersion = (state.evidenceVersion || 0) + 1;
}

function storeEvidenceView(state, epoch, entry) {
  if (epoch !== (state.evidenceEpoch || 0)) return false;
  const replacing = ["intelligence.search", "intelligence.advise"].includes(entry.action)
    ? ["intelligence.search", "intelligence.advise"] : [entry.action];
  state.evidenceViews = [...list(state.evidenceViews).filter(({action}) => !replacing.includes(action)),
    {...entry, checkedAt: Date.now()}];
  state.evidenceVersion = (state.evidenceVersion || 0) + 1;
  return true;
}

function latestEvidenceView(state, actions, matches = () => true) {
  return list(state.evidenceViews).findLast((row) => actions.includes(row.action) && matches(row));
}

async function refreshEvidenceViews(state, read) {
  if (state.reevaluatingEvidence || route()[0] !== "knowledge" || !writeToken(state)) return;
  const views = list(state.evidenceViews).filter(({checkedAt, action}) =>
    !["memory.export", "memory.export-preview"].includes(action) && Date.now() - checkedAt >= 4000);
  if (!views.length) return;
  state.reevaluatingEvidence = true;
  const epoch = state.evidenceEpoch || 0;
  try {
    for (const prior of views) {
      if (state !== currentConsole() || route()[0] !== "knowledge" || epoch !== (state.evidenceEpoch || 0)) break;
      let result;
      try { result = await read(state, prior.action, prior.payload); } catch { result = null; }
      if (state !== currentConsole() || route()[0] !== "knowledge" || epoch !== (state.evidenceEpoch || 0)) break;
      if (!result) {
        if (!state.evidenceViews.includes(prior)) continue;
        state.evidenceViews = state.evidenceViews.filter((row) => row !== prior);
        state.evidenceVersion = (state.evidenceVersion || 0) + 1;
        renderCommandCenter("knowledge");
      } else if (state.evidenceViews.includes(prior)) {
        const changed = JSON.stringify(result) !== JSON.stringify(prior.result);
        prior.checkedAt = Date.now();
        if (changed) {
          prior.result = result;
          state.evidenceVersion = (state.evidenceVersion || 0) + 1;
          renderCommandCenter("knowledge");
        }
      }
    }
  } finally {
    state.reevaluatingEvidence = false;
  }
}
