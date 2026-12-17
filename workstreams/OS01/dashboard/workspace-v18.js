"use strict";

const workspaceClients = new WeakMap();
const workspaceFilters = [["all", "All threads"], ["attention", "Needs input"], ["active", "Active"],
  ["pinned", "Pinned"], ["snoozed", "Snoozed"], ["settled", "Settled"]];

function workspaceStarter(prompt = "Read this project's instructions and use its installed Orbit. Draft a workflow for [the outcome I want] and show me the plan and any decisions before starting work.",
  heading = "Start in Codex or Claude Code", label = "Copy starter prompt", compact = false) {
  const panel = element("section", null, "workspace-starter");
  const title = element("h3", heading);
  // Compact mode hides the long prompt text; copying (or the manual fallback) still carries it in full.
  const request = compact ? null : element("p", prompt, "workspace-starter-text");
  const controls = element("div", null, "workspace-actions");
  const status = element("span", null, "subtle");
  status.setAttribute("role", "status");
  const manual = element("textarea");
  manual.setAttribute("aria-label", "Starter prompt");
  manual.value = prompt;
  manual.readOnly = true;
  manual.rows = 4;
  manual.hidden = true;
  const copy = action(label, async () => {
    try {
      await navigator.clipboard.writeText(prompt);
      manual.hidden = true;
      status.textContent = "Copied.";
    } catch {
      manual.hidden = false;
      manual.focus({preventScroll: true});
      manual.select();
      status.textContent = "Copy the selected prompt.";
    }
  });
  copy.className = "primary-button";
  controls.append(copy, status);
  panel.append(title, ...(request ? [request] : []), manual, controls);
  return panel;
}

function workspaceClient(state) {
  if (!workspaceClients.has(state)) workspaceClients.set(state, {
    selected: [], details: new Map(), requests: new Map(), filter: "all", query: "", rows: null,
    listRequest: 0, error: "", generation: 0, timer: null, offset: 0
  });
  return workspaceClients.get(state);
}

function clearWorkspaceView(state) {
  const client = workspaceClients.get(state);
  if (!client) return;
  clearTimeout(client.timer);
  client.generation += 1;
  client.listRequest += 1;
  client.details.clear();
  client.requests.clear();
  const mount = byId("workspace-v18");
  if (mount.parts?.state === state) {
    mount.replaceChildren();
    mount.parts = null;
  }
}

function workspaceIsActive(state, client, generation) {
  return state === currentConsole() && route()[0] === "workspace" && client.generation === generation;
}

function workspaceNeedsInput(row) {
  return Boolean(row.attention && !row.settled && (!row.snoozed_until || Date.parse(row.snoozed_until) <= Date.now()));
}

function workspacePriorityRows(rows) {
  return [...rows].sort((first, second) => {
    const score = (row) => (workspaceNeedsInput(row) ? 2 : 0) + (row.pinned ? 1 : 0);
    return score(second) - score(first) || (Date.parse(second.activity_at) || 0) - (Date.parse(first.activity_at) || 0);
  });
}

function workspaceSelection(current, id, compare) {
  if (!compare) return current[0] === id ? current : [id, ...current.slice(1).filter((key) => key !== id)];
  if (current.includes(id)) return current;
  return current.length ? [current[0], id] : [id];
}

async function refreshWorkspaceList(state, offset = 0, {quiet = false} = {}) {
  const client = workspaceClient(state);
  const generation = client.generation;
  const request = ++client.listRequest;
  if (!writeToken(state) || !workspaceIsActive(state, client, generation)) return;
  const payload = {filter: client.filter, ...(client.query ? {query: client.query} : {}), limit: 40, offset};
  if (!quiet) {
    client.loading = true;
    renderAgentWorkspace(state, "workspace");
  }
  try {
    const result = await readV17Action(state, "workspace.list", payload);
    if (!workspaceIsActive(state, client, generation) || request !== client.listRequest) return;
    if (result?.project_id !== state.data?.project_id || !Array.isArray(result.items)) throw new Error();
    client.rows = result;
    client.offset = offset;
    client.error = "";
  } catch {
    if (workspaceIsActive(state, client, generation) && request === client.listRequest) {
      client.rows = null;
      client.error = "Thread results could not be loaded.";
    }
  } finally {
    if (workspaceIsActive(state, client, generation) && request === client.listRequest) {
      client.loading = false;
      renderAgentWorkspace(state, "workspace");
    }
  }
}

async function loadWorkspaceThread(state, id, refresh = false) {
  const client = workspaceClient(state);
  const generation = client.generation;
  if (!writeToken(state) || !workspaceIsActive(state, client, generation) || client.requests.has(id)
      || !refresh && client.details.has(id)) return;
  const request = Symbol(id);
  client.requests.set(id, request);
  let details;
  try {
    const result = await readV17Action(state, "workspace.show", {id});
    if (result?.thread?.id !== id || result.project_id !== state.data?.project_id) throw new Error();
    if (!workspaceIsActive(state, client, generation) || !client.selected.includes(id)) {
      if (client.requests.get(id) === request) client.requests.delete(id);
      return;
    }
    const {thread} = result;
    details = result;
    if (thread.kind === "orchestrator" && typeof thread.source_id === "string") {
      const run = await readV17Action(state, "orchestrator.show", {id: thread.source_id, conversation: true}).catch(() => null);
      if (run?.id === thread.source_id) details = {...result, run};
    }
  } catch {
    details = {error: "Thread details are unavailable. Refresh to retry."};
  }
  if (client.requests.get(id) !== request) return;
  client.requests.delete(id);
  if (!workspaceIsActive(state, client, generation) || !client.selected.includes(id)) return;
  client.details.set(id, details);
  renderAgentWorkspace(state, "workspace");
}

function refreshWorkspaceThreads(state) {
  if (state !== currentConsole() || route()[0] !== "workspace") return;
  const client = workspaceClient(state);
  if (client.filter !== "all" || client.query || client.offset || client.rows) refreshWorkspaceList(state, client.offset, {quiet: true});
  for (const id of client.selected) loadWorkspaceThread(state, id, true);
}

function selectWorkspaceThread(state, id, compare = false) {
  const client = workspaceClient(state);
  client.selected = workspaceSelection(client.selected, id, compare);
  for (const key of client.details.keys()) if (!client.selected.includes(key)) client.details.delete(key);
  renderAgentWorkspace(state, "workspace");
  queueMicrotask(() => byId("workspace-v18").querySelectorAll(".workspace-pane h2")[client.selected.indexOf(id)]?.focus());
}

