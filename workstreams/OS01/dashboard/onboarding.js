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
  const request = "Please finish Project OS setup for this workspace using its saved coding plans. "
    + "Read PROJECT-OS.md to find the installed Project OS launcher and workspace path. "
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
  panel.hidden = page !== "settings";
  if (panel.hidden) return;

  const context = onboarding;
  let view;
  if (selectedProject) {
    view = smallSettingsPanel("Open this workspace’s own dashboard to edit its coding plans.");
  } else if (context.phase === "failed") {
    view = smallSettingsPanel("Project settings could not be read.", true);
  } else if (context.phase === "unsupported") {
    view = smallSettingsPanel("Open the dashboard through Project OS setup to manage coding plans.");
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
  fieldset.append(legend, element("p", "Select the plans you use with this workspace.", "subtle"));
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
  form.append(preferred, element("p", "These preferences guide setup. Execution requires its own approval.", "subtle"));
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
  if (!writable) form.append(element("p", "Settings are read-only here. Open the dashboard through Project OS setup to edit them.", "subtle"));
  form.append(actions, status);
  panel.append(form);

  const tips = element("section", null, "panel settings-next");
  const header = element("header", null, "panel-heading");
  header.append(element("h2", "Next steps"));
  const content = element("div", null, "plan-next-body");
  tips.append(header, content);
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
    element("p", "Tell your coding agent what you want to accomplish. Ask it to record the first task here so you can track it."));
  const actions = element("div", null, "settings-actions");
  const prompt = "Use Project OS in the workspace we just set up. Ask what I want to accomplish, then record the first task and show it in the dashboard.";
  actions.append(copyRequest("Copy starter prompt", prompt, "Starter prompt copied."), pageLink("View tasks", "#tasks"));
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
    choices.append(element("p", "None selected. You can start with a task and choose a plan later.", "subtle"));
  } else if (selectedProject) {
    choices.append(element("p", "Use this workspace’s own dashboard to manage its plans.", "subtle"));
  } else {
    choices.append(element("p", onboarding.phase === "loading" ? "Reading saved plans…" : "Manage preferences from Settings.", "subtle"));
  }
  choices.append(pageLink("Open settings", "#settings"));
  group.append(starter, choices);
  return group;
}
