"use strict";

const pages = {
  workspace: ["Project"],
  onboarding: ["Guided setup"],
  overview: ["Home: detailed metrics"],
  orchestrator: ["Goals", "State a goal, review the plan, and pause or resume it any time."],
  portfolio: ["Portfolio", "Progress across enrolled workspaces."],
  sessions: ["Sessions"],
  marketplace: ["Marketplace", "Review integration access before use."],
  review: ["Review", "Candidate changes and independent checks."],
  projects: ["Projects"],
  agents: ["Agents"],
  capabilities: ["Capabilities"],
  knowledge: ["Knowledge", "Search records and their sources."],
  inbox: ["Inbox"],
  deliverables: ["Results"],
  settings: ["Settings"],
  missions: ["Missions"],
  tasks: ["Tasks"],
  queue: ["Queue"],
  automation: ["Automation"],
  activity: ["Agent activity"],
  desktop: ["Desktop sync"],
  blockers: ["Blockers"],
  recovery: ["Recovery", "Proposals and dispatches that need reconciliation."],
  evidence: ["Evidence"],
  budgets: ["Budgets"]
};
const labels = {
  completed: "Completed", stale: "Stale heartbeat", assigned: "Assigned",
  ready: "Ready", blocked: "Waiting", pending: "Pending", queued: "Queued", review: "Review",
  failed: "Failed", dispatching: "Dispatching", dispatched: "Dispatched"
};
const serviceLabels = { not_started: "Not started", current: "Current", stale: "Stale", stopped: "Stopped" };
const byId = (id) => document.getElementById(id);
const list = (value) => Array.isArray(value) ? value : [];
const text = (value, fallback = "—") => value == null || value === "" ? fallback : String(value);
const at = (value) => {
  const date = new Date(value);
  return value && Number.isFinite(date.valueOf())
    ? date.toISOString().replace("T", " ").replace(/\.\d{3}Z$/, " UTC")
    : "Unobserved";
};

let snapshot = null;
let snapshotReceivedAt = null;
let snapshotReadFailed = false;
let snapshotFault = "";
let observationTimer = null;
let pending = null;
let selectedProject = "";
let hostProject = "";
let projectDirectory = [];
let detail = null;
let detailTrigger = null;

function element(tag, value, style) {
  const node = document.createElement(tag);
  if (value != null) node.textContent = value;
  if (style) node.className = style;
  return node;
}

function action(label, handler) {
  const button = element("button", label, "link-button");
  button.type = "button";
  button.addEventListener("click", () => handler(button));
  return button;
}

const badgeTones = {
  success: new Set(["active", "approved", "available", "completed", "connected", "current", "healthy", "live", "passed", "ready", "verified"]),
  warning: new Set(["awaiting_review", "blocked", "clarifying", "held", "needs_input", "open", "paused", "pending", "review", "stale", "uncertain"]),
  danger: new Set(["denied", "error", "failed", "rejected", "revoked"]),
  info: new Set(["assigned", "dispatched", "dispatching", "queued", "recorded", "running", "starting"])
};

function badge(key, label = labels[key] || text(key)) {
  const node = element("span", label, "pill");
  const status = typeof key === "string" ? key.trim().toLowerCase().replace(/[ -]+/g, "_") : "";
  node.dataset.tone = Object.keys(badgeTones).find((tone) => badgeTones[tone].has(status)) || "neutral";
  if (Object.hasOwn(labels, key)) node.classList.add(key);
  return node;
}

const sessionTypes = new Map([
  ["research", "Research"], ["build", "Build"], ["design", "Design"], ["review", "Review"],
  ["test", "Test"], ["documentation", "Documentation"], ["orchestrator", "Orchestrator"]
]);

function sessionTypeBadge(type) {
  const label = sessionTypes.get(type) || "Unclassified";
  const node = element("span", label, "pill session-type");
  node.dataset.type = sessionTypes.has(type) ? type : "unknown";
  node.setAttribute("aria-label", `Session type: ${label}`);
  return node;
}

function appendTaskType(container, task, session) {
  const type = session?.session_type || task.session_type || (!session && !task.queue_session && task.role);
  if (type || task.queue_session || session) container.append(sessionTypeBadge(type));
}

function displayState(value) {
  return typeof value === "string" && value
    ? value.replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase())
    : "Unknown";
}

function sourceLabel(value) {
  return {codex_desktop: "Codex Desktop", codex_app_server: "Codex App Server",
    codex_app_server_stdio: "Codex App Server (stdio)", mixed: "Mixed Codex sources"}[value]
    || displayState(value);
}

function providerLabel(provider) {
  const labels = {
    "claude-subscription": "Claude Code (subscription)",
    "codex-subscription": "Codex (subscription)",
    ollama: "Ollama",
    lmstudio: "LM Studio"
  };
  return Object.hasOwn(labels, provider) ? labels[provider] : null;
}

function providerFields(record, fallback) {
  const id = record?.provider ?? record?.host_receipt?.provider ?? fallback?.provider;
  const provider = providerLabel(id);
  const model = record?.model ?? (id === fallback?.provider ? fallback?.model : null);
  const fields = [];
  if (provider) fields.push(["Provider", provider]);
  if (provider && typeof model === "string" && model) fields.push(["Requested model", model]);
  return fields;
}

function reasonText(value) {
  if (typeof value !== "string" || !value) return null;
  return /^[a-z0-9_]+$/.test(value) ? displayState(value) : value;
}

function seconds(value) {
  return Number.isFinite(value) && value >= 0 ? `${Math.floor(value)} s` : "Unavailable";
}