function renderAgentWorkspace(state, page) {
  const mount = byId("workspace-v18");
  mount.hidden = page !== "workspace";
  if (mount.hidden) return;
  const view = consoleSection(state, "workspace");
  if (!view || view.available === false || state.fault) {
    const signature = JSON.stringify([state.scope, !!state.data, state.fault, !!view]);
    if (mount.unavailableSignature !== signature || mount.parts) {
      mount.parts = null;
      mount.unavailableSignature = signature;
      const card = consoleCard(state.fault ? "Conversations disconnected" : "Conversations unavailable");
      const links = element("div", null, "workspace-actions");
      if (state.fault && !snapshotFault) links.append(action("Retry conversations", refreshConsole));
      links.append(pageLink("Orchestrator", "#orchestrator", "secondary-link"), pageLink("Sessions", "#sessions", "secondary-link"));
      card.append(links);
      mount.replaceChildren(card);
    }
    return;
  }

  const client = workspaceClient(state);
  if (mount.parts?.state !== state) {
    mount.unavailableSignature = "";
    const attention = element("section", null, "workspace-attention");
    attention.setAttribute("aria-label", "Needs your input");
    const shell = element("div", null, "workspace-layout");
    const sidebar = element("aside", null, "workspace-sidebar");
    sidebar.setAttribute("aria-label", "Conversation list");
    const heading = element("h2", "Threads");
    const threadHeader = element("div", null, "workspace-section-heading workspace-thread-header");
    threadHeader.append(heading, pageLink("New workflow", "#orchestrator/new", "console-primary-link"));
    const listTools = element("div", null, "workspace-list-tools");
    const search = element("input");
    search.type = "search";
    search.placeholder = "Title or ID";
    search.maxLength = 120;
    search.value = client.query;
    const filter = v17Select(workspaceFilters);
    filter.value = client.filter;
    function changeSearch(immediate) {
      clearTimeout(client.timer);
      client.query = search.value.trim();
      client.filter = filter.value;
      client.offset = 0;
      client.listRequest += 1;
      client.rows = null;
      client.error = "";
      client.loading = true;
      if (immediate) refreshWorkspaceList(state);
      else client.timer = setTimeout(() => refreshWorkspaceList(state), 220);
      renderAgentWorkspace(state, "workspace");
    }
    search.addEventListener("input", () => changeSearch(false));
    filter.addEventListener("change", () => changeSearch(true));
    listTools.append(v17Labeled("Search threads", search), v17Labeled("Show", filter));
    const rows = element("div", null, "workspace-thread-list");
    const panes = element("div", null, "workspace-panes");
    sidebar.append(threadHeader, listTools, rows);
    shell.append(sidebar, panes);
    const overview = element("section", null, "project-summary");
    overview.setAttribute("aria-label", "Project overview");
    mount.replaceChildren(overview, attention, shell);
    mount.parts = {state, overview, attention, rows, panes, search, filter, shell, sidebar};
    if (client.query || client.filter !== "all" || client.offset) queueMicrotask(() => refreshWorkspaceList(state, client.offset));
  }
  const {attention, rows, panes, search, filter, shell, sidebar} = mount.parts;
  search.disabled = !writeToken(state);
  filter.disabled = !writeToken(state);
  const narrowed = client.query || client.filter !== "all" || client.offset;
  const tasks = list(snapshot?.tasks);
  const sessions = v17Items(state, "sessions");
  const sessionRows = list(sessions?.items);
  const name = snapshot?.project?.id || state.scope || hostProject;
  renderWorkspaceOverview(state, mount.parts.overview, {name, tasks, sessions, sessionRows, rows: list(view.items)});
  const firstUse = !client.selected.length && !narrowed && !list(view.items).length
    && !Object.values(view.sources || {}).includes("unavailable");
  shell.hidden = firstUse && Boolean(tasks.length || sessionRows.length || list(snapshot?.workstreams).length);
  attention.hidden = sidebar.hidden = firstUse;
  if (shell.hidden) return;
  shell.classList.toggle("workspace-layout-empty", firstUse);
  if (!firstUse) renderWorkspaceAttention(state, attention, list(view.items));
  const source = narrowed ? client.rows : client.rows || view;
  const visible = workspacePriorityRows(list(source?.items));
  const types = new Map(sessionRows.map((session) => [session.id, session.session_type]));
  const rowKey = JSON.stringify([visible, [...types], client.selected, client.loading, client.error, source?.next_offset, client.offset, writeToken(state) !== ""]);
  if (rows.key !== rowKey) {
    rows.key = rowKey;
    const listStatus = element("p", client.loading ? "Searching…" : client.error || (visible.length ? "" : "No matching threads."), "subtle");
    listStatus.setAttribute("role", "status");
    rows.replaceChildren(listStatus);
    rows.setAttribute("aria-busy", String(Boolean(client.loading)));
    if (client.error) rows.append(action("Retry thread search", () => refreshWorkspaceList(state, client.offset)));
    for (const row of visible) {
      if (typeof row.id !== "string") continue;
      const card = element("div", null, "workspace-thread");
      const button = element("button", workspaceRowLabel(row), "workspace-thread-title");
      button.type = "button";
      button.setAttribute("aria-pressed", String(client.selected.includes(row.id)));
      button.addEventListener("click", () => selectWorkspaceThread(state, row.id));
      const body = element("div", null, "workspace-thread-text");
      const meta = element("div", null, "workspace-thread-meta");
      const needsInput = workspaceNeedsInput(row);
      if (row.kind === "session") meta.append(sessionTypeBadge(types.get(row.source_id) || row.session_type));
      else meta.append(element("span", v17Label(row.kind), "subtle"));
      meta.append(
        badge(needsInput ? "needs_input" : row.status, needsInput ? "Needs input" : v17Label(row.status)));
      if (row.pinned) meta.append(badge("pinned", "Pinned"));
      if (row.snoozed_until) meta.append(badge("snoozed", "Snoozed"));
      body.append(button, meta);
      card.append(body);
      if (client.selected.length && !client.selected.includes(row.id)) {
        const compare = action("Compare", () => selectWorkspaceThread(state, row.id, true));
        compare.classList.add("compare-button");
        compare.setAttribute("aria-label", `Compare ${workspaceRowLabel(row)}`);
        card.append(compare);
      }
      rows.append(card);
    }
    const pagination = element("div", null, "workspace-actions");
    if (client.offset) pagination.append(action("Previous threads", () => refreshWorkspaceList(state, Math.max(0, client.offset - 40))));
    if (Number.isInteger(source?.next_offset)) pagination.append(action("More threads", () => refreshWorkspaceList(state, source.next_offset)));
    if (pagination.childElementCount) rows.append(pagination);
  }

  if (!client.selected.length) {
    const empty = firstUse;
    const repositoryReady = empty && list(v17Repositories(state)).length > 0;
    const welcomeKey = JSON.stringify([empty, repositoryReady, Boolean(writeToken(state))]);
    if (panes.dataset.selection !== "" || panes.welcomeKey !== welcomeKey) {
      panes.dataset.selection = "";
      panes.welcomeKey = welcomeKey;
      delete panes.dataset.count;
      const card = empty
        ? consoleCard("Start with a goal", "Turn an outcome into a workflow you can review.")
        : consoleCard("Choose a thread", "Review its activity or compare two conversations.");
      card.classList.add("orbit-workspace-welcome");
      if (empty) {
        const mark = element("img");
        mark.src = "./orbit.svg";
        mark.alt = "";
        mark.width = 48;
        mark.height = 48;
        card.prepend(mark);
        const actions = element("div", null, "workspace-actions");
        if (writeToken(state)) actions.append(pageLink("Guided setup", "#onboarding", "secondary-link"));
        actions.append(repositoryReady && writeToken(state)
          ? pageLink("New workflow", "#orchestrator/new", "secondary-link")
          : pageLink("Open Orchestrator", "#orchestrator", "secondary-link"));
        card.append(actions);
      }
      panes.replaceChildren(card);
    }
    return;
  }
  const selection = JSON.stringify(client.selected);
  if (panes.dataset.selection !== selection) {
    panes.dataset.selection = selection;
    panes.dataset.count = String(client.selected.length);
    panes.replaceChildren(...client.selected.map(() => element("section", null, "workspace-pane")));
  }
  for (const [index, id] of client.selected.entries()) {
    const pane = panes.children[index];
    const details = client.details.get(id);
    if (!details && writeToken(state)) queueMicrotask(() => loadWorkspaceThread(state, id));
    const row = details?.thread || visible.find((item) => item.id === id);
    const session = row?.kind === "session" && v17Items(state, "sessions").items.find((item) => item.id === row.source_id);
    const signature = JSON.stringify([details, row, session, Boolean(state.pending || state.retry || state.hold), Boolean(writeToken(state))]);
    if (pane.key === signature || pane.contains(document.activeElement) && document.activeElement?.matches("textarea, input, select")
        && pane.key && writeToken(state)) continue;
    const focusWasOnHeading = document.activeElement === pane.querySelector("h2");
    const openSections = new Set([...pane.querySelectorAll(":scope > details[open] > summary")].map((summary) => summary.textContent));
    pane.key = signature;
    renderWorkspaceThread(state, pane, id, details, row, session);
    for (const summary of pane.querySelectorAll(":scope > details > summary")) {
      if (openSections.has(summary.textContent)) summary.parentElement.open = true;
    }
    if (focusWasOnHeading) pane.querySelector("h2")?.focus({preventScroll: true});
  }
}

