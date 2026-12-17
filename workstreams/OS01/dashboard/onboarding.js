"use strict";

const codingPlans = {
  codex: ["Codex", "Use the Codex CLI with your coding plan."],
  claude: ["Claude Code", "Use the Claude Code CLI with your coding plan."],
  local: ["Local models", "Use Ollama or LM Studio on this computer."],
  manual: ["Other or manual", "Work with another tool or record work yourself."],
  none: ["None for now", "Set up a coding plan when you need one."]
};

const settingsPath = "/api/v1/settings";
let onboarding = {phase: "idle", record: null, draft: null, view: null};

function resetOnboarding() {
  onboarding = {phase: "idle", record: null, draft: null, view: null};
}

function settingsRecord(data) {
  return data?.schema_version === 1 && Array.isArray(data.plans)
    && data.plans.every((id) => Object.hasOwn(codingPlans, id));
}

async function loadOnboarding({reload = false, preserveDraft = false} = {}) {
  if (!snapshot || selectedProject) return;
  const context = onboarding;
  if (context.phase === "loading" || context.saving || (!reload && context.phase !== "idle")) return;
  context.phase = "loading";
  if (reload) render();
  try {
    const response = await fetch(settingsPath, {cache: "no-store", signal: AbortSignal.timeout(8000)});
    const data = await response.json().catch(() => null);
    if (context !== onboarding || selectedProject) return;
    if (response.status === 404 || response.status === 501) {
      context.phase = "unsupported";
      context.record = null;
    } else {
      if (!response.ok || !settingsRecord(data)) throw new Error("Settings could not be read.");
      context.phase = "ready";
      context.record = data;
      if (!preserveDraft) context.draft = null;
    }
  } catch {
    if (context !== onboarding || selectedProject) return;
    context.phase = "failed";
  }
  context.view = null;
  render();
}

function pageLink(label, href, style) {
  const link = element("a", label, style);
  link.href = href;
  return link;
}

function smallSettingsPanel(message, retry = false) {
  const panel = element("section", null, "panel settings-empty");
  panel.append(element("p", message));
  if (retry) {
    const button = element("button", "Try again");
    button.type = "button";
    button.addEventListener("click", () => {
      loadOnboarding({reload: true, preserveDraft: true});
    });
    panel.append(button);
  }
  return panel;
}

function codingPlanDraft(record) {
  const selected = record.plans.filter((id) => id !== "none");
  return {plans: selected.length ? [...new Set(selected)] : ["none"],
    preferred_worker: selected.includes(record.preferred_worker) ? record.preferred_worker : null};
}

function workerDetection(plan, routes) {
  const route = list(routes).find((row) => row.plan === plan);
  return list(route?.workers).filter((worker) => typeof worker.executable === "string");
}

function copyRequest(label, request, confirmation) {
  const form = element("div", null, "copy-request");
  const button = element("button", label, "primary-button");
  button.type = "button";
  const status = element("p", "", "settings-feedback subtle");
  status.setAttribute("role", "status");
  button.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(request);
      status.textContent = confirmation;
    } catch {
      status.textContent = request;
    }
  });
  form.append(button, status);
  return form;
}

function workspaceSetupRequest(record, newlyAdded = []) {
  const plans = record.plans.filter((id) => id === "codex" || id === "claude");
  const statuses = new Map(list(record.routes).map((route) => [route.plan, route.skill_status]));
  const unverified = (id) => !["present", "missing"].includes(statuses.get(id));
  const pending = plans.filter((id) => statuses.get(id) === "missing" || (unverified(id) && newlyAdded.includes(id)));
  const unknown = plans.some(unverified);
  if (!pending.length && !unknown) return null;

  const names = pending.map((id) => codingPlans[id][0]).join(" and ");
  const instructions = names
    ? `Copy the request and paste it into your coding agent to apply the saved ${names} setup.`
    : "If you still need workspace skill setup, copy the request and paste it into your coding agent.";
  const request = "Please finish Orbit setup for this workspace using its saved coding plans. "
    + "Read PROJECT-OS.md to find the installed Orbit launcher and workspace path. "
    + "Run the installed setup.py from that installation for this workspace with no plan arguments so it reuses the saved choices. "
    + "Limit the operation to workspace-local setup and the dashboard.";
  const box = element("div", null, "plan-setup-request");
  box.append(element("h3", "Workspace skill setup"),
    element("p", instructions, "subtle"),
    copyRequest("Copy setup request", request, "Setup request copied."));
  return box;
}