function heartbeatAge(lastTick, observed) {
  if (!lastTick || !observed) return "Unavailable";
  return seconds(Math.floor((Date.parse(observed) - Date.parse(lastTick)) / 1000));
}

function servicePanel() {
  const panel = byId("service-status");
  panel.replaceChildren();
  panel.hidden = !snapshot?.service;
  if (panel.hidden) return;
  const service = snapshot.service;
  const freshness = element("div", null, "service-reading");
  freshness.append(element("h2", "Service heartbeat"),
    badge(service.status === "current" ? "ready" : service.status === "stale" ? "stale" : "pending",
      serviceLabels[service.status] || displayState(service.status)),
    element("span", service.mode ? `${displayState(service.mode)} mode` : "Mode unavailable", "subtle"));
  const times = element("div", null, "record-lines");
  times.append(element("p", `Last tick ${at(service.last_tick_at)} · Age ${heartbeatAge(service.last_tick_at, snapshot.observed_at)}`, "service-time"),
    element("p", `Interval ${seconds(service.interval_seconds)} · Task stale after ${seconds(service.stale_after_seconds)}`, "service-time"));
  if (service.observed_at && service.observed_at !== snapshot.observed_at) {
    times.append(element("p", `Service observed ${at(service.observed_at)}`, "service-time"));
  }
  panel.append(freshness, times);
  panel.className = "panel service-bar";
}

function hostSyncPanel() {
  const panel = byId("host-sync");
  panel.replaceChildren();
  const sync = snapshot?.host_sync;
  panel.hidden = !sync;
  if (!sync) return;

  const threads = hostThreads(sync);
  const all = threads.length ? coverage(threads) : sync;
  const state = threads.length ? coverageState(all) : snapshotReadFailed ? "stale" : sync.state;
  const status = element("div", null, "service-reading");
  const color = {current: "ready", stale: "stale", partial: "blocked"}[state] || "pending";
  const label = state === "notLoaded" ? "No loaded chats" : displayState(state);
  status.append(element("h2", "Codex host sync"), badge(color, label));
  const sourceState = runtimeSourceState(sync);
  const sourceLabelText = sourceState === "continuous" && sync.continuous_source
    ? `Continuous · ${sourceLabel(sync.continuous_source)}` : displayState(sourceState);
  const details = element("div", null, "record-lines");
  details.append(element("p", `${snapshotReadFailed ? "Last reported background source" : "Background source"} ${sourceLabelText}`, "service-time"));
  if (sync.registered === 0) details.append(element("p", "No registered chats.", "service-time"));
  else if (Number.isInteger(all.current) || Number.isInteger(all.fresh)) {
    details.append(element("p", coverageLabel({...all, current: all.current ?? all.fresh}), "service-time"));
  }
  if (sync.desktop) {
    const desktop = threads.length ? coverage(threads.map((thread) => thread.source === "codex_desktop"
      ? thread : {state: "unobserved"})) : null;
    const desktopState = desktop ? coverageState(desktop) : sync.desktop.state;
    const summary = desktopState === "notLoaded" ? "No loaded chats" : displayState(desktopState);
    const sample = sync.desktop.last_observed_at ? ` · Last sample ${at(sync.desktop.last_observed_at)}` : "";
    details.append(element("p", `Desktop observations ${summary}${sample}`, "service-time"));
  }
  if (sync.activity && (!sync.activity.project_id || sync.activity.project_id === snapshot.project?.id)) {
    const counts = activityCounts(sync.activity);
    const summary = sync.activity.registered ? ` · ${counts.current} of ${sync.activity.registered} current reads` : "";
    details.append(element("p", `Persisted activity ${activityPollLabel(sync.activity)}${summary}`, "service-time"));
  }
  const link = element("a", "Sync details", "subtle");
  link.href = "#desktop";
  details.append(link);
  panel.append(status, details);
  panel.className = "panel service-bar";
}

function taskStatus(task) {
  if (task.status === "completed") return "completed";
  if (task.status === "assigned") return task.stale ? "stale" : "assigned";
  if (task.ready === true) return "ready";
  if (task.status === "pending" && task.ready === false) return "blocked";
  return task.status;
}

function section(title, contents, empty) {
  const panel = element("section", null, "panel");
  const header = element("div", null, "panel-heading");
  header.append(element("h2", title));
  panel.append(header, ...(contents.length ? contents : [element("p", empty, "empty")]));
  return panel;
}

function record(titleNode, description, status) {
  const row = element("div", null, "record");
  const title = element("div");
  title.append(titleNode);
  if (description) title.append(element("p", description, "subtle"));
  row.append(title);
  if (status) row.append(status);
  return row;
}

function titleOf(task) {
  return text(task.title, task.id);
}

function taskButton(task) {
  return action(titleOf(task), (button) => openDetail("task", task.id, button));
}

function workstreamButton(stream) {
  return action(text(stream.name, stream.id), (button) => openDetail("stream", stream.id, button));
}