const workspaceTerminal = new Set(["completed", "cancelled", "canceled", "failed", "done", "settled"]);
const workspaceRunning = new Set(["assigned", "running", "in_progress", "claimed", "executing"]);

const workspaceAutoPrompt = "Use this project's installed Orbit. Draft a workflow for [the outcome I want] and show me the plan and any decisions before starting work. After I approve it, ask me whether to enable automatic progress, and tell me the check interval and when it expires before you turn it on.";

// Orchestrator task states are queued, running and completed; a queued task only
// starts when its run is ready with a current approval and its dependencies completed.
function workspaceTaskGroup(task, byId, run) {
  const status = task.status;
  if (status === "completed" || status === "done") return "done";
  // Worker queue state is more specific than the ledger: a finished run is awaiting review,
  // a failed run needs a person, and a paused queue is never "running" or merely "ready".
  const queue = task.queue_state;
  if (queue === "completed") return "review";
  if (queue === "failed") return "needs";
  if (status === "paused" || run?.status === "paused") return "paused";
  if (task.queue_paused === true && (queue === "queued" || queue === "dispatching")) return "paused";
  if (queue === "dispatching" || queue === "dispatched") return "dispatched";
  if (workspaceRunning.has(status)) return "running";
  if (queue === "queued") return "queued";
  if (["blocked", "needs_input", "awaiting_input", "awaiting_review"].includes(status)) return "needs";
  if (run && ["clarifying", "held", "uncertain", "awaiting_review"].includes(run.status)) return "needs";
  const deps = list(task.dependencies);
  const unmet = deps.some((dep) => {
    const found = byId.get(dep);
    return !found || !["completed", "done"].includes(found.status);
  });
  if (unmet || task.ready === false) return "waiting";
  if (run && run.status === "ready" && !workspaceApproved(run)) return "waiting";
  return "planned";
}

// list_runs exposes a flat approval_expires; the full detail carries approval.expires.
function workspaceApprovalExpiry(run) {
  return run?.approval?.expires || run?.approval_expires || "";
}

function workspaceApproved(run) {
  return Date.parse(workspaceApprovalExpiry(run)) > Date.now();
}

// True when the scheduler is running and covers this run, so no manual advance is needed.
function workspaceAutoDrives(run, wake) {
  if (!wake || wake.state !== "enabled" || !wake.runner_active) return false;
  return !list(wake.scope).length || wake.scope.includes(run.id);
}

function workspaceWhen(value) {
  const time = Date.parse(value);
  return Number.isFinite(time) ? new Date(time).toLocaleString([], {dateStyle: "medium", timeStyle: "short"}) : "unknown time";
}

// Goal rows get a readable fallback; other kinds keep their own title.
function workspaceRowLabel(row) {
  return row?.kind === "orchestrator" ? v17GoalLabel(row) : row.title || row.source_id || row.id;
}

function workspaceInterval(seconds) {
  if (!Number.isFinite(seconds)) return "regularly";
  return seconds % 3600 === 0 ? `${seconds / 3600} h` : seconds % 60 === 0 ? `${seconds / 60} min` : `${seconds} s`;
}