function nextSteps(draft, record) {
  const cards = [];
  if (draft.plans.includes("none")) {
    cards.push(element("p", "You can start with a task and add a coding plan later.", "subtle"));
  }
  for (const id of draft.plans.filter((id) => id !== "none")) {
    const group = element("div", null, "plan-next-item");
    group.append(element("h3", codingPlans[id][0]));
    for (const worker of workerDetection(id, record.routes)) {
      const found = worker.installation === "detected";
      const row = element("div", null, "plan-discovery");
      row.append(element("span", worker.executable),
        badge(found ? "ready" : "pending", found ? "Executable found" : "Executable missing"));
      group.append(row);
    }
    if (id === "manual") group.append(element("p", "Use Tasks to track work and record evidence.", "subtle"));
    else if (id === "local") group.append(element("p", "Start your local runner, then choose an exact model before approving work.", "subtle"));
    else group.append(element("p", "Verify your coding subscription and choose an exact model before approving work.", "subtle"));
    cards.push(group);
  }
  const executablePlans = draft.plans.some((id) => ["codex", "claude", "local"].includes(id));
  if (executablePlans) {
    cards.push(element("p", "Discovery checks local executables. Account, model, and service readiness are unverified.", "subtle"));
  }
  return cards;
}

function renderOnboarding(page) {
  const panel = byId("onboarding");
  panel.hidden = page !== "settings" && page !== "onboarding";
  if (panel.hidden) return;
  if (page === "onboarding") {
    renderGuide(panel);
    return;
  }

  const context = onboarding;
  let view;
  if (selectedProject) {
    view = smallSettingsPanel("Open this workspace’s own dashboard to edit its coding plans.");
  } else if (context.phase === "failed") {
    view = smallSettingsPanel("Project settings could not be read.", true);
  } else if (context.phase === "unsupported") {
    view = smallSettingsPanel("Open the dashboard through Orbit setup to manage coding plans.");
  } else if (context.phase === "loading" || !context.record) {
    view = smallSettingsPanel("Loading project settings…");
  } else {
    if (!context.view) context.view = codingPlanForm(context);
    view = context.view;
  }
  if (panel.firstElementChild !== view) panel.replaceChildren(view);
}