function renderMetrics(tasks, streams) {
  const taskBlockers = tasks.filter((task) => ["stale", "blocked"].includes(taskStatus(task))).length;
  const workstreamBlockers = streams.filter((stream) => authoredQuestions(stream).length
    || hostObservation(workstreamHostObservation(stream)).attention).length;
  const chatBlockers = extraChats(streams).filter((thread) => hostObservation(thread).attention).length;
  const queueBlockers = list(snapshot.queue).filter((item) => item.status === "blocked" || item.status === "uncertain").length;
  const metrics = [
    ["Ready", tasks.filter((task) => taskStatus(task) === "ready").length, "#tasks/ready"],
    ["Assigned", tasks.filter((task) => task.status === "assigned").length, "#tasks/assigned"],
    ["Needs attention", taskBlockers + workstreamBlockers + chatBlockers + queueBlockers, "#blockers"],
    ["Completed", tasks.filter((task) => taskStatus(task) === "completed").length, "#tasks/completed"]
  ];
  byId("metrics").replaceChildren(...metrics.map(([label, count, href]) => {
    const link = element("a", null, "metric");
    link.href = href;
    link.append(element("strong", String(count)), element("span", label));
    return link;
  }));
}

function filteredTasks(tasks, search, filter) {
  return tasks.filter((task) => {
    return taskBoardMatches(task, search, filter);
  });
}

function renderTasks() {
  if (!snapshot) return;
  const tasks = list(snapshot.tasks);
  const visible = filteredTasks(tasks, byId("search").value.trim().toLowerCase(), byId("status-filter").value);
  byId("task-count").textContent = `${visible.length} of ${tasks.length} tasks`;
  const root = byId("task-list");
  if (!visible.length) {
    root.replaceChildren(element("p", tasks.length ? "No tasks match these filters." : "No tasks are recorded in this workspace.", "empty"));
    return;
  }
  const header = element("div", null, "row head");
  header.setAttribute("aria-hidden", "true");
  header.append(element("span", "Task"), element("span", "Status"), element("span", "Agent or dependencies", "row-meta"));
  const rows = visible.map((task) => {
    const row = element("div", null, "row");
    const name = element("div");
    name.append(taskButton(task));
    if (task.title && task.title !== task.id) name.append(element("span", task.id, "subtle"));
    const count = list(task.dependencies).length;
    let context = task.agent;
    if (!task.agent && count) context = `${count} ${count === 1 ? "dependency" : "dependencies"}`;
    row.append(name, badge(taskStatus(task)));
    if (context) row.append(element("span", context, "row-meta subtle"));
    return row;
  });
  root.replaceChildren(header, ...rows);
}

function extraChats(streams) {
  const workstreamThreads = new Set(streams.map((stream) => stream.thread_ref));
  return hostThreads().filter((thread) => !workstreamThreads.has(thread.thread_id));
}

function sampledTransition(transition) {
  if (!transition?.before?.observed_at || !transition?.after?.observed_at) return null;
  const label = (point) => [displayState(point.status), ...list(point.flags)].join(" · ");
  const {before, after} = transition;
  return `Recorded change between ${label(before)} at ${at(before.observed_at)} and ${label(after)} at ${at(after.observed_at)}`;
}

function activity(tasks, streams) {
  const assignments = tasks.filter((task) => task.status === "assigned").map((task) => record(
    taskButton(task), `${text(task.agent, "Unreported agent")} · Heartbeat ${at(task.heartbeat_at)}`, badge(taskStatus(task))
  ));
  const workstreams = streams.map((stream) => desktopThreadRecord(workstreamHostObservation(stream), streams));
  const assignedAgents = new Set(tasks.filter((task) => task.status === "assigned").map((task) => task.agent));
  const registered = list(snapshot.agents)
    .filter((agent) => !assignedAgents.has(agent.id))
    .map((agent) => record(element("h3", text(agent.name, agent.id)), "No active assignment observed"));
  const group = element("div", null, "group");
  group.append(section("Active assignments", assignments, "No active assignments recorded."),
    section("Workstreams", workstreams, "No coordination registry is available."));
  if (registered.length) group.append(section("Registered agents", registered));
  const chats = extraChats(streams);
  if (chats.length) group.append(section("Registered Codex chats", chats.map((thread) => desktopThreadRecord(thread, streams))));
  return group;
}

function authoredQuestions(stream) {
  return list(stream.questions).map((question) => typeof question === "string" ? question
    : text(question?.question || question?.title || question?.text, "Open question"))
    .filter((label) => !["Codex thread is waiting for user input.", "Codex thread is waiting for approval."].includes(label)
      && !label.startsWith("Codex thread flag:"));
}

function blockers(tasks, streams) {
  const blocked = tasks.filter((task) => ["blocked", "stale"].includes(taskStatus(task))).map((task) => record(
    taskButton(task),
    task.stale ? `Last heartbeat ${at(task.heartbeat_at)}` : "Prerequisite work is incomplete.",
    badge(taskStatus(task))
  ));
  const questions = streams.flatMap((stream) => authoredQuestions(stream).map((question) => record(
    workstreamButton(stream), question
  )));
  const observations = [...streams.map(workstreamHostObservation), ...extraChats(streams)];
  const staleThreads = observations.filter((thread) => hostObservation(thread).stale)
    .map((thread) => desktopThreadRecord(thread, streams));
  const dispatches = list(snapshot.queue).filter((item) => item.status === "blocked" || item.status === "uncertain");
  const group = element("div", null, "group");
  group.append(section("Tasks needing attention", blocked, "No dependency waits or stale assignments observed."),
    section("Workstream questions", questions, "No open questions recorded."));
  if (staleThreads.length) group.append(section("Stale chat observations", staleThreads));
  const chats = observations.filter((thread) => hostObservation(thread).attention);
  if (chats.length) group.append(section("Codex chats needing attention", chats.map((thread) => desktopThreadRecord(thread, streams))));
  if (dispatches.length) group.append(section("Dispatch blockers", dispatches.map(queueRecord)));
  return group;
}