// Describe automatic progress for one run. Never claims that pausing stops a turn already underway.
function workspaceWakeSummary(run, wake) {
  const prompt = {label: "Copy prompt to enable", prompt: workspaceAutoPrompt};
  if (!wake || wake.state === "unavailable") return {text: "Automatic progress status is unavailable. Manual advance still works.", tone: "subtle"};
  if (wake.state === "off" || wake.state === "never_enabled") return {text: "Automatic progress is off.", prompt};
  if (!run) return {text: `Automatic progress is ${wake.state}.`, tone: "subtle"};
  if (list(wake.scope).length && !wake.scope.includes(run.id)) {
    return {text: "Automatic progress is configured for other workflows, not this one.", tone: "subtle"};
  }
  if (wake.state === "stopped") return {text: "Automatic progress was stopped. Ask your agent to enable it again.", prompt};
  if (wake.state === "expired") return {text: `Automatic progress expired ${workspaceWhen(wake.expires_at)}. Ask your agent to enable it again.`, prompt};
  if (wake.state === "paused") {
    return {text: "Automatic progress is paused: no new automatic steps start. A step already underway may still finish.", tone: "subtle"};
  }
  const blockers = {approval_expired: "approval expired. Review and approve the plan again",
    operation_pending: "a step is still finishing", dependency_incomplete: "waiting on an earlier workflow to finish"};
  const last = wake.last_result;
  const skipped = last?.skipped?.[run.id];
  const failed = last?.errors?.[run.id];
  const pending = list(wake.after?.[run.id]);
  let tail = last
    ? failed ? " Last check could not advance this workflow."
      : skipped ? ` Last check skipped it: ${blockers[skipped] || "not ready"}.`
        : list(last.advanced).includes(run.id) ? ` Last check advanced it at ${workspaceWhen(last.at)}.`
          : ` Last check ran at ${workspaceWhen(last.at)} with nothing to advance.` : " No check has run yet.";
  if (!skipped && pending.length && run.status === "ready") tail += ` It waits for ${pending.length} other workflow${pending.length === 1 ? "" : "s"}.`;
  if (!wake.runner_active) {
    return {text: `Automatic progress is configured but not running, so nothing advances on its own. Ask your agent to start the wake runner.${tail}`, prompt: {label: "Copy prompt to start it", prompt: "Use this project's installed Orbit. Check whether automatic progress is configured, then start its runner and tell me when it is running."}};
  }
  return {text: `Automatic progress is active: checks every ${workspaceInterval(wake.interval_seconds)} until ${workspaceWhen(wake.expires_at)}.${tail}`, tone: "ok"};
}

function workspaceRunSummary(run, wake) {
  const label = v17Label(run.status) || "Unknown";
  const id = encodeURIComponent(run.id);
  const open = {label: "Open workflow", url: `#orchestrator/${id}`};
  const summaries = {
    clarifying: ["Orbit needs your answer before it can plan.", {label: "Answer question", url: open.url}],
    ready: workspaceApproved(run)
      ? workspaceAutoDrives(run, wake)
        ? ["Plan approved. Automatic progress advances it on its own.", {label: "Open workflow", url: open.url}]
        : ["Plan approved. Open the workflow and choose Advance to let agents work.", {label: "Advance workflow", url: open.url}]
      : [workspaceApprovalExpiry(run) ? "Approval expired. Review the plan and approve it again to continue."
        : "Plan drafted. Review and approve it to start.", {label: "Review plan", url: open.url}],
    awaiting_review: ["Work is done and waits for your independent review.", {label: "Review changes", url: "#review"}],
    paused: ["Paused. Nothing runs until you resume.", open],
    held: ["Stopped to protect your project. Check recorded state.", open],
    uncertain: ["Outcome is unclear. Reconcile recorded state.", open],
    running: ["Agents are working on it now.", open], active: ["Agents are working on it now.", open]
  };
  const [text, link] = summaries[run.status] || [`Status: ${label}.`, open];
  return {label, text: run.attention?.message || text, link};
}

// Compact worker queue line from the sanitized team_queue snapshot (counts and session refs only).
function workspaceQueueSummary(queue) {
  if (!queue || ["off", "unavailable", "idle"].includes(queue.state)) return null;
  const parts = [["pending", "pending"], ["steer", "steer"], ["blocked", "blocked"], ["dispatched", "dispatched"]]
    .filter(([key]) => Number(queue[key]) > 0).map(([key, label]) => `${Number(queue[key])} ${label}`);
  if (queue.paused) parts.unshift("paused");
  if (!parts.length) return null;
  return {text: "Worker queue: " + parts.join(" · "), workers: list(queue.workers).slice(0, 20)};
}