function codingPlanForm(context) {
  const record = context.record;
  const draft = context.draft ??= codingPlanDraft(record);
  const writable = record.writable === true && typeof record.csrf_token === "string" && Boolean(record.csrf_token);
  const layout = element("div", null, "settings-grid");
  const panel = element("section", null, "panel settings-main");
  const form = element("form", null, "settings-form");
  const fieldset = element("fieldset", null, "plan-fieldset");
  const legend = element("legend", "Coding plans");
  fieldset.append(legend);
  const choices = element("div", null, "plan-choices");
  const inputs = new Map();

  for (const [id, [title, description]] of Object.entries(codingPlans)) {
    const label = element("label", null, "plan-option");
    const input = element("input");
    input.type = "checkbox";
    input.name = "plans";
    input.value = id;
    input.disabled = !writable;
    const copy = element("span");
    const name = element("strong", title);
    const hint = element("span", description, "subtle");
    name.id = `plan-name-${id}`;
    hint.id = `plan-description-${id}`;
    input.setAttribute("aria-labelledby", name.id);
    input.setAttribute("aria-describedby", hint.id);
    copy.append(name, hint);
    label.append(input, copy);
    choices.append(label);
    inputs.set(id, input);
    input.addEventListener("change", () => {
      if (input.checked && id === "none") draft.plans = ["none"];
      else {
        const plans = [...inputs].filter(([key, field]) => key !== "none" && field.checked).map(([key]) => key);
        draft.plans = plans.length ? plans : ["none"];
      }
      if (!draft.plans.includes(draft.preferred_worker)) draft.preferred_worker = null;
      update();
    });
  }
  fieldset.append(choices);
  form.append(fieldset);

  const preferred = element("label", "Preferred plan (optional)", "plan-preferred");
  const select = element("select");
  select.addEventListener("change", () => { draft.preferred_worker = select.value || null; });
  preferred.append(select);
  form.append(preferred);
  const workerSetup = element("div", null, "settings-worker-setup");
  workerSetup.append(element("p", "Save your plans, then authorize automatic workers in your coding chat.", "subtle"));
  workerSetup.append(copyRequest("Copy worker setup request",
    "Review this Orbit project's saved coding plans. Confirm exact subscription models and a total turn allowance with me. Use installed setup.py --team-route PLAN=MODEL --team-turns COUNT for approved routes only. For Claude verify Usage credits are disabled before adding --claude-credits-off. Check team --status and report the result here.",
    "Worker setup request copied."));
  const actions = element("div", null, "settings-actions");
  const status = element("p", context.message || "", "settings-feedback subtle");
  status.setAttribute("role", "status");
  const save = element("button", "Save settings", "primary-button");
  save.type = "submit";
  save.hidden = !writable;
  const skip = element("a", writable ? "Skip for now" : "Back to overview");
  skip.href = "#overview";
  skip.addEventListener("click", () => {
    context.draft = null;
    context.view = null;
    context.message = "";
  });
  actions.append(save, skip);
  if (!writable) form.append(element("p", "Settings are read-only here. Open the dashboard through Orbit setup to edit them.", "subtle"));
  form.append(actions, status);
  panel.append(form);

  const tips = element("section", null, "panel settings-next");
  const header = element("header", null, "panel-heading");
  header.append(element("h2", "Next steps"), pageLink("Open setup guide", "#onboarding"));
  const content = element("div", null, "plan-next-body");
  tips.append(header, content, workerSetup);
  layout.append(panel, tips);

  function update() {
    for (const [id, input] of inputs) input.checked = draft.plans.includes(id);
    const options = draft.plans.filter((id) => id !== "none");
    const first = element("option", "No preference");
    first.value = "";
    select.replaceChildren(first, ...options.map((id) => {
      const option = element("option", codingPlans[id][0]);
      option.value = id;
      return option;
    }));
    select.value = draft.preferred_worker || "";
    select.disabled = !writable || options.length === 0;
    const setup = writable && workspaceSetupRequest(record, context.setupPending);
    content.replaceChildren(...nextSteps(draft, record), ...(setup ? [setup] : []));
  }

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (!writable || selectedProject || context !== onboarding || context.phase !== "ready" || context.saving) return;
    context.saving = true;
    save.disabled = true;
    fieldset.disabled = true;
    preferred.inert = true;
    status.textContent = "Saving…";
    try {
      const response = await fetch(settingsPath, {
        method: "PUT", credentials: "same-origin", signal: AbortSignal.timeout(8000),
        headers: {"Content-Type": "application/json", "X-Project-OS-CSRF": record.csrf_token},
        body: JSON.stringify({plans: draft.plans, preferred_worker: draft.preferred_worker})
      });
      const data = await response.json().catch(() => null);
      if (context !== onboarding || selectedProject) return;
      if (response.status === 403) {
        context.saving = false;
        context.message = "Settings access changed. Review your choices and try again.";
        await loadOnboarding({reload: true, preserveDraft: true});
      } else if (!response.ok || !settingsRecord(data)) {
        status.textContent = "Settings could not be saved. Your choices are still here.";
      } else {
        const previous = list(context.setupPending);
        context.setupPending = data.plans.filter((id) => previous.includes(id) || !record.plans.includes(id));
        context.record = data;
        context.draft = null;
        context.view = null;
        context.message = "Settings saved.";
        render();
        byId("onboarding").querySelector(".settings-feedback")?.scrollIntoView({block: "nearest"});
        const feedback = byId("onboarding").querySelector(".settings-feedback");
        feedback?.setAttribute("tabindex", "-1");
        feedback?.focus({preventScroll: true});
      }
    } catch {
      if (context === onboarding) status.textContent = "Settings could not be saved. Try again.";
    } finally {
      context.saving = false;
      save.disabled = false;
      fieldset.disabled = false;
      preferred.inert = false;
    }
  });

  update();
  return layout;
}