function queueRecord(item) {
  const description = element("div", null, "record-lines");
  const provider = providerLabel(item.provider ?? item.host_receipt?.provider);
  const metadata = [`Task ${text(item.task)}`, provider, `Updated ${at(item.updated_at)}`].filter(Boolean);
  description.append(element("p", metadata.join(" · "), "subtle"));
  if (item.reason) description.append(element("p", item.reason, "subtle"));
  const title = element("div");
  title.append(action(item.id, (button) => openDetail("queue", item.id, button)), description);
  const attention = ["blocked", "uncertain"].includes(item.status);
  return record(title, null, badge(attention ? "blocked" : item.status, displayState(item.status)));
}

function queue() {
  const rows = list(snapshot.queue);
  const service = snapshot.service;
  const availability = service?.execution_available;
  const label = availability === true ? "Execution available"
    : availability === false ? "Execution unavailable" : "Execution availability unreported";
  const entries = section("Dispatch queue", rows.map(queueRecord),
    Array.isArray(snapshot.queue) ? "No dispatch requests recorded." : "Queue data is unavailable.");
  const group = element("div");
  if (service) {
    const reason = reasonText(service.execution_reason);
    const description = reason ? `${label} · ${reason}` : label;
    group.append(element("p", description, "availability"));
  }
  group.append(entries);
  return group;
}

function automationPlans() {
  const automation = snapshot.automation;
  return Array.isArray(automation) ? automation : automation?.plans;
}

function planStatus(plan) {
  if (plan.status) return plan.status;
  const jobs = list(plan.jobs);
  if (jobs.length && jobs.every((job) => job.status === "verified")) return "completed";
  if (!plan.expires) return "awaiting_approval";
  return Date.parse(plan.expires) <= Date.parse(snapshot.observed_at) ? "expired" : "approved";
}

function jobBadge(job) {
  const color = {verified: "completed", dispatch: "ready", ready: "ready", dispatching: "assigned",
    verification_failed: "blocked", dependencies_incomplete: "blocked", waiting_dependencies: "blocked",
    uncertain: "stale", expired: "blocked"}[job.status] || "pending";
  const label = {dispatch: "Ready to dispatch", verify: "Ready to verify"}[job.status] || displayState(job.status);
  return badge(color, label);
}

function automation() {
  const plans = automationPlans();
  const rows = list(plans).map((plan) => {
    const jobs = list(plan.jobs);
    const title = action(plan.id, (button) => openDetail("plan", plan.id, button));
    const ready = jobs.filter((job) => ["ready", "dispatch"].includes(job.status) || job.ready === true).length;
    const verified = jobs.filter((job) => job.status === "verified").length;
    return record(title, `${jobs.length} jobs · ${ready} ready · ${verified} verified`,
      badge(planStatus(plan), displayState(planStatus(plan))));
  });
  return section("Automation plans", rows, Array.isArray(plans)
    ? "No automation plans recorded for this project." : "Automation data is unavailable.");
}

function recovery(tasks) {
  const proposals = list(snapshot.service?.proposals).map((proposal) => {
    const task = tasks.find((item) => item.id === proposal.task_id);
    const title = task ? taskButton(task) : element("h3", text(proposal.task_id, displayState(proposal.kind)));
    const description = element("div", null, "record-lines");
    description.append(element("p", displayState(proposal.kind), "subtle"));
    if (proposal.reason) description.append(element("p", proposal.reason, "subtle"));
    if (proposal.heartbeat_at) description.append(element("p", `Last heartbeat ${at(proposal.heartbeat_at)}`, "subtle"));
    if (proposal.on_confirmed_abandonment) {
      description.append(element("p", `After confirming abandonment: ${displayState(proposal.on_confirmed_abandonment)}`, "subtle"));
    }
    const entry = element("div");
    entry.append(title, description);
    return record(entry, null, badge("pending", "Advisory"));
  });
  const uncertain = list(snapshot.queue).filter((item) => item.status === "uncertain");
  const group = element("div", null, "group");
  group.append(section("Recovery proposals", proposals,
    Array.isArray(snapshot.service?.proposals) ? "No recovery proposals recorded." : "Recovery proposals are unavailable."),
  section("Uncertain dispatches", uncertain.map(queueRecord),
    Array.isArray(snapshot.queue) ? "No uncertain dispatches recorded." : "Queue data is unavailable."));
  return group;
}

function evidence(tasks, releases) {
  const artifacts = tasks.flatMap((task) => list(task.evidence).map((item) => record(
    taskButton(task), text(item.path, "Artifact path unavailable")
  )));
  const recorded = releases.map((release) => record(
    action(release.id, (button) => openDetail("release", release.id, button)),
    `Recorded ${at(release.released_at)} · ${list(release.tasks).length} tasks`
  ));
  const group = element("div", null, "group");
  group.append(section("Task artifacts", artifacts, "No task artifacts were supplied by this read model."),
    section("Release receipts", recorded, "No releases recorded."));
  return group;
}

function budgets() {
  const rows = list(snapshot.budgets).map((budget) => {
    const unit = budget.unit ? ` ${budget.unit}` : "";
    const usage = budget.used == null ? "Usage unavailable" : `${budget.used}${unit} used`;
    const reserved = budget.reserved == null ? null : `${budget.reserved}${unit} reserved`;
    const limit = budget.limit == null ? "Limit unavailable" : `${budget.limit}${unit} limit`;
    return record(element("h3", text(budget.label, budget.id)), [usage, reserved, limit].filter(Boolean).join(" · "));
  });
  return section("Budget usage", rows, Array.isArray(snapshot.budgets)
    ? "No budget records for this project." : "Budget telemetry is unavailable for this workspace.");
}