function renderWorkspaceOverview(state, overview, {name, tasks, sessions, sessionRows, rows}) {
  const runs = typeof visibleV17Runs === "function" ? visibleV17Runs(state) : [];
  const live = runs.filter((run) => !workspaceTerminal.has(run.status));
  const rank = (run) => (run.attention ? 3 : 0) + (run.status === "clarifying" ? 2 : 0) + (workspaceRunning.has(run.status) ? 1 : 0);
  const active = [...live].sort((a, b) => rank(b) - rank(a))[0];
  const runTasks = list(active?.tasks);
  const pool = runTasks.length ? runTasks : tasks;
  const model = workspaceOverviewModel(pool, runTasks.length ? active : null);
  const runDriven = runTasks.length > 0;
  // Human label only: the workspace projection title or run title. Never the goal transcript.
  const projected = active && rows.find((row) => row.kind === "orchestrator" && row.source_id === active.id);
  // Order: user-chosen title, run title, then the projected title (which may be a generic Run ID).
  const goalLabel = active && v17GoalLabel({...active, custom_title: projected?.custom_title || active.custom_title,
    title: active.title || projected?.title, created_at: active.created_at || projected?.created_at, updated_at: active.updated_at || projected?.updated_at});
  const wake = typeof snapshot !== "undefined" ? snapshot?.goal_wake : null;
  // An open question outranks automatic-progress setup, so hide the setup line until it is answered.
  const needsAnswer = Boolean(active) && active.status === "clarifying";
  const wakeView = active && !needsAnswer ? workspaceWakeSummary(active, wake) : null;
  const queueView = workspaceQueueSummary(typeof snapshot !== "undefined" ? snapshot?.team_queue : null);
  const inputRows = rows.filter(workspaceNeedsInput).length;
  const runNeeds = Boolean(active?.attention || list(active?.questions).some((q) => q.status === "open"));
  const allowed = active && (active.status === "paused" ? "resume"
    : ((active.status === "ready" && workspaceApproved(active))
      || active.status === "awaiting_review") ? "pause" : "");
  const summary = active ? workspaceRunSummary(active, wake) : null;
  const mayWrite = Boolean(writeToken(state));
  const busy = Boolean(state.pending || state.retry || state.hold);
  const key = JSON.stringify([name, tasks, sessions?.available, sessionRows.map((r) => [r.id, r.status, r.session_type, r.task_id, r.provider]), projectDirectory,
    active && [active.id, goalLabel, active.status, active.attention, workspaceApprovalExpiry(active), runTasks.map((t) => [t.id, t.title, t.agent, t.status, t.dependencies, t.ready, t.completed_at, t.finished_at, t.role, t.session_type])],
    inputRows, runNeeds, allowed, mayWrite, busy, wakeView, queueView]);
  if (overview.signature === key) return;
  overview.signature = key;
  overview.classList.toggle("project-summary-idle", !active);

  const header = element("div", null, "workspace-section-heading");
  header.append(element("h2", name));
  if (summary) header.append(badge(active.status, summary.label));
  const goal = element("div", null, "project-goal");
  if (active) {
    goal.append(element("p", "Current goal", "project-kicker"),
      element("h3", goalLabel, "project-goal-title"),
      element("p", summary.text, "project-next"));
    if (wakeView) {
      goal.append(element("p", wakeView.text, `project-wake${wakeView.tone ? ` project-wake-${wakeView.tone}` : ""}`));
      if (wakeView.prompt) {
        goal.append(workspaceStarter(wakeView.prompt.prompt, "Automatic progress", wakeView.prompt.label, true));
      }
    }
    goal.append(element("p", "To change this goal or queue more work, send your coding agent a message in chat.", "subtle project-chat-hint"));
    const controls = element("div", null, "workspace-actions");
    controls.append(pageLink(summary.link.label, summary.link.url, "console-primary-link"));
    if (allowed) controls.append(consoleAction(allowed === "pause" ? "Pause workflow" : "Resume workflow",
      `orchestrator.${allowed}`, {id: active.id}));
    if (!mayWrite) controls.append(element("span", "Read-only view", "subtle"));
    goal.append(controls);
  }
  const block = (label, tone) => {
    const node = element("section", null, `project-block${tone ? ` project-block-${tone}` : ""}`);
    node.setAttribute("aria-label", label);
    node.append(element("h3", label, "project-block-title"));
    return node;
  };
  // Run tasks have no ledger entry to open, so they link to their goal instead of a broken detail view.
  const taskEntry = (task) => runDriven && active
    ? pageLink(task.title || task.id, `#orchestrator/${encodeURIComponent(active.id)}`, "project-task-link")
    : taskButton(task);
  const taskRow = (task, note, tone) => {
    const row = element("div", null, "project-task");
    row.append(taskEntry(task));
    appendTaskType(row, task);
    if (note) row.append(element("span", note, "subtle project-task-note"));
    if (tone) row.append(badge(tone.key, tone.label));
    return row;
  };
  const hasTasks = model.total > 0;
  overview.replaceChildren(header);
  if (hasTasks) {
    const progress = element("div", null, "project-progress");
    const bar = element("progress");
    bar.max = model.total;
    bar.value = model.done.length;
    bar.setAttribute("aria-label", `${model.done.length} of ${model.total} tasks done`);
    progress.append(bar, element("span", `${model.done.length} of ${model.total} done`, "subtle"));
    overview.append(progress);
  }

  // 1. What needs me: only real blocks and decisions, never invented ones.
  const needs = block("Needs you", "alert");
  let needCount = 0;
  if (runNeeds && summary) {
    needs.append(element("p", summary.text, "project-next"), pageLink(summary.link.label, summary.link.url, "console-primary-link"));
    needCount += 1;
  }
  if (inputRows) {
    needs.append(pageLink(`${inputRows} decision${inputRows === 1 ? "" : "s"} waiting · Open inbox`, "#inbox", "secondary-link"));
    needCount += 1;
  }
  for (const task of model.needs.slice(0, 3)) {
    needs.append(taskRow(task, "Blocked or waiting on your input", {key: "needs_input", label: "Needs input"}));
    needCount += 1;
  }
  if (needCount) overview.append(needs);

  // 2. What is running and who.
  const workers = [...model.running.map((task) => ({task, assigned: false})), ...model.assigned.map((task) => ({task, assigned: true}))];
  // Queued and dispatched work is never shown as running: it is waiting or handed off, not confirmed.
  const queuedWork = [
    ...model.dispatched.map((task) => ({task, note: task.queue_paused === true ? "Dispatched · queue paused" : "Dispatched · not confirmed running",
      tone: {key: task.queue_paused === true ? "paused" : "dispatched", label: task.queue_paused === true ? "Paused" : "Dispatched"}})),
    ...model.queued.map((task) => ({task, note: "Queued · not started", tone: {key: "queued", label: "Queued"}}))
  ];
  const liveSessions = sessionRows.filter((row) => workspaceRunning.has(row.status) && row.status !== "assigned" && typeof row.id === "string");
  if (!needCount) {
    overview.append(element("p", workspaceClearMessage(model, {sessionsKnown: Boolean(sessions) && sessions.available !== false,
      liveSessions: liveSessions.length, queued: Boolean(queueView)}), "project-clear"));
  }
  if (active || workers.length || queuedWork.length || liveSessions.length || queueView) {
    const running = block(workers.some((item) => !item.assigned) || liveSessions.length ? "Running now" : "In progress");
    if (active) running.append(goal);
    for (const {task, note, tone} of queuedWork) running.append(taskRow(task, task.queue_session ? `${note} · ${task.queue_session}` : note, tone));
    for (const {task, assigned} of workers) {
      const who = task.agent ? `${assigned ? "Assigned to" : "Worker"} ${task.agent}` : "No worker named";
      running.append(taskRow(task, assigned ? `${who} · not confirmed running${task.stale ? " · stale" : ""}` : who,
        assigned ? {key: task.stale ? "stale" : "assigned", label: task.stale ? "Stale" : "Assigned"} : {key: "running", label: "Running"}));
    }
    for (const session of liveSessions.slice(0, 5)) {
      const label = [session.task_id || session.task || session.id, session.provider].filter(Boolean).join(" · ");
      const link = pageLink(label, `#sessions/${encodeURIComponent(session.id)}`, "secondary-link session-link");
      link.prepend(sessionTypeBadge(session.session_type));
      running.append(link);
    }
    if (queueView) {
      const queue = element("div", null, "project-queue");
      queue.setAttribute("aria-label", "Worker queue");
      queue.append(element("p", queueView.text, "subtle"));
      for (const worker of queueView.workers) {
        if (liveSessions.slice(0, 5).some((row) => row.id === worker.session)) continue;
        const link = pageLink(`${worker.task} · ${worker.session}`, `#sessions/${encodeURIComponent(worker.session)}`, "secondary-link session-link");
        link.prepend(sessionTypeBadge(sessionRows.find((row) => row.id === worker.session)?.session_type || worker.session_type));
        queue.append(link);
      }
      running.append(queue);
    }
    overview.append(running);
  }

  if (model.review.length) {
    const section = block("Review");
    for (const task of model.review.slice(0, 3)) {
      section.append(taskRow(task, "Worker finished. No completed ledger entry yet.", {key: "review", label: "Review"}));
    }
    if (model.review.length > 3) section.append(element("p", `${model.review.length - 3} more in review. Open the task board for all.`, "subtle"));
    overview.append(section);
  }

  // 3. What is next and why anything is waiting.
  const next = model.ready[0];
  if (next) {
    const section = block("Up next");
    const meta = element("div", null, "project-next-meta");
    meta.append(badge("ready", "Ready to start"),
      element("span", next.agent ? `Assigned to ${next.agent} · not started` : "No worker assigned", "subtle"));
    const title = element("div", null, "project-task project-task-lead");
    title.append(taskEntry(next), meta);
    section.append(title);
    const prerequisites = model.prerequisites(next);
    if (prerequisites.length) section.append(element("p", `Prerequisites done: ${prerequisites.join(", ")}`, "subtle"));
    if (!runDriven) {
      section.append(workspaceStarter(workspaceTaskPrompt(next, prerequisites), "Ask your agent to start it",
        "Copy request for this task", true));
    } else if (active) {
      section.append(pageLink(summary.link.label, summary.link.url, "secondary-link"));
    }
    if (model.ready.length > 1) section.append(element("p", `${model.ready.length - 1} more ready after this.`, "subtle"));
    overview.append(section);
  }
  if (model.waiting.length) {
    const section = block("Waiting");
    for (const {task, reason} of model.waiting.slice(0, 3)) section.append(taskRow(task, reason, {key: "pending", label: "Waiting"}));
    if (model.waiting.length > 3) section.append(element("p", `${model.waiting.length - 3} more waiting. Open Tasks for the full list.`, "subtle"));
    overview.append(section);
  }
  if (model.paused.length) {
    const section = block("Paused");
    for (const task of model.paused.slice(0, 3)) section.append(taskRow(task, "Paused. Nothing runs until resumed.", {key: "paused", label: "Paused"}));
    if (model.paused.length > 3) section.append(element("p", `${model.paused.length - 3} more paused. Open Tasks for the full list.`, "subtle"));
    overview.append(section);
  }
  if (!hasTasks && !active) {
    const outcome = element("div", null, "project-outcome");
    outcome.append(element("p", "Nothing is planned yet. Send your coding agent the outcome you want; Orbit drafts a plan for you to review before any work starts.", "project-next"),
      workspaceStarter(workspaceAutoPrompt, "Describe an outcome in chat", "Copy prompt for your agent", true),
      pageLink("Or open New workflow", "#orchestrator/new", "secondary-link"));
    overview.append(outcome);
  } else if (hasTasks && model.done.length === model.total && !needCount && !active) {
    const outcome = element("div", null, "project-outcome");
    outcome.append(element("p", "All tasks are done. Describe the next outcome in chat to plan more work.", "project-next"),
      workspaceStarter(workspaceAutoPrompt, "Plan what comes next", "Copy prompt for your agent", true));
    overview.append(outcome);
  }

  // 4. What finished, with whatever evidence and timing the snapshot records.
  if (model.done.length) {
    const section = block("Finished");
    for (const task of model.done.slice(0, 3)) {
      const evidence = list(task.evidence);
      const stamp = task.completed_at || task.finished_at;
      const note = [stamp && Number.isFinite(Date.parse(stamp)) ? workspaceWhen(stamp) : "",
        evidence.length ? `${evidence.length} artifact${evidence.length === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · ");
      section.append(taskRow(task, note, {key: "completed", label: "Done"}));
    }
    if (model.done.length > 3) section.append(element("p", `${model.done.length - 3} earlier completed. Open Tasks for all.`, "subtle"));
    overview.append(section);
  }

  const links = element("div", null, "workspace-actions project-links");
  links.append(pageLink("Task board · " + tasks.length, "#tasks/board", "secondary-link"),
    pageLink("Task list", "#tasks", "secondary-link"),
    pageLink(sessions?.available === false || !sessions ? "Sessions" : "Sessions · " + sessionRows.length, "#sessions", "secondary-link"),
    pageLink("Projects · " + (1 + projectDirectory.filter((p) => p.id !== hostProject).length), "#projects", "secondary-link"),
    pageLink("New workflow", "#orchestrator/new", "secondary-link"));
  overview.append(links);
}

// Pure grouping of the task pool into the five owner questions. "assigned" is never "running".
function workspaceOverviewModel(pool, run) {
  const index = new Map(pool.map((task) => [task.id, task]));
  const model = {total: pool.length, needs: [], running: [], assigned: [], ready: [], waiting: [], paused: [], done: [],
    queued: [], dispatched: [], review: []};
  const finished = (id) => ["completed", "done"].includes(index.get(id)?.status);
  const name = (id) => index.get(id)?.title || id;
  for (const task of pool) {
    const group = workspaceTaskGroup(task, index, run);
    if (group === "running") model[task.status === "assigned" ? "assigned" : "running"].push(task);
    else if (group === "planned") model.ready.push(task);
    else if (group === "waiting") {
      const unmet = list(task.dependencies).filter((dep) => !finished(dep));
      const reason = unmet.length ? `Waiting for ${unmet.map(name).join(", ")}`
        : run && run.status === "ready" ? "Waiting for plan approval" : "Not ready to start";
      model.waiting.push({task, reason});
    } else model[group].push(task);
  }
  model.prerequisites = (task) => list(task.dependencies).filter(finished).map(name);
  // Newest recorded completion first; tasks without a parseable time keep their order after dated ones.
  const stamp = (task) => Date.parse(task.completed_at || task.finished_at || "");
  model.done = model.done.map((task, order) => ({task, order, time: stamp(task)}))
    .sort((a, b) => (Number.isFinite(b.time) - Number.isFinite(a.time)) || (Number.isFinite(a.time) && Number.isFinite(b.time) ? b.time - a.time : 0) || a.order - b.order)
    .map((entry) => entry.task);
  return model;
}

// Only claims a task is ready with no worker when nothing is known to be running or queued.
function workspaceClearMessage(model, {sessionsKnown, liveSessions, queued}) {
  const idle = sessionsKnown && !liveSessions && !queued && !model.running.length && !model.assigned.length
    && !model.queued.length && !model.dispatched.length && !model.review.length;
  if (idle && model.ready.length) {
    return `No worker is running. ${model.ready.length === 1 ? "One task is" : `${model.ready.length} tasks are`} ready.`;
  }
  return "No open decisions recorded.";
}

// A request for exactly one task. Copying it never launches anything.
function workspaceTaskPrompt(task, prerequisites = []) {
  const label = task.title || task.id;
  const needs = prerequisites.length ? `Orbit records these prerequisites as complete: ${prerequisites.join(", ")}. Confirm that before you begin.`
    : "Orbit records no prerequisites for it.";
  return `Use this project's installed Orbit. Work only on the task "${label}" (id ${task.id}). ${needs} `
    + "If the title names a real-world requirement (an account, access, approval, purchase or external system), verify it is actually satisfied before starting and ask me if it is not. "
    + "Delegate the work to Orbit workers rather than doing it yourself. "
    + "Show me your plan before starting, do not start any other task, and record evidence when you finish.";
}

function renderWorkspaceAttention(state, mount, rows) {
  const candidates = rows.filter(workspaceNeedsInput);
  const directRuns = new Set(candidates.filter((row) => row.inbox_kind === "workflow_question").map((row) => row.run_id));
  const decisions = workspacePriorityRows(candidates.filter((row) => row.kind !== "orchestrator" || !directRuns.has(row.source_id)));
  const matching = decisions.slice(0, 5);
  const connection = v17Client(state).connection;
  const titles = new Map(rows.filter((row) => row.kind === "orchestrator").map((row) => [row.source_id, row.custom_title]));
  const key = JSON.stringify([matching, decisions.length, [...titles], Boolean(consoleSection(state, "subscriptions")), connection]);
  if (mount.key === key) return;
  mount.key = key;
  const header = element("div", null, "workspace-section-heading");
  const title = element("h2", "Needs your input");
  if (matching.length) title.append(badge("needs_input", String(decisions.length)));
  const shortcuts = element("div", null, "workspace-actions");
  shortcuts.append(pageLink("Open decision inbox", "#inbox", "secondary-link"));
  if (consoleSection(state, "subscriptions")) shortcuts.append(pageLink("Subscription quotas", "#settings/subscriptions"));
  const live = badge(connection, {live: "Live updates", connecting: "Connecting…", reconnecting: "Reconnecting", idle: "Saved state"}[connection]);
  live.setAttribute("role", "status");
  shortcuts.append(live);
  header.append(title, shortcuts);
  const cards = element("div", null, "workspace-decision-cards");
  for (const row of matching) {
    const card = element("article", null, "workspace-decision");
    const open = workspaceThreadDestination(row, true);
    const decisionName = titles.get(row.run_id) || row.title || row.source_id || row.id;
    const trigger = action(decisionName, () => selectWorkspaceThread(state, row.id));
    trigger.classList.add("decision-title");
    card.append(trigger, badge(row.status, row.inbox_kind === "workflow_question" ? "Workflow question" : v17Label(row.status)),
      pageLink(open.label, open.url, "secondary-link"));
    cards.append(card);
  }
  mount.replaceChildren(header, cards.childElementCount ? cards : element("p", "No open decisions.", "subtle"));
}

function workspaceThreadDestination(row, decide = false) {
  const id = encodeURIComponent(row.source_id || "");
  if (row.inbox_kind === "workflow_question" && row.run_id) {
    return {label: "Answer in Orchestrator", url: `#orchestrator/${encodeURIComponent(row.run_id)}`};
  }
  if (row.inbox_kind === "approval") return {label: "Review approval", url: `#inbox/${id}`};
  if (row.kind === "orchestrator") return {label: decide ? "Review workflow" : "Open Orchestrator", url: `#orchestrator/${id}`};
  if (row.kind === "session") return {label: "Open worker session", url: `#sessions/${id}`};
  if (row.kind === "task" && row.run_id) return {label: "Open workflow task graph", url: `#orchestrator/${encodeURIComponent(row.run_id)}`};
  if (row.kind === "task" && !decide) return {label: "Find task", url: "#tasks"};
  return {label: "Review in Inbox", url: "#inbox"};
}

function renderWorkspaceThread(state, pane, id, details, row, session) {
  const header = element("div", null, "workspace-section-heading");
  const title = element("h2", row?.title || row?.source_id || "Thread");
  title.tabIndex = -1;
  pane.setAttribute("aria-label", title.textContent);
  header.append(title, action("Close thread", () => {
    const client = workspaceClient(state);
    client.selected = client.selected.filter((key) => key !== id);
    client.details.delete(id);
    renderAgentWorkspace(state, "workspace");
    byId("workspace-v18").querySelectorAll(".workspace-pane h2")[0]?.focus();
  }));
  pane.replaceChildren(header);
  const loading = !details && Boolean(writeToken(state));
  pane.setAttribute("aria-busy", String(loading));
  if (details?.error) {
    pane.append(element("p", "Could not load this thread.", "subtle"),
      action("Retry thread", () => loadWorkspaceThread(state, id, true)));
    return;
  }
  if (!row) return pane.append(element("p", loading ? "Loading thread…" : "This thread is unavailable.", "subtle"));
  const destination = workspaceThreadDestination(row);
  const meta = element("div", null, "workspace-actions");
  meta.append(badge(row.status, v17Label(row.status) || "Unknown"), element("span",
    [v17Label(row.kind), providerLabel(row.provider) || v17Label(row.provider), v17Label(row.freshness)].filter(Boolean).join(" · "), "subtle"));
  if (row.kind === "session") meta.prepend(sessionTypeBadge(session?.session_type || row.session_type));
  pane.append(meta);
  if (row.activity_at) pane.append(element("p", `Activity ${at(row.activity_at)}`, "subtle"));
  if (loading) {
    const skeleton = element("div", null, "thread-skeleton");
    skeleton.setAttribute("aria-hidden", "true");
    skeleton.append(element("i"), element("i"));
    pane.append(skeleton);
  }
  if (row.snoozed_until) pane.append(element("p", `Snoozed until ${at(row.snoozed_until)}`, "subtle"));
  const links = element("div", null, "workspace-actions");
  links.append(pageLink(destination.label, destination.url, "secondary-link"));
  pane.append(links);
  if (details) {
    if (row.inbox_kind === "approval") {
      const grant = list(consoleSection(state, "governance")?.approvals).find(({id}) => id === row.source_id);
      if (grant) pane.append(disclosed("Review execution grant", grantRecord(state, grant)));
    }
    if (row.inbox_kind === "question") {
      const question = list(consoleSection(state, "governance")?.questions).find(({id}) => id === row.source_id);
      if (question) pane.append(element("p", question.question),
        question.answer ? element("p", question.answer) : consoleForm(state, "governance.answer", "Post answer", [
          {id: "answer", label: "Your answer", multiline: true, maxLength: 1000}
        ], ({answer}) => ({id: question.id, answer})));
    }
    if (details.run) renderWorkspaceConversation(state, pane, details.run);
    else if (row.kind === "session") {
      if (row.metadata_only) pane.append(element("p", "Observation only.", "subtle"));
      if (session) pane.append(disclosed("Worker controls and turns", renderV17SessionRow(state, session)));
    }
    const family = workspaceThreadTree(state, details);
    if (family.childElementCount) pane.append(disclosed("Related threads", family));
    const timeline = list(details.timeline);
    if (timeline.length) pane.append(disclosed("Recorded activity", consoleRows(timeline, "", (entry) =>
      consoleRecord(v17Label(entry.kind || entry.type || entry.event) || "Activity", [at(entry.at || entry.timestamp),
        v17Label(entry.status)].join(" · ")))));
    pane.append(disclosed("Organize thread", workspaceOrganizeControls(state, row)));
  }
}

function workspaceThreadTree(state, details) {
  const projection = list(consoleSection(state, "workspace")?.items);
  const byParent = new Map();
  for (const row of projection) {
    if (!byParent.has(row.parent_id)) byParent.set(row.parent_id, []);
    byParent.get(row.parent_id).push(row);
  }
  function branch(children, visited, isParent = false) {
    const tree = element("ul", null, "workspace-relations");
    for (const row of children) {
      if (!row?.id || visited.has(row.id)) continue;
      visited.add(row.id);
      const line = element("li");
      const label = isParent ? "Parent" : v17Label(row.kind);
      line.append(action(`${label} · ${row.title || row.source_id || row.id}`,
        () => selectWorkspaceThread(state, row.id, true)), element("span", v17Label(row.status), "subtle"));
      const children = isParent ? [] : byParent.get(row.id) || [];
      if (children.length) line.append(branch(children, visited));
      tree.append(line);
    }
    return tree;
  }
  const visited = new Set([details.thread.id]);
  const family = branch([details.parent], visited, true);
  family.append(...branch(list(details.children), visited).children);
  return family;
}

function workspaceOrganizeControls(state, row) {
  const actions = element("div", null, "workspace-actions");
  const base = {id: row.id, ...(row.revision != null ? {expected_revision: row.revision} : {})};
  const control = (label, operation, extra = () => ({})) =>
    consoleAction(label, "workspace.update", () => ({...base, operation, ...extra()}));
  actions.append(control(row.pinned ? "Unpin thread" : "Pin thread", row.pinned ? "unpin" : "pin"));
  const now = () => Date.now();
  if (!row.settled) {
    actions.append(control("Snooze 1 hour", "snooze", () => ({until: new Date(now() + 3600000).toISOString()})),
      control("Settle thread", "settle"));
  }
  if (row.settled || row.snoozed_until) actions.append(control("Return to active", "reactivate"));
  const organizer = element("div", null, "console-rows");
  organizer.append(actions, consoleForm(state, "workspace.update", "Save display title", [
    {id: "title", label: "Display title", maxLength: 80, required: false, value: row.custom_title ?? ""}
  ], ({title}) => ({...base, operation: "rename", title: title || null})));
  return organizer;
}

function renderWorkspaceConversation(state, pane, run) {
  const log = element("div", null, "workspace-message-log");
  log.setAttribute("role", "log");
  log.setAttribute("aria-label", "Saved conversation messages");
  log.tabIndex = 0;
  const input = list(run.questions).find((question) => question.status === "open");
  let openQuestionId;
  for (const item of v17Messages(run)) {
    const message = element("article", null, "workspace-message");
    const author = item.author === "operator" ? "You" : item.author === "controller" ? "Orchestrator" : v17Label(item.author);
    const content = element("p", item.text);
    if (!openQuestionId && item.author === "controller" && item.text === input?.text) {
      content.id = `workspace-question-${run.id}`;
      openQuestionId = content.id;
    }
    message.append(element("strong", author || "Recorded message"), content);
    log.append(message);
  }
  if (log.childElementCount) {
    const activity = element("section", null, "work-detail-group");
    activity.setAttribute("aria-label", "Activity");
    activity.append(element("h3", "Activity"), log);
    pane.append(activity);
    log.scrollTop = log.scrollHeight;
  }
  if (input?.id) {
    const form = consoleForm(state, "orchestrator.answer", "Send answer", [
      {id: "answer", label: openQuestionId ? "Your answer" : input.text || "Your answer", multiline: true, maxLength: 4000}
    ], ({answer}) => ({id: run.id, question_id: input.id, answer}));
    if (openQuestionId) form.querySelector("textarea").setAttribute("aria-describedby", openQuestionId);
    pane.append(form);
  }
  if (run.attention) pane.append(renderV17Decision(state, run));
  const continuity = renderContinuityStatus(run);
  if (continuity) pane.append(continuity);
  if (run.policy && run.approval_digest) pane.append(disclosed("Review execution approval", renderV17PolicyReview(state, run)));
  if (run.proposal?.id || run.quality?.run_id) {
    const evidence = element("section", null, "work-detail-group");
    evidence.setAttribute("aria-label", "Evidence");
    const related = element("div", null, "workspace-actions");
    if (run.proposal?.id) related.append(pageLink("Review candidate diff", `#review/${encodeURIComponent(run.proposal.id)}`));
    if (run.quality?.run_id) related.append(pageLink("Review test evidence", `#review/${encodeURIComponent(run.proposal?.id || "")}/${encodeURIComponent(run.quality.run_id)}`));
    evidence.append(element("h3", "Evidence"), related);
    pane.append(evidence);
  }
}
