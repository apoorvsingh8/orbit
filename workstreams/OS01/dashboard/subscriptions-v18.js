"use strict";

function renderSubscriptionSettings(state) {
  const view = consoleSection(state, "subscriptions");
  if (!view || view.available === false) return [];
  const card = consoleCard("Subscription quotas", "Review recorded evidence and choose how the workspace treats stale or unknown capacity.");
  card.id = "subscription-settings";
  const cards = element("div", null, "workspace-quota");
  for (const item of list(view.items)) {
    const row = element("article", null, "workspace-window");
    row.append(element("h3", `${providerLabel(item.provider) || v17Label(item.provider)} · ${item.account}`),
      element("p", [v17Label(item.status), v17Label(item.source), item.latest_observed_at ? at(item.latest_observed_at) : ""]
        .filter(Boolean).join(" · "), "subtle"));
    if (list(item.aliases).length) row.append(element("p", `Host aliases · ${item.aliases.join(", ")}`, "subtle"));
    for (const window of list(item.windows)) {
      const name = v17Label(window.id);
      const fresh = window.status === "fresh" && Number.isFinite(window.remaining_percent);
      const summary = fresh ? `${window.remaining_percent}% remaining`
        : `${v17Label(window.status) || "Unknown"} capacity`;
      row.append(element("p", `${name} · ${summary}`));
      if (fresh) {
        const meter = element("meter");
        meter.min = 0;
        meter.max = 100;
        meter.value = window.remaining_percent;
        meter.setAttribute("aria-label", `${name} capacity remaining`);
        row.append(meter);
      }
      if (window.observed_at) row.append(element("p", `Observed ${at(window.observed_at)}`, "subtle"));
      if (window.reset_at) row.append(element("p", `Reported reset ${at(window.reset_at)}`, "subtle"));
    }
    if (!list(item.windows).length) row.append(element("p", "No quota windows disclosed.", "subtle"));
    cards.append(row);
  }
  card.append(cards.childElementCount ? cards : element("p", "No subscription observations recorded.", "subtle"));
  const policy = view.policy;
  if (policy) {
    const refreshSupported = typeof policy.auto_refresh === "boolean";
    const form = consoleForm(state, "subscriptions.policy", "Save quota policy", [
      {id: "freshness_seconds", label: "Maximum evidence age (seconds)", type: "number", value: policy.freshness_seconds},
      {id: "reserved_percent", label: "Reserved quota (%)", type: "number", value: policy.reserved_percent},
      {id: "unknown", label: "When capacity is unknown", options: [["hold", "Hold work"], ["allow_pinned", "Allow explicitly pinned routes"]], value: policy.unknown},
      ...(refreshSupported ? [
        {id: "auto_refresh", label: "Refresh provider evidence for waiting approved work",
          options: [["off", "Off"], ["on", "On"]], value: policy.auto_refresh ? "on" : "off"},
        {id: "refresh_interval_seconds", label: "Minimum time between probes (seconds)", type: "number", value: policy.refresh_interval_seconds}
      ] : [])
    ], ({freshness_seconds, reserved_percent, unknown, auto_refresh, refresh_interval_seconds}) => ({
      freshness_seconds: Number(freshness_seconds), reserved_percent: Number(reserved_percent), unknown,
      ...(refreshSupported ? {auto_refresh: auto_refresh === "on", refresh_interval_seconds: Number(refresh_interval_seconds)} : {})
    }));
    setQuotaBounds(form, "freshness_seconds", 60, 86400);
    setQuotaBounds(form, "reserved_percent", 0, 100, "any");
    if (refreshSupported) setQuotaBounds(form, "refresh_interval_seconds", 60, 3600);
    card.append(disclosed("Edit quota policy", form));
  }
  card.append(disclosed("Record a manual quota snapshot", createQuotaObservation(state)),
    disclosed("Link a host alias", consoleForm(state, "subscriptions.alias", "Save alias", [
      {id: "provider", label: "Provider", options: v17SessionProviders},
      {id: "account", label: "Local account ID", maxLength: 80}, {id: "alias", label: "Host alias", maxLength: 80}
    ])));
  if (typeof policy?.auto_refresh === "boolean") {
    const refresh = element("div", null, "console-rows");
    refresh.append(element("p", "Read quota metadata from a configured subscription provider for this local account.", "subtle"),
      consoleForm(state, "subscriptions.refresh", "Read provider quota metadata", [
        {id: "provider", label: "Provider", options: v17SessionProviders},
        {id: "account", label: "Local account ID", maxLength: 80}
      ], (fields) => ({...fields, enabled: true})));
    card.append(disclosed("Refresh provider evidence", refresh));
  }
  const continuity = consoleCard("Automatic continuity", "Continuity is off until you opt in while reviewing a workflow. Bind each alternate to an exact worker, model, and local subscription account.");
  continuity.append(pageLink("Open Orchestrator", "#orchestrator"));
  return [card, continuity];
}