function starterOverview() {
  const group = element("div", null, "starter-grid");
  const starter = element("section", null, "panel starter-primary");
  starter.append(element("h2", "Start with a task"),
    element("p", "Ask your coding agent to record your first task."));
  const actions = element("div", null, "settings-actions");
  const prompt = "Use Orbit in the workspace we just set up. Ask what I want to accomplish, then record the first task and show it in the dashboard.";
  actions.append(copyRequest("Copy starter prompt", prompt, "Starter prompt copied."), pageLink("View tasks", "#tasks"),
    pageLink("Open setup guide", "#onboarding"));
  starter.append(actions);

  const choices = element("section", null, "panel starter-preferences");
  choices.append(element("h2", "Coding plans"));
  const saved = selectedProject ? null : onboarding.record;
  if (saved?.plans.some((id) => id !== "none")) {
    const selected = saved.plans.filter((id) => id !== "none").map((id) => codingPlans[id][0]);
    choices.append(element("p", selected.join(" · ")));
    if (saved.preferred_worker && Object.hasOwn(codingPlans, saved.preferred_worker)) {
      choices.append(element("p", `Preferred plan · ${codingPlans[saved.preferred_worker][0]}`, "subtle"));
    }
  } else if (saved) {
    choices.append(element("p", "No coding plans selected.", "subtle"));
  } else if (selectedProject) {
    choices.append(element("p", "Use this workspace’s own dashboard to manage its plans.", "subtle"));
  } else {
    choices.append(element("p", onboarding.phase === "loading" ? "Reading saved plans…" : "Manage preferences from Settings.", "subtle"));
  }
  choices.append(pageLink("Open settings", "#settings"));
  group.append(starter, choices);
  return group;
}

const guideSteps = ["project", "tools", "check", "goal", "finish"];
const guideHeadings = {
  project: "Confirm your project", tools: "Choose coding tools", check: "Check this computer",
  goal: "Choose your first goal", finish: "Setup complete"
};

function guideState() {
  return onboarding.guide ??= {page: "idle", record: null, view: null, fault: "", pending: null, retry: null};
}

function validGuide(record, project) {
  return record?.schema_version === 1 && record.project_id === project && guideSteps.includes(record.step)
    && Number.isInteger(record.revision) && Array.isArray(record.plans) && Array.isArray(record.capabilities);
}

async function loadGuide({reload = false} = {}) {
  const guide = guideState();
  const state = currentConsole();
  const project = snapshot?.project?.id;
  if (!project || guide.page === "loading" || guide.pending || (!reload && guide.page !== "idle")) return;
  guide.page = "loading";
  try {
    let consoleData = state.data;
    if (!consoleData || state.fault || reload) {
      const suffix = state.scope ? `?project=${encodeURIComponent(state.scope)}` : "";
      const response = await fetch(`/api/console${suffix}`, {cache: "no-store", signal: AbortSignal.timeout(8000)});
      if (!response.ok) throw new Error("Console unavailable");
      consoleData = await response.json();
    }
    if (guide !== guideState() || state !== currentConsole()) return;
    if (consoleData?.project_id !== project) throw new Error("Unexpected project response");
    const token = consoleData.writable === true && typeof consoleData.csrf_token === "string" ? consoleData.csrf_token : "";
    guide.token = token;
    if (!token) {
      guide.page = "readonly";
    } else {
      const request_id = crypto.randomUUID();
      const action = "lifecycle.guide.status";
      const response = await fetch("/api/commands", {
        method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(8000),
        headers: {"Content-Type": "application/json", "X-Project-OS-CSRF": token},
        body: JSON.stringify({action, request_id, payload: state.scope ? {_project: state.scope} : {}})
      });
      const reply = await response.json();
      if (guide !== guideState() || state !== currentConsole()) return;
      if (!response.ok || !reply.ok || reply.request_id !== request_id || reply.action !== action
          || reply.project_id !== project || !validGuide(reply.result, project)) throw new Error("Unexpected guide response");
      if (reply.result.revision !== guide.record?.revision) guide.retry = null;
      guide.record = reply.result;
      guide.page = "ready";
      guide.fault = "";
    }
  } catch {
    if (guide !== guideState() || state !== currentConsole()) return;
    guide.page = "failed";
  }
  guide.view = null;
  if (route()[0] === "onboarding") renderOnboarding("onboarding");
}