function addFields(container, fields) {
  const definition = element("dl");
  for (const [key, value] of fields) definition.append(element("dt", key), element("dd", text(value)));
  container.append(definition);
}

function addList(container, title, items, empty) {
  container.append(element("h3", title));
  if (!items.length) {
    container.append(element("p", empty, "subtle"));
    return;
  }
  const collection = element("ul");
  for (const node of items) {
    const item = element("li");
    item.append(node);
    collection.append(item);
  }
  container.append(collection);
}

function paintPlan(body, plan, tasks) {
  addFields(body, [["Plan", plan.id], ["Status", displayState(planStatus(plan))], ["Digest", plan.digest],
    ...providerFields(plan), ["Approval expires", plan.expires ? at(plan.expires) : null]]);
  const jobs = list(plan.jobs);
  for (const job of jobs) {
    const section = element("section", null, "job-detail");
    const header = element("div", null, "service-reading");
    header.append(element("h3", text(job.id, job.task)), jobBadge(job));
    section.append(header);
    const request = list(snapshot.queue).find((row) => row.id === job.queue_id);
    const task = tasks.find((row) => row.id === job.task);
    const receipt = verifiedJobReceipt(plan, job, task, request);
    addFields(section, [["Task", job.task], ["Agent", job.agent], ["Reason", reasonText(job.reason)],
      ...providerFields(job, request || plan),
      ["Dependencies", list(job.dependencies).join(", ")], ["Waiting on", list(job.dependency_blockers).join(", ")],
      ["Queue item", job.queue_id], ["Run ID", receipt?.run_id || job.run_id || request?.run_id],
      ["Expected digest", job.expected_sha256],
      [receipt ? "Verified result digest" : "Result digest",
        resultDigest({result_sha256: receipt?.sha256}) || resultDigest(job) || resultDigest(request)]]
      .filter(([, value]) => value != null && value !== ""));
    if (task) section.append(taskButton(task));
    if (request) section.append(action(`View queue item ${request.id}`, (button) => openDetail("queue", request.id, button)));
    body.append(section);
  }
  if (!jobs.length) body.append(element("p", "No jobs supplied.", "subtle"));
}

function verifiedJobReceipt(plan, job, task, request) {
  if (job.status !== "verified" || task?.status !== "completed" || !job.queue_id) return null;
  const knownRun = job.run_id || request?.run_id;
  return list(task.evidence).map((item) => item.automation).find((receipt) =>
    receipt?.project === snapshot.project.id && receipt.plan === plan.id && receipt.digest === plan.digest
    && receipt.job === job.id && receipt.task === task.id && receipt.queue_id === job.queue_id
    && receipt.run_id && (!knownRun || receipt.run_id === knownRun)
    && resultDigest({result_sha256: receipt.sha256})) || null;
}

function resultDigest(item) {
  const digest = item?.result_sha256 ?? item?.result?.sha256;
  return typeof digest === "string" && /^[a-f0-9]{64}$/.test(digest) ? digest : null;
}