function setQuotaBounds(form, name, min, max, step = "1") {
  const input = form.querySelector(`[name="${name}"]`);
  input.min = String(min);
  input.max = String(max);
  input.step = step;
}

function createQuotaObservation(state) {
  const form = element("form", null, "console-form");
  const provider = v17Select(v17SessionProviders);
  const account = element("input");
  account.required = true;
  account.maxLength = 80;
  const observed = element("input");
  observed.type = "datetime-local";
  observed.required = true;
  const localDate = new Date(Date.now() - new Date().getTimezoneOffset() * 60000);
  observed.value = localDate.toISOString().slice(0, 16);
  const windows = element("div", null, "console-rows");
  const entries = [];
  const add = element("button", "Add quota window");
  add.type = "button";
  function addWindow(focus) {
    const group = element("fieldset", null, "v17-policy-group");
    group.append(element("legend", `Window ${entries.length + 1}`));
    const id = element("input");
    id.maxLength = 80;
    const percent = element("input");
    Object.assign(percent, {type: "number", min: "0", max: "100", step: "any"});
    const reset = element("input");
    reset.type = "datetime-local";
    group.append(v17Labeled("Window ID", id), v17Labeled("Remaining quota (%)", percent), v17Labeled("Reported reset (local time)", reset));
    windows.append(group);
    entries.push({id, percent, reset});
    add.disabled = entries.length >= 8;
    if (focus) id.focus();
  }
  add.addEventListener("click", () => addWindow(true));
  addWindow(false);
  const status = element("p", "", "subtle");
  status.setAttribute("role", "status");
  const submit = element("button", "Record quota snapshot", "primary-button");
  form.append(element("p", "Manual snapshots help you track quota. Automatic switches require fresh provider evidence.", "subtle"),
    v17Labeled("Provider", provider), v17Labeled("Local account ID", account),
    v17Labeled("Observation time (local)", observed), windows, add, submit, status);
  if (!v17ConversationIsWritable(state)) for (const control of form.querySelectorAll("input, select, button")) control.disabled = true;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (state !== currentConsole() || !v17ConversationIsWritable(state)) return;
    const payload = {provider: provider.value, account: account.value.trim(),
      observed_at: new Date(observed.value).toISOString(), windows: []};
    for (const {id, percent, reset} of entries) {
      if (!id.value.trim() && !percent.value && !reset.value) continue;
      if (!id.value.trim()) {
        status.textContent = "Name each quota window you enter.";
        id.focus();
        return;
      }
      payload.windows.push({id: id.value.trim(), ...(percent.value !== "" ? {remaining_percent: Number(percent.value)} : {}),
        ...(reset.value ? {reset_at: new Date(reset.value).toISOString()} : {})});
    }
    submitConsoleCommand("subscriptions.observe", payload);
  });
  return form;
}