async function submitGuide(operation, fields = {}) {
  const guide = guideState();
  const state = currentConsole();
  const token = writeToken(state) || guide.token;
  if (guide.page !== "ready" || !token || guide.pending || !validGuide(guide.record, snapshot?.project?.id)) return;
  const payload = {operation, revision: guide.record.revision, ...fields, ...(state.scope ? {_project: state.scope} : {})};
  const sameRetry = guide.retry && JSON.stringify(guide.retry.payload) === JSON.stringify(payload);
  const request = sameRetry ? guide.retry : {action: "lifecycle.guide.update", request_id: crypto.randomUUID(), payload};
  guide.pending = request;
  guide.fault = "";
  const panel = byId("onboarding");
  panel.querySelector(".orbit-guide form")?.setAttribute("aria-busy", "true");
  const fieldset = panel.querySelector(".orbit-guide fieldset");
  if (fieldset) fieldset.disabled = true;
  const notice = panel.querySelector(".orbit-guide-status");
  if (notice) notice.textContent = "Saving…";
  try {
    const response = await fetch("/api/commands", {
      method: "POST", credentials: "same-origin", signal: AbortSignal.timeout(30000),
      headers: {"Content-Type": "application/json", "X-Project-OS-CSRF": token},
      body: JSON.stringify(request)
    });
    const reply = await response.json();
    if (guide !== guideState() || state !== currentConsole()) return;
    if (reply.request_id !== request.request_id || reply.project_id !== guide.record.project_id) throw new Error("Invalid receipt");
    if (!response.ok || !reply.ok || !validGuide(reply.result, guide.record.project_id)) {
      guide.retry = ["command_state_unavailable", "command_uncertain", "outcome_unconfirmed"].includes(reply.error?.code) ? request : null;
      guide.fault = "The step could not be saved. Reload progress or try again.";
    } else {
      guide.record = reply.result;
      guide.retry = null;
      guide.view = null;
    }
  } catch {
    if (guide !== guideState() || state !== currentConsole()) return;
    guide.retry = request;
    guide.fault = "Save was interrupted. Reload progress or try again.";
  } finally {
    guide.pending = null;
    if (guide === guideState() && state === currentConsole() && route()[0] === "onboarding") {
      if (fieldset) fieldset.disabled = false;
      panel.querySelector(".orbit-guide form")?.removeAttribute("aria-busy");
      if (notice) notice.textContent = guide.fault;
      panel.querySelector(".orbit-guide-reload")?.toggleAttribute("hidden", !guide.fault);
      renderOnboarding("onboarding");
      if (!guide.fault) panel.querySelector(".orbit-guide h2")?.focus();
    }
  }
}

function guideButton(label, action, style) {
  const button = element("button", label, style);
  button.type = "button";
  button.addEventListener("click", action);
  return button;
}

function renderGuide(panel) {
  const guide = guideState();
  let view;
  if (!snapshot) {
    view = smallSettingsPanel("Loading project setup…");
  } else if (guide.page === "readonly") {
    view = smallSettingsPanel("Open the project through Orbit setup to continue.");
  } else if (guide.page === "failed") {
    view = smallSettingsPanel("Project setup could not be read.");
    view.append(guideButton("Try again", () => loadGuide({reload: true})));
  } else if (guide.page !== "ready") {
    view = smallSettingsPanel("Loading project setup…");
    if (guide.page === "idle") queueMicrotask(() => loadGuide());
  } else {
    if (!guide.view) guide.view = guideForm(guide);
    view = guide.view;
  }
  if (panel.firstElementChild !== view) panel.replaceChildren(view);
}