function paintDetail() {
  if (!detail) return;
  const body = byId("detail-body");
  const tasks = list(snapshot.tasks);
  body.replaceChildren();
  const records = { task: tasks, stream: list(snapshot.workstreams), release: list(snapshot.releases), queue: list(snapshot.queue),
    plan: list(automationPlans()) };
  const item = records[detail.kind].find((record) => record.id === detail.id);
  byId("detail-title").textContent = item ? text(item.title || item.name, item.id) : detail.id;
  if (!item) {
    body.append(element("p", "This record is absent from the latest snapshot."));
    return;
  }
  if (detail.kind === "task") {
    appendTaskType(body, item);
    addFields(body, [["Task ID", item.id], ["Status", labels[taskStatus(item)] || taskStatus(item)],
      ["Agent", item.agent], ["Heartbeat", at(item.heartbeat_at)],
      ["Board column", taskBoardColumns.find((column) => column.id === taskBoardState(item).column)?.title],
      ["Queue", item.queue_state ? `${displayState(item.queue_state)}${item.queue_paused === true ? " · paused" : ""}` : null],
      ["Milestone", item.milestone], ["Worker session", item.queue_session],
      ["Provider", item.queue_provider], ["Selected model", item.queue_model]]);
    if (item.acceptance) body.append(element("h3", "Acceptance"), element("p", String(item.acceptance)));
    addList(body, "Dependencies", list(item.dependencies).map((id) => {
      const dependency = tasks.find((task) => task.id === id);
      if (!dependency) return element("span", `${id} · No task record`);
      const line = element("span");
      line.append(taskButton(dependency), ` · ${labels[taskStatus(dependency)] || taskStatus(dependency)}`);
      return line;
    }), Array.isArray(item.dependencies) ? "No dependencies." : "Dependencies unavailable.");
    addList(body, "Evidence", list(item.evidence).map((proof) => element("code",
      [proof.path, proof.sha256].filter(Boolean).join(" · "))),
    Array.isArray(item.evidence) ? "No evidence recorded." : "Evidence unavailable.");
  } else if (detail.kind === "stream") {
    const thread = workstreamHostObservation(item);
    const observed = hostObservation(thread);
    addFields(body, [["Workstream", item.id], ["Registry status", item.status],
      [observed.current ? "Observed thread status" : "Last sampled thread status",
        observed.sampled ? threadStatusLabel(thread.status) : "Unobserved"],
      ["Observation freshness", observationBadge(thread).textContent],
      ["Last observation", at(thread.observed_at)],
      ...(observed.age !== null ? [["Sample age", seconds(observed.age)]] : []),
      ...(thread.source ? [["Observation source", sourceLabel(thread.source)]] : []), ["Thread reference", item.thread_ref]]);
    const transition = sampledTransition(thread.last_transition);
    if (transition) body.append(element("p", transition, "subtle"));
    const activity = snapshot.host_sync?.activity;
    const sample = activityRows(activity).find((row) => row.thread_id === thread.thread_id);
    if (sample?.observed_at) {
      body.append(element("h3", "Persisted activity"));
      addFields(body, [["Source", sourceLabel(activity.source)], ["Source update", at(sample.updated_at)],
        ["Read time", at(sample.observed_at)], ["Read age", seconds(observationAge(sample))]]);
    }
    if (!observed.unloaded && list(thread.flags).length) {
      addList(body, observed.current ? "Observed flags" : "Last sampled flags",
        thread.flags.map((flag) => element("span", flag)));
    }
    addList(body, "Open questions", authoredQuestions(item).map((question) => element("span", question)),
      "No open questions recorded.");
  } else if (detail.kind === "plan") {
    paintPlan(body, item, tasks);
  } else if (detail.kind === "queue") {
    addFields(body, [["Request", item.id], ["Task", item.task], ["State", displayState(item.status)],
      ...providerFields(item),
      ["Reason", item.reason], ["Updated", at(item.updated_at)], ["Run ID", item.run_id], ["Spec digest", item.digest],
      ...(item.expires ? [["Approval expires", at(item.expires)]] : [])]);
    const task = tasks.find((task) => task.id === item.task);
    if (task) body.append(taskButton(task));
    const receipt = item.host_receipt;
    const digest = resultDigest(item);
    if (receipt || digest || item.usage_basis) {
      body.append(element("h3", "Result metadata"));
      addFields(body, [["Result digest", digest], ["Usage basis", reasonText(item.usage_basis)],
        ["Host reason", reasonText(receipt?.reason)],
        ...(receipt?.execution_stage ? [["Last recorded stage", reasonText(receipt.execution_stage)]] : []),
        ["Duration", Number.isFinite(receipt?.duration_seconds) ? seconds(receipt.duration_seconds) : null],
        ["Tokens", Number.isFinite(receipt?.tokens) ? receipt.tokens : null], ["Exit code", Number.isFinite(receipt?.exit_code) ? receipt.exit_code : null]]);
    }
    if (item.status === "uncertain") {
      body.append(element("p", "Verify the run outcome before reconciling this dispatch.", "detail-note"));
    }
  } else {
    addFields(body, [["Release", item.id], ["Commit", item.commit], ["Tree", item.tree],
      ["Reviewer", item.reviewer], ["Recorded", at(item.released_at)]]);
    addList(body, "Included tasks", list(item.tasks).map((id) => {
      const task = tasks.find((record) => record.id === id);
      return task ? taskButton(task) : element("span", id);
    }), "No tasks supplied.");
    addList(body, "Artifact digests", list(item.evidence).map((proof) => element("code",
      [proof.path, proof.sha256].filter(Boolean).join(" · "))), "No artifact digests supplied.");
  }
}

function openDetail(kind, id, trigger) {
  const dialog = byId("detail");
  if (!dialog.open) detailTrigger = trigger;
  detail = { kind, id };
  paintDetail();
  if (!dialog.open) dialog.showModal();
  else dialog.querySelector("button").focus();
}

function route() {
  const [page, second, third] = location.hash.slice(1).split("/");
  // #tasks/board and #tasks/board/review name a view, then an optional status filter.
  const filter = page === "tasks" && typeof taskViews !== "undefined" && taskViews.includes(second) ? third : second;
  return [Object.hasOwn(pages, page) ? page : page ? "overview" : "workspace", Object.hasOwn(labels, filter) ? filter : "all"];
}

function taskRouteView() {
  const [page, view] = location.hash.slice(1).split("/");
  return page === "tasks" && taskViews.includes(view) ? view : "";
}

function consoleRoutePart(index) {
  try { return decodeURIComponent(location.hash.slice(1).split("/")[index] || ""); }
  catch { return ""; }
}

function missionRouteId() {
  try {
    return decodeURIComponent(location.hash.slice("#missions/".length));
  } catch {
    return "";
  }
}