function createV18Continuity(state, primaries, initial) {
  const panel = element("div", null, "console-rows");
  const enabled = element("input");
  enabled.type = "checkbox";
  enabled.checked = Boolean(initial);
  const setup = element("fieldset", null, "console-rows v17-policy-group");
  const add = element("button", "Bind alternate route");
  add.type = "button";
  const rows = [];
  panel.append(v17Labeled("Enable automatic continuity for this workflow", enabled),
    element("p", "An explicitly approved alternate may receive a bounded workflow checkpoint when trusted quota evidence confirms exhaustion. This shares the goal, decisions, and approved work context across the two providers.", "subtle"),
    setup);
  setup.append(add);
  function setEnabled() {
    setup.hidden = !enabled.checked;
    setup.disabled = !enabled.checked;
  }
  enabled.addEventListener("change", setEnabled);
  setEnabled();
  const accounts = list(consoleSection(state, "subscriptions")?.items);
  function accountField(label, value) {
    const input = v17Select([["", "Select an account"],
      ...[...new Set(accounts.map(({account}) => account))].map((id) => [id, id])]);
    input.value = value || "";
    return {node: v17Labeled(label, input), input};
  }
  function appendBinding(prior = null) {
    const fieldset = element("fieldset", null, "v17-policy-group");
    const from = v17Select([["", "Select a primary worker"]]);
    const refresh = () => {
      const chosen = from.value || prior?.from || "";
      const workers = [...new Map(primaries().filter((route) => route.worker).map((route) => [route.worker, route])).values()];
      from.replaceChildren(...v17Select([["", "Select a primary worker"],
        ...workers.map((route) => [route.worker, `${route.worker} · ${providerLabel(route.provider)}`])]).children);
      if (workers.some((route) => route.worker === chosen)) from.value = chosen;
    };
    const primaryAccount = accountField("Primary local account ID", prior?.from_account);
    const alternateAccount = accountField("Alternate local account ID", prior?.account);
    const alternate = makeV17Worker("Alternate worker", false, prior?.route);
    const complexity = v17Select([["low", "Low"], ["medium", "Medium"], ["high", "High"]]);
    complexity.value = prior?.complexity || "high";
    from.addEventListener("focus", refresh);
    const forget = action("Remove route binding", () => {
      rows.splice(rows.indexOf(row), 1);
      fieldset.remove();
      add.disabled = false;
      add.focus();
    });
    const makeEstimate = (value) => {
      const field = element("input");
      Object.assign(field, {type: "number", min: "0.000001", max: "100", step: "any"});
      field.value = value ?? "";
      return field;
    };
    const primaryEstimate = makeEstimate(prior?.from_estimated_percent);
    const alternateEstimate = makeEstimate(prior?.estimated_percent);
    const nearLimit = element("input");
    nearLimit.type = "checkbox";
    nearLimit.checked = prior?.switch_before_exhaustion === true;
    const row = {from, primaryAccount, alternateAccount, alternate, complexity, nearLimit, primaryEstimate, alternateEstimate};
    rows.push(row);
    fieldset.append(element("legend", "Continuity route"), v17Labeled("Primary worker", from), primaryAccount.node,
      alternate.fieldset, alternateAccount.node, v17Labeled("Workload complexity", complexity),
      v17Labeled("Primary quota estimate (%)", primaryEstimate),
      v17Labeled("Alternate quota estimate (%)", alternateEstimate),
      v17Labeled("Allow switching before exhaustion", nearLimit),
      element("p", "This also allows switching when trusted quota evidence shows that the work would use reserved headroom or exceed remaining capacity.", "subtle"), forget);
    setup.insertBefore(fieldset, add);
    add.disabled = rows.length >= 12;
    refresh();
    return from;
  }
  for (const row of list(initial?.fallbacks)) appendBinding(row);
  add.addEventListener("click", () => appendBinding().focus());
  return {node: disclosed("Automatic continuity", panel), value() {
    if (!enabled.checked) return null;
    if (!rows.length) throw new Error("Bind at least one alternate worker for automatic continuity.");
    const routes = primaries();
    const fallbacks = rows.map(({from, primaryAccount, alternateAccount, alternate, complexity, nearLimit, primaryEstimate, alternateEstimate}) => {
      const primary = routes.find((route) => route.worker === from.value);
      const route = alternate.values();
      const fromAccount = primaryAccount.input.value.trim();
      const account = alternateAccount.input.value.trim();
      const validAccount = (provider, value) => accounts.some((entry) => entry.provider === provider && entry.account === value);
      if (!primary || !route.provider || route.provider === primary.provider || !route.worker || route.worker === primary.worker
          || !route.model || !route.estimate.tokens || !route.estimate.wall_seconds
          || !validAccount(primary.provider, fromAccount) || !validAccount(route.provider, account)) {
        throw new Error("Each continuity route needs two recorded local accounts and distinct workers on opposite providers, with an exact alternate model and limits.");
      }
      return {from: primary.worker, from_account: fromAccount, account, complexity: complexity.value,
        ...(nearLimit.checked ? {switch_before_exhaustion: true} : {}),
        ...(primaryEstimate.value ? {from_estimated_percent: Number(primaryEstimate.value)} : {}),
        ...(alternateEstimate.value ? {estimated_percent: Number(alternateEstimate.value)} : {}),
        route: {...route, ...(primary.roles ? {roles: primary.roles} : {})}};
    });
    if (new Set(fallbacks.map(({from}) => from)).size !== fallbacks.length) throw new Error("Bind each primary worker once.");
    return {share: "workflow-checkpoint-v1", fallbacks};
  }};
}

function renderContinuityStatus(run) {
  const view = run.continuity;
  if (!view?.status) return null;
  const card = consoleCard("Automatic continuity");
  card.append(consoleFields(view, [["status", "State"]]));
  const waiting = Array.isArray(view.waiting) ? view.waiting : view.waiting ? [view.waiting] : [];
  for (const item of waiting) {
    if (typeof item !== "object") continue;
    card.append(consoleFields({...item, reset: item.reset_at ? at(item.reset_at) : undefined,
      primary: item.primary?.worker}, [["reason", "Reason"], ["quota_status", "Quota state"],
      ["primary", "Primary worker"], ["reset", "Observed reset"]]));
  }
  for (const route of list(view.routes)) {
    card.append(consoleRecord(route.worker || "Alternate worker",
      [providerLabel(route.provider), route.model, v17Label(route.continuity?.reason)].filter(Boolean).join(" · ")));
  }
  return card;
}