function guideForm(guide) {
  const record = guide.record;
  const card = element("section", null, "panel orbit-guide");
  const heading = element("h2", record.status === "skipped" ? "Setup skipped" : guideHeadings[record.step]);
  heading.tabIndex = -1;
  let fields = () => ({});
  const form = element("form");
  const controls = element("fieldset");
  const navigation = element("nav", null, "orbit-guide-progress");
  navigation.setAttribute("aria-label", "Setup progress");
  const listNode = element("ol");
  for (const [step, title] of [["project", "Project"], ["tools", "Tools"], ["check", "Check"], ["goal", "Goal"]]) {
    const item = element("li", title);
    if (step === record.step) item.setAttribute("aria-current", "step");
    listNode.append(item);
  }
  navigation.append(listNode);
  if (!["completed", "skipped"].includes(record.status)) card.append(navigation);
  card.append(heading);

  if (record.status === "completed" || record.status === "skipped") {
    return guideSummary(card, record);
  }
  let primary = "Continue";
  if (record.status === "finishing") {
    controls.append(element("p", "Setup was interrupted. Continue from the saved choices."));
    primary = "Retry finish";
  } else if (record.step === "project") {
    const id = element("p", record.project_id, "orbit-guide-project");
    controls.append(id, element("p", "This is the project selected by your agent. Use the project picker to change it.", "subtle"));
  } else if (record.step === "tools") {
    fields = guideToolFields(controls, record);
  } else if (record.step === "check") {
    for (const plan of record.plans.filter((id) => codingPlans[id])) {
      const workers = workerDetection(plan, record.capabilities);
      const row = element("div", null, "orbit-guide-detection");
      row.append(element("strong", codingPlans[plan][0]));
      if (!workers.length) row.append(element("span", "No executable needed", "subtle"));
      for (const worker of workers) {
        row.append(element("span", `${worker.executable} · ${worker.installation === "detected" ? "found" : "not found"}`, "subtle"));
      }
      controls.append(row);
    }
    controls.append(element("p", "Sign-in, subscription, and model access are unverified.", "subtle"));
  } else if (record.step === "goal") {
    const label = element("label", "Goal (optional)", "orbit-guide-field");
    const input = element("textarea");
    input.rows = 4;
    input.maxLength = 1600;
    input.value = record.goal || "";
    input.placeholder = "What would you like to accomplish?";
    input.readOnly = Boolean(record.goal_id);
    label.append(input);
    controls.append(label, element("p", "Orbit saves a draft for your agent. Review and approval come later.", "subtle"));
    const walkthrough = element("label", null, "orbit-guide-check");
    const checkbox = element("input");
    checkbox.type = "checkbox";
    checkbox.checked = record.walkthrough === true;
    walkthrough.append(checkbox, element("span", "Show a short dashboard walkthrough"));
    controls.append(walkthrough);
    fields = () => ({...(record.goal_id ? {} : {goal: input.value.trim() || null}), walkthrough: checkbox.checked});
    primary = "Finish setup";
  }
  const actions = element("div", null, "settings-actions");
  if (record.step !== "project" && record.status !== "finishing") {
    actions.append(guideButton("Back", () => submitGuide("back", fields())));
  }
  const submit = element("button", primary, "primary-button");
  submit.type = "submit";
  actions.append(submit);
  if (record.status !== "finishing") actions.append(guideButton("Skip setup", () => submitGuide("skip")));
  if (record.settings_changed && record.status !== "finishing") {
    controls.append(guideButton("Review changed settings", () => submitGuide("reopen")));
  }
  controls.append(actions);
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    submitGuide("next", fields());
  });
  form.append(controls);
  card.append(form, guideFeedback(guide));
  return card;
}

