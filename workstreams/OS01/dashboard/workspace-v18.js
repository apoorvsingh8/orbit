"use strict";

const workspaceClients = new WeakMap();
const workspaceFilters = [["all", "All threads"], ["attention", "Needs input"], ["active", "Active"],
  ["pinned", "Pinned"], ["snoozed", "Snoozed"], ["settled", "Settled"]];

function workspaceStarter(prompt = "Read this project's instructions and use its installed Orbit. Draft a workflow for [the outcome I want] and show me the plan and any decisions before starting work.",
  heading = "Start in Codex or Claude Code", label = "Copy starter prompt") {
  const panel = element("section", null, "workspace-starter");
  const title = element("h3", heading);
  const request = element("p", prompt, "workspace-starter-text");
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
  panel.append(title, request, manual, controls);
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
  const overview = mount.parts.overview;
  const key = JSON.stringify([name, tasks, sessions?.available, sessionRows.map(r => [r.id, r.status]), projectDirectory]);
  if (overview.signature !== key) {
    overview.signature = key;
    const open = tasks.filter(t => t.status !== "completed");
    const header = element("div", null, "workspace-section-heading");
    header.append(element("h2", name), badge("current", (tasks.length - open.length) + " of " + tasks.length + " done"));
    const links = element("div", null, "workspace-actions");
    links.append(pageLink("Tasks · " + tasks.length, "#tasks", "secondary-link"),
      pageLink(sessions?.available === false || !sessions ? "Sessions" : "Sessions · " + sessionRows.length, "#sessions", "secondary-link"),
      pageLink("New workflow", "#orchestrator/new", "console-primary-link"),
      pageLink("Projects · " + (1 + projectDirectory.filter(p => p.id !== hostProject).length), "#projects", "secondary-link"));
    overview.replaceChildren(header, links);
    const ordered = [...open, ...tasks.filter(t => t.status === "completed").reverse()];
    for (const task of ordered.slice(0, 6)) {
      const row = element("div", null, "project-task");
      row.append(taskButton(task));
      if (task.agent) row.append(element("span", task.agent, "subtle"));
      row.append(badge(taskStatus(task)));
      overview.append(row);
    }
    if (ordered.length > 6) overview.append(pageLink("View all tasks", "#tasks", "secondary-link"));
  }
  const firstUse = !client.selected.length && !narrowed && !list(view.items).length
    && !Object.values(view.sources || {}).includes("unavailable");
  shell.hidden = firstUse && Boolean(tasks.length || sessionRows.length || list(snapshot?.workstreams).length);
  attention.hidden = sidebar.hidden = firstUse;
  if (shell.hidden) return;
  shell.classList.toggle("workspace-layout-empty", firstUse);
  if (!firstUse) renderWorkspaceAttention(state, attention, list(view.items));
  const source = narrowed ? client.rows : client.rows || view;
  const visible = workspacePriorityRows(list(source?.items));
  const rowKey = JSON.stringify([visible, client.selected, client.loading, client.error, source?.next_offset, client.offset, writeToken(state) !== ""]);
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
      const button = element("button", row.title || row.source_id || row.id, "workspace-thread-title");
      button.type = "button";
      button.setAttribute("aria-pressed", String(client.selected.includes(row.id)));
      button.addEventListener("click", () => selectWorkspaceThread(state, row.id));
      const body = element("div", null, "workspace-thread-text");
      const meta = element("div", null, "workspace-thread-meta");
      const needsInput = workspaceNeedsInput(row);
      meta.append(element("span", v17Label(row.kind), "subtle"),
        badge(needsInput ? "needs_input" : row.status, needsInput ? "Needs input" : v17Label(row.status)));
      if (row.pinned) meta.append(badge("pinned", "Pinned"));
      if (row.snoozed_until) meta.append(badge("snoozed", "Snoozed"));
      body.append(button, meta);
      card.append(body);
      if (client.selected.length && !client.selected.includes(row.id)) {
        const compare = action("Compare", () => selectWorkspaceThread(state, row.id, true));
        compare.classList.add("compare-button");
        compare.setAttribute("aria-label", `Compare ${row.title || row.source_id || row.id}`);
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
        card.append(workspaceStarter(), actions);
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