function render() {
  const [page] = route();
  if (page === "tasks") consoleTaskView = taskRouteView() || "list";
  const emptyProject = snapshot && [snapshot.tasks, snapshot.missions, snapshot.queue, snapshot.releases]
    .every((rows) => list(rows).length === 0) && list(automationPlans()).length === 0;
  const starter = page === "overview" && emptyProject;
  const simple = page === "workspace" || page === "settings" || page === "onboarding" || (page === "overview" && (!snapshot || starter));
  const [title, description] = starter
    ? ["Welcome to Orbit", "Start with a task or review your coding plans."]
    : pages[page];
  byId("main").classList.toggle("analysis-view", [
    "review", "evidence", "overview", "portfolio", "missions", "queue",
    "automation", "activity", "desktop", "blockers", "recovery", "budgets"
  ].includes(page));
  orbitNavigation.updateCurrent(page, consoleTaskView);
  byId("page-title").textContent = page === "tasks" && consoleTaskView === "board" ? "Kanban" : title;
  byId("task-title").classList.toggle("visually-hidden", page === "tasks");
  const views = byId("task-views");
  views.hidden = page !== "tasks";
  if (!views.hidden && views.dataset.active !== consoleTaskView) {
    views.replaceChildren(consoleTaskControls());
    views.dataset.active = consoleTaskView;
  }
  const intro = byId("page-description");
  intro.hidden = !description;
  intro.textContent = description || "";
  byId("metrics").hidden = page !== "overview" || !snapshot || Boolean(starter);
  byId("task-panel").hidden = !["overview", "tasks"].includes(page) || !snapshot || Boolean(starter);
  // Board and dependency views reuse the search and status filter but draw their own cards.
  byId("task-list").hidden = page === "tasks" && consoleTaskView !== "list";
  const secondary = byId("secondary");
  secondary.replaceChildren();
  const health = byId("workspace-health");
  health.hidden = simple || !snapshot;
  if (!health.hidden) {
    servicePanel();
    hostSyncPanel();
    const service = snapshot.service;
    byId("health-status").replaceChildren(...(service
      ? [badge(service.status, serviceLabels[service.status] || displayState(service.status))]
      : []));
    health.hidden = byId("service-status").hidden && byId("host-sync").hidden;
  }
  renderOnboarding(page);
  renderCommandCenter(page);
  if (!snapshot) return;
  byId("workspace").textContent = text(snapshot.project?.id, "Workspace");
  if (starter) {
    secondary.append(starterOverview());
    return;
  }
  const tasks = list(snapshot.tasks);
  const streams = list(snapshot.workstreams);
  const releases = list(snapshot.releases);
  if (page === "overview") {
    renderMetrics(tasks, streams);
    if (list(snapshot.missions).length) secondary.append(missionView(snapshot));
    secondary.append(activity(tasks, streams));
  }
  if (["overview", "tasks"].includes(page)) renderTasks();
  if (page === "missions") secondary.append(missionView(snapshot, missionRouteId()));
  if (page === "queue") secondary.append(queue());
  if (page === "automation") secondary.append(automation());
  if (page === "recovery") secondary.append(recovery(tasks));
  if (page === "activity") secondary.append(activity(tasks, streams));
  if (page === "desktop") secondary.append(desktopPage(snapshot.host_sync, streams));
  if (page === "blockers") secondary.append(blockers(tasks, streams));
  if (page === "evidence") secondary.append(evidence(tasks, releases));
  if (page === "budgets") secondary.append(budgets());
}

function setProjectDirectory(rows) {
  if (!Array.isArray(rows)) return;
  projectDirectory = rows.filter((row) => typeof row?.id === "string" && row.id);
  renderProjectDirectory();
}

function renderProjectDirectory() {
  const select = byId("project-select");
  const options = [element("option", hostProject || "Current project")];
  options[0].value = "";
  for (const row of projectDirectory) {
    if (row.id === hostProject && row.id !== selectedProject) continue;
    const option = element("option", text(row.label || row.name, row.id));
    option.value = row.id;
    options.push(option);
  }
  if (selectedProject && !options.some((item) => item.value === selectedProject)) {
    const option = element("option", selectedProject);
    option.value = selectedProject;
    options.push(option);
  }
  const optionsKey = JSON.stringify(options.map(({value, textContent}) => [value, textContent]));
  if (select.optionsKey !== optionsKey) {
    select.optionsKey = optionsKey;
    select.replaceChildren(...options);
  }
  if (select.value !== selectedProject) select.value = selectedProject;
  byId("project-control").hidden = false;
  byId("workspace").hidden = true;
}

async function readProjectDirectory() {
  try {
    const response = await fetch("/api/v1/projects", {cache: "no-store", signal: AbortSignal.timeout(8000)});
    if (!response.ok) return;
    const data = await response.json();
    setProjectDirectory(Array.isArray(data) ? data : data.projects);
  } catch {
    // A legacy host can serve project status without a federation endpoint.
  }
}

function switchProject(event) {
  const id = event.target.value;
  if (id === selectedProject) return;
  window.orbitDeepLinks?.scopeChanged(id);
  clearEvidenceViews(currentConsole());
  clearWorkspaceView(currentConsole());
  selectedProject = id;
  history.replaceState({...history.state, orbitHost: hostProject, orbitProject: id}, "");
  disconnectV17Events();
  renderProjectDirectory();
  resetOnboarding();
  pending?.abort();
  pending = null;
  snapshot = null;
  snapshotReceivedAt = null;
  snapshotReadFailed = false;
  snapshotFault = "";
  clearTimeout(observationTimer);
  detail = null;
  detailTrigger = null;
  byId("detail").close();
  byId("detail-body").replaceChildren();
  byId("detail-title").textContent = "";
  byId("metrics").replaceChildren();
  byId("task-list").replaceChildren();
  byId("task-count").textContent = "";
  byId("workspace").textContent = id || hostProject || "Project";
  byId("search").value = "";
  byId("status-filter").value = route()[1];
  byId("dashboard-notice").hidden = true;
  byId("error").textContent = "";
  updateDashboardConnection("loading", "Opening workspace…");
  render();
  refresh();
}