function guideToolFields(controls, record) {
  const inputs = new Map();
  const choices = element("div", null, "orbit-guide-choices");
  for (const [plan, [label]] of Object.entries(codingPlans)) {
    const input = element("input");
    input.type = "checkbox";
    input.value = plan;
    input.checked = record.plans.includes(plan);
    const item = element("label", null, "orbit-guide-check");
    item.append(input, element("span", plan === "none" ? "Choose later" : label));
    choices.append(item);
    inputs.set(plan, input);
    input.addEventListener("change", () => {
      if (plan === "none" && input.checked) {
        for (const [id, choice] of inputs) if (id !== "none") choice.checked = false;
      } else if (plan !== "none" && input.checked) {
        inputs.get("none").checked = false;
      }
      syncPreferred();
    });
  }
  controls.append(choices);
  const field = element("label", "Preferred tool", "orbit-guide-field");
  const preferred = element("select");
  preferred.setAttribute("aria-label", "Preferred tool");
  field.append(preferred);
  controls.append(field);
  function syncPreferred(initial = record.preferred_worker) {
    const plans = [...inputs].filter(([id, input]) => id !== "none" && input.checked).map(([id]) => id);
    const defaultOption = element("option", "No preference");
    defaultOption.value = "";
    const previous = preferred.value || initial;
    preferred.replaceChildren(defaultOption, ...plans.map((plan) => {
      const option = element("option", codingPlans[plan][0]);
      option.value = plan;
      return option;
    }));
    preferred.value = plans.includes(previous) ? previous : "";
    field.hidden = plans.length < 2;
    return plans;
  }
  syncPreferred();
  return () => {
    const plans = [...inputs].filter(([id, input]) => id !== "none" && input.checked).map(([id]) => id);
    return {plans: plans.length ? plans : ["none"], preferred_worker: preferred.value || null};
  };
}

function guideFeedback(guide) {
  const box = element("div");
  const notice = element("p", guide.fault, "orbit-guide-status subtle");
  notice.setAttribute("role", "status");
  const reload = guideButton("Reload progress", () => loadGuide({reload: true}), "orbit-guide-reload");
  reload.hidden = !guide.fault;
  box.append(notice, reload);
  return box;
}

function guideSummary(card, record) {
  const form = element("form");
  const fieldset = element("fieldset");
  const actions = element("div", null, "settings-actions");
  const reopen = guideButton(record.status === "skipped" ? "Resume setup" : "Edit setup",
    () => submitGuide("reopen"));
  const workspace = pageLink("Open workspace", "#workspace", "primary-button");
  if (record.status === "completed") {
    const goal = record.goal_id && `#orchestrator/${encodeURIComponent(record.goal_id)}`;
    const prompt = goal
      ? `Continue in Orbit project ${record.project_id}. Review goal ${record.goal_id}, explain the next step, and ask before approving or starting any work.`
      : `Continue in Orbit project ${record.project_id}. Ask what I want to accomplish and draft a goal for review.`;
    fieldset.append(element("p", "Return to the coding agent you started with."));
    fieldset.append(copyRequest("Copy agent handoff", prompt, "Agent handoff copied."));
    if (goal) actions.append(pageLink("Review goal draft", goal));
    const preserved = Object.entries(record.skills || {}).filter(([, state]) => ["preserved", "blocked"].includes(state));
    if (preserved.length) fieldset.append(element("p", "Review existing agent guidance in the project. Orbit preserved it.", "subtle"));
    if (record.walkthrough) {
      const walkthrough = element("details", null, "orbit-guide-walkthrough");
      walkthrough.open = true;
      walkthrough.append(element("summary", "Dashboard walkthrough"));
      for (const [title, href, hint] of [["Workspace", "#workspace", "Find your work and recent agent activity."],
        ["Orchestrator", "#orchestrator", "Review a draft goal and its scope."],
        ["Inbox", "#inbox", "Review requests that need your approval."]]) {
        const step = element("p");
        step.append(pageLink(title, href), document.createTextNode(` · ${hint}`));
        walkthrough.append(step);
      }
      fieldset.append(walkthrough);
    }
  }
  actions.append(workspace, reopen);
  fieldset.append(actions);
  form.append(fieldset);
  card.append(form, guideFeedback(guideState()));
  return card;
}