async function refresh({interactive = false} = {}) {
  if (pending) {
    if (interactive) refreshConsole();
    return;
  }
  const request = new AbortController();
  const project = selectedProject;
  pending = request;
  const refreshButton = byId("refresh");
  refreshButton.setAttribute("aria-disabled", "true");
  if (interactive) updateDashboardConnection("loading", "Refreshing…");
  refreshConsole();
  const path = project ? `/api/v1/projects/${encodeURIComponent(project)}/status` : "/api/v1/status";
  try {
    const response = await fetch(path, {
      cache: "no-store", signal: AbortSignal.any([request.signal, AbortSignal.timeout(8000)])
    });
    const data = await response.json().catch(() => null);
    if (pending !== request) return;
    if (!response.ok) throw new Error(text(data?.error, `HTTP ${response.status}`));
    if (data?.schema_version !== 1 || !Array.isArray(data.tasks)) throw new Error("Unsupported status response.");
    if (project && data.project?.id !== project) throw new Error("The response identifies a different project.");
    snapshot = data;
    snapshotReceivedAt = performance.now();
    snapshotReadFailed = false;
    snapshotFault = "";
    if (!project) {
      const rootId = text(data.project?.id, "");
      if (hostProject !== rootId) {
        hostProject = rootId;
        renderProjectDirectory();
      }
      if (Array.isArray(data.projects)) setProjectDirectory(data.projects);
      const saved = history.state;
      if (saved?.orbitHost === hostProject && saved.orbitProject && !location.hash.includes("//link")
          && projectDirectory.some(row => row.id === saved.orbitProject)) {
        switchProject({target: {value: saved.orbitProject}});
        return;
      }
    }
    byId("dashboard-notice").hidden = true;
    updateDashboardConnection("current", "Connected", `Last read ${at(data.observed_at)}`);
    loadOnboarding();
    render();
    scheduleObservationExpiry();
  } catch (error) {
    if (pending !== request) return;
    snapshotReadFailed = Boolean(snapshot);
    snapshotFault = error.message || "Refresh failed.";
    updateDashboardConnection(snapshot ? "stale" : "error", snapshot ? "Saved data" : "Disconnected");
    byId("error").textContent = snapshot
      ? `Refresh failed. Showing data from ${at(snapshot.observed_at)}.`
      : "Orbit could not reach this workspace.";
    byId("dashboard-notice").hidden = false;
    render();
    scheduleObservationExpiry();
  } finally {
    if (pending === request) {
      pending = null;
      refreshButton.removeAttribute("aria-disabled");
    }
  }
}

function scheduleObservationExpiry() {
  clearTimeout(observationTimer);
  const delay = nextObservationExpiry();
  if (delay === null) return;
  observationTimer = setTimeout(() => {
    render();
    if (detail && byId("detail").open) paintDetail();
    scheduleObservationExpiry();
  }, Math.min(delay, 2147483647));
}

function onTaskFilter() {
  renderTasks();
  const [page] = route();
  if (page === "tasks" && consoleTaskView !== "list") renderCommandCenter(page);
}
byId("search").addEventListener("input", onTaskFilter);
byId("status-filter").addEventListener("change", () => {
  // Keep the filter in the address so a filtered board can be shared.
  const [page] = route();
  const view = taskRouteView() || (page === "tasks" ? consoleTaskView : "");
  const filter = byId("status-filter").value;
  if (page === "tasks" && view !== "list") history.replaceState(null, "", `#tasks/${view}${filter === "all" ? "" : `/${filter}`}`);
  onTaskFilter();
});
byId("retry-dashboard").addEventListener("click", () => refresh({interactive: true}));
byId("refresh").addEventListener("click", () => {
  if (pending) return;
  refresh({interactive: true});
  readProjectDirectory();
  refreshWorkspaceThreads(currentConsole());
  loadOnboarding({reload: true, preserveDraft: true});
});
byId("project-select").addEventListener("change", switchProject);
byId("detail").addEventListener("close", () => {
  detail = null;
  if (detailTrigger?.isConnected) detailTrigger.focus();
  else if (detailTrigger) byId("page-title").focus();
  detailTrigger = null;
});
const orbitNavigation = createOrbitNavigation();
window.addEventListener("hashchange", () => {
  if (route()[0] !== "knowledge") clearEvidenceViews(currentConsole());
  if (route()[0] !== "workspace") clearWorkspaceView(currentConsole());
  orbitNavigation.closeForNavigation();
  byId("status-filter").value = route()[1];
  byId("search").value = "";
  render();
  if (location.hash === "#settings/subscriptions") {
    const quotas = byId("subscription-settings");
    if (quotas) {
      quotas.tabIndex = -1;
      quotas.focus();
      return;
    }
  }
  byId("page-title").focus();
});
byId("status-filter").value = route()[1];
render();
refresh();
readProjectDirectory();
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) readProjectDirectory();
  if (route()[0] === "workspace") {
    if (document.hidden) clearWorkspaceView(currentConsole());
    else { renderCommandCenter("workspace"); refreshWorkspaceThreads(currentConsole()); }
  }
  if (document.hidden && route()[0] === "knowledge") {
    clearEvidenceViews(currentConsole());
    renderCommandCenter("knowledge");
  }
});
window.setInterval(() => {
  if (!document.hidden && route()[0] === "knowledge" && typeof readV17Action === "function") {
    refreshEvidenceViews(currentConsole(), readV17Action);
  }
}, 5000);
// Keep short turns visible without replacing an in-progress form or open disclosure.
window.setInterval(() => {
  if (!document.hidden && route()[0] === "sessions" && !currentConsole().loading &&
      !document.querySelector(".content details[open], .content :focus, dialog[open]")) refreshConsole();
}, 2500);
window.setInterval(() => {
  const interactiveFocus = document.activeElement?.matches(".content :is(button, input, textarea, select, summary, a), #project-select");
  if (!document.hidden && !byId("detail").open && !interactiveFocus) {
    if (selectedProject) readProjectDirectory();
    refresh();
  }
}, 15000);
