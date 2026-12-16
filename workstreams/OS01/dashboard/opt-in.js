"use strict";

const discoveryLabels = {
  disabled: "Off", not_collected: "On · awaiting collection", fresh: "Current", stale: "Expired"
};

function renderDiscoveredItem(item) {
  const evidence = {
    workspace_present: "Workspace file found", workspace_declared: "Workspace declaration",
    user_present: "User installation", host_reported: "Host observation"
  };
  const auth = {authenticated: "Authenticated", unauthenticated: "Unauthenticated",
    not_required: "Authentication not required", unknown: "Authentication unknown"};
  const details = [item.kind?.replaceAll("_", " "), item.server, evidence[item.evidence], auth[item.auth]].filter(Boolean);
  return consoleRecord(item.id, details.join(" · "), "Execution unapproved");
}

function renderDiscoverySources(state, provider, inventory) {
  const section = element("div", null, "console-rows");
  section.append(element("h3", "Discovery sources"));
  for (const [source, field, title, description] of [
    ["user", "user_discovery", "User installation inventory", "A refresh scans the selected provider’s local user installation for capability IDs."],
    ["host", "host_metadata", "Host observations", "An authorized agent can import structured app and MCP observations for this project."]
  ]) {
    const report = inventory[field];
    if (!report) continue;
    const row = consoleCard(title, description);
    row.append(element("span", discoveryLabels[report.status] || "Unavailable", "pill"));
    if (report.observed_at) row.append(element("p", `Observed ${at(report.observed_at)} · Expires ${at(report.expires_at)}`, "subtle"));
    const enabled = ["not_collected", "fresh", "stale"].includes(report.status);
    const actions = element("div", null, "console-actions");
    actions.append(consoleAction(enabled ? `Turn off ${title.toLowerCase()}` : `Enable ${title.toLowerCase()}`,
      "capabilities.configure", {source, provider, enabled: !enabled}));
    if (source === "user" && enabled) actions.append(consoleAction("Refresh local inventory", "capabilities.refresh", {provider}));
    if (source === "host" && enabled) row.append(element("p", "Host observations expire after 15 minutes. Import uses the command interface.", "subtle"));
    row.append(actions);
    section.append(row);
  }
  if (!section.querySelector("button")) return element("p", "Discovery controls are unavailable on this server.", "subtle");
  return section;
}

function hexBytes(bytes) {
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function createMonitorCredential(hours, now = Date.now()) {
  const credential = hexBytes(crypto.getRandomValues(new Uint8Array(32)));
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(credential));
  const expires = new Date(now + hours * 3600000).toISOString();
  return {credential, payload: {enabled: true, token_digest: hexBytes(new Uint8Array(digest)), expires}};
}

const monitorCredentials = new WeakMap();

function monitorConfig(state) {
  const report = consoleSection(state, "monitor");
  if (report?.enabled !== undefined) return report;
  const latest = state.history.findLast(({action}) => action === "governance.monitor" || action === "governance.status");
  return latest?.action === "governance.monitor" ? latest.result : latest?.result?.remote_monitoring;
}

function renderRemoteMonitor(state) {
  const card = consoleCard("Read-only monitoring",
    "Create a short-lived credential for the separate read-only monitoring service. Remote clients require explicit network and TLS setup.");
  if (state.scope) {
    card.append(element("p", "Open this workspace’s own dashboard to manage its monitoring endpoint.", "subtle"));
    return card;
  }

  const config = monitorConfig(state);
  const expiration = config?.expires && Date.parse(config.expires);
  const enabled = config?.enabled && expiration > Date.now();
  const label = enabled ? "Enabled" : config?.enabled ? "Expired" : config ? "Off" : "Status not loaded";
  card.append(consoleRecord("Monitoring endpoint", "/api/monitor", label));
  card.append(disclosed("Connect a remote client", monitorInstructions()));
  if (enabled) card.append(element("p", `Credential expires ${at(config.expires)}.`, "subtle"));
  if (!config) card.append(consoleAction("Check monitoring status", "governance.status", {}));

  const form = element("form", null, "console-form");
  const duration = element("label", "Credential duration");
  const select = element("select");
  for (const [hours, title] of [[1, "1 hour"], [24, "24 hours"], [168, "7 days"]]) {
    const option = element("option", title);
    option.value = String(hours);
    select.append(option);
  }
  duration.append(select);
  const generate = element("button", enabled ? "Rotate monitoring credential" : "Enable read-only monitoring", "primary-button");
  generate.disabled = !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
  select.disabled = generate.disabled;
  const generationStatus = element("p", "", "subtle");
  generationStatus.setAttribute("role", "status");
  form.append(duration, generate, generationStatus);
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (generate.disabled) return;
    generate.disabled = true;
    try {
      const draft = await createMonitorCredential(Number(select.value));
      if (currentConsole() !== state) return;
      monitorCredentials.set(state, draft);
      setTimeout(() => {
        if (monitorCredentials.get(state) !== draft) return;
        monitorCredentials.delete(state);
        state.revision += 1;
        if (currentConsole() === state) renderCommandCenter(route()[0]);
      }, 300000);
      const result = await submitConsoleCommand("governance.monitor", draft.payload);
      if (!result && !state.retry && !state.hold) monitorCredentials.delete(state);
    } catch {
      generationStatus.textContent = "A credential could not be generated.";
      generate.disabled = false;
    }
  });
  card.append(form);
  const local = monitorCredentials.get(state);
  if (local && config?.expires === local.payload.expires && enabled && !state.pending) {
    const button = element("button", "Copy monitoring credential");
    const status = element("p", "Copy the credential within five minutes. This copy action is available only in this tab.", "subtle");
    status.setAttribute("role", "status");
    button.addEventListener("click", async () => {
      if (monitorCredentials.get(state) !== local || Date.parse(local.payload.expires) <= Date.now()) return;
      try {
        await navigator.clipboard.writeText(local.credential);
        monitorCredentials.delete(state);
        button.remove();
        status.textContent = "Credential copied. Save it in your monitoring client.";
      } catch {
        status.textContent = "Clipboard access failed. Try copying again.";
      }
    });
    card.append(button, status);
  }
  if (config?.enabled) {
    const disable = consoleAction("Disable read-only monitoring", "governance.monitor", () => {
      monitorCredentials.delete(state);
      return {enabled: false};
    });
    card.append(disable);
  }
  return card;
}

function monitorInstructions() {
  const explanation = element("div", null, "console-rows");
  explanation.append(element("p", "Ask your local operator to start the dedicated TLS monitor for this workspace. Use a trusted certificate and approve each client IP. Open the resulting HTTPS address on an approved device and enter the credential there.", "subtle"));
  const command = element("pre", "project-os remote-monitor serve --root WORKSPACE --bind PRIVATE_IP --peer CLIENT_IP --host CERTIFICATE_HOST --cert CERT_PEM --key PRIVATE_KEY_PEM", "artifact-preview");
  explanation.append(command);
  return explanation;
}

function toolCatalog(state) {
  const projection = consoleSection(state, "tools");
  return projection?.bundled ? projection : recentCommand(state, "tools.list");
}

function renderToolPermissions(state) {
  const card = consoleCard("Scoped tools",
    "Only bundled tools listed here can run from this dashboard. Each request needs approval for the exact inputs and one run.");
  card.append(consoleAction("Load bundled tools", "tools.list", {}));
  const catalog = toolCatalog(state);
  if (catalog?.bundled) card.append(consoleRows(list(catalog.bundled), "No bundled tools are available.", (tool) => renderToolCard(state, tool)));
  card.append(disclosed("Inspect a tool run", consoleForm(state, "tools.status", "Check tool run", [
    {id: "run_id", label: "Tool run ID", maxLength: 80}
  ])));
  const inspected = recentCommand(state, "tools.status");
  if (inspected) card.append(renderToolReceipt(inspected));
  return [card];
}

function renderToolCard(state, tool) {
  const titles = {"inventory-counts": "Inventory counts", "text-metrics": "Text metrics"};
  const card = consoleCard(tool.title || titles[tool.id] || tool.id, tool.description);
  if (tool.available !== true) {
    card.append(element("p", "The bundled implementation could not be verified.", "subtle"));
    return card;
  }
  const toolId = tool.tool_id || tool.id;
  const schema = tool.input_schema || tool.parameters || tool.schema;
  if (!toolId || !schema?.properties) {
    card.append(element("p", "This tool does not publish inputs the dashboard can review.", "subtle"));
    return card;
  }
  const fields = Object.entries(schema.properties).map(([id, rule]) => {
    const options = Array.isArray(rule.enum) && rule.enum.every((option) => typeof option === "string")
      ? [["", "Select…"], ...rule.enum.map((option) => [option, option])] : null;
    return {
      id, label: rule.title || id.replaceAll("_", " "), options,
      placeholder: rule.type === "array" ? `Comma-separated values · ${list(rule.items?.enum).join(", ")}` : null,
      multiline: rule.type === "string" && rule.maxLength > 120,
      type: rule.type === "integer" || rule.type === "number" ? "number" : undefined,
      required: list(schema.required).includes(id), maxLength: rule.maxLength, preserveWhitespace: rule.type === "string"
    };
  });
  const supported = Object.values(schema.properties).every((rule) =>
    ["string", "integer", "number"].includes(rule.type) || (rule.type === "array" && rule.items?.type === "string"));
  if (supported) card.append(consoleForm(state, "tools.preview", "Preview exact tool request", fields, (values) => ({
    tool_id: toolId, arguments: Object.fromEntries(Object.entries(values).map(([id, value]) =>
      [id, parseToolArgument(schema.properties[id].type, value)]))
  })));
  else card.append(element("p", "Use the command interface for this tool’s input type.", "subtle"));
  const draft = state.history.findLast((row) => row.action === "tools.preview" && row.payload.tool_id === toolId);
  if (!draft?.result?.scope || !draft.result.estimate) return card;
  const {scope, estimate} = draft.result;
  card.append(element("h3", "Exact request"), renderExactArguments(draft.payload.arguments));
  card.append(consoleFields(scope, [["target", "Target"], ["digest", "Invocation digest"], ["model", "Protocol"]]));
  card.append(consoleFields(draft.result, [["arguments_sha256", "Argument digest"], ["implementation_sha256", "Implementation digest"]]));
  card.append(consoleFields(estimate, [["cost_microusd", "Cost (µUSD)"], ["tokens", "Tokens"], ["slots", "Worker slots"], ["wall_seconds", "Time limit (seconds)"]]));
  const approvals = list(consoleSection(state, "governance")?.approvals).filter((grant) =>
    sameScope(grant.scope, scope) && sameScope(grant.estimate, estimate));
  const approved = approvals.find((grant) => grant.status === "approved" && Date.parse(grant.expires) > Date.now());
  const waiting = approvals.find((grant) => grant.status === "pending");
  const execution = state.history.findLast((row) => row.action === "tools.execute" && row.payload.tool_id === toolId);
  const completed = execution && JSON.stringify(execution.payload.arguments) === JSON.stringify(draft.payload.arguments);
  if (completed) {
    card.append(renderToolReceipt(execution.result));
  } else if (approved) {
    card.append(consoleAction("Run approved tool", "tools.execute", () => ({...draft.payload,
      grant_id: approved.id, run_id: `tool-${crypto.randomUUID()}`}), {primary: true}));
  } else if (waiting) {
    card.append(pageLink("Review tool grant in Inbox", `#inbox/${encodeURIComponent(waiting.id)}`, "console-primary-link"));
  } else {
    card.append(consoleAction("Request tool permission", "governance.request", () => ({
      id: `grant-${crypto.randomUUID()}`, scope, estimate, max_runs: 1
    }), {primary: true}));
  }
  return card;
}

function renderWorkerMemory(state) {
  const card = consoleCard("Worker memory", "A checkpoint gives one registered worker a reviewed snapshot of project knowledge.");
  const workers = list(snapshot?.agents).map((worker) => [worker.id, worker.name || worker.id]);
  if (workers.length) {
    card.append(consoleForm(state, "memory.checkpoint", "Create worker checkpoint", [
      {id: "id", label: "Checkpoint ID", maxLength: 80},
      {id: "workstream_id", label: "Workstream ID", maxLength: 80},
      {id: "reader", label: "Checkpoint reader", options: [["", "Select a worker"], ...workers]}
    ], ({id, workstream_id, reader}) => ({id, scope: {workstream_id}, reader})));
    const saved = recentCommand(state, "memory.checkpoint");
    if (saved) card.append(consoleRecord(saved.id, "", saved.status === "ready" ? "Checkpoint ready" : "Review required"));
    const notes = consoleForm(state, "memory.add", "Save reader-scoped note", [
      {id: "key", label: "Topic ID", maxLength: 80},
      {id: "workstream_id", label: "Note workstream ID", maxLength: 80},
      {id: "reader", label: "Note reader", options: [["", "Select a worker"], ...workers]},
      {id: "text", label: "Worker note", multiline: true, maxLength: 4000}
    ], ({key, workstream_id, reader, text}) => ({id: `note-${crypto.randomUUID()}`,
      kind: "knowledge", key, scope: {workstream_id}, visibility: "project", readers: [reader], text}));
    card.append(disclosed("Add a note for one worker", notes));
  } else {
    card.append(element("p", "Register a worker in this workspace before creating a checkpoint.", "subtle"));
  }

  const mission = consoleCard("Mission memory",
    "Preview the exact checkpoint, worker, and artifact together. Include the resulting descriptor in a mission draft before approval.");
  const previewAction = memoryPreviewAction(state, "Preview mission memory");
  mission.append(consoleForm(state, previewAction.action, previewAction.label, [
    {id: "plan_id", label: "Mission ID", maxLength: 80},
    {id: "artifact", label: "Exact workspace-relative artifact", maxLength: 180},
    {id: "agent_id", label: "Mission worker ID", maxLength: 80},
    {id: "checkpoint_id", label: "Checkpoint ID", maxLength: 80}
  ], (values) => ({workflow: "mission", ...values})));
  if (previewAction.handoff) {
    mission.append(consoleForm(state, (values, form) => copyLocalSetup(JSON.stringify({
      memory_context: {[values.artifact]: {checkpoint_id: values.checkpoint_id, sha256: values.sha256}}
    }, null, 2), form), "Copy reviewed mission memory fields", [
      {id: "artifact", label: "Reviewed artifact path", maxLength: 180},
      {id: "checkpoint_id", label: "Reviewed checkpoint ID", maxLength: 80},
      {id: "sha256", label: "Digest returned by the preview", maxLength: 64, pattern: "[a-f0-9]{64}"}
    ]));
  }
  const latest = state.history.findLast((row) => row.action === "memory.workflow-preview" && row.payload.workflow === "mission");
  if (validMemoryPreview(latest?.result)) {
    const descriptor = {[latest.payload.artifact]: latest.result};
    mission.append(consoleFields(latest.result, [["checkpoint_id", "Checkpoint"], ["sha256", "Checkpoint digest"]]),
      copyRequest("Copy mission memory fields", JSON.stringify({memory_context: descriptor}, null, 2), "Mission memory fields copied."));
  }
  return [card, mission];
}

function validMemoryPreview(descriptor) {
  return typeof descriptor?.checkpoint_id === "string" && /^[a-f0-9]{64}$/.test(descriptor?.sha256);
}

function renderPlanMemory(state, plan) {
  const jobs = list(plan.jobs);
  if (!jobs.some((job) => job.route?.provider !== "fixture" && job.route?.worker)) return null;
  const panel = element("div", null, "console-rows");
  panel.append(element("p", "Attach a checkpoint to an exact artifact and worker. Applying changes creates a new unapproved plan revision.", "subtle"));
  for (const job of jobs) {
    const {artifact, route} = job;
    if (!artifact || !route?.worker || route.provider === "fixture") continue;
    const card = consoleCard(artifact, route.worker);
    if (job.memory_context) card.append(consoleFields(job.memory_context, [["checkpoint_id", "Attached checkpoint"], ["sha256", "Checkpoint digest"]]));
    const previewAction = memoryPreviewAction(state);
    card.append(consoleForm(state, previewAction.action, previewAction.label, [
      {id: "checkpoint_id", label: "Checkpoint ID", maxLength: 80}
    ], ({checkpoint_id}) => ({workflow: "parallel", plan_id: plan.id, artifact,
      agent_id: route.worker, checkpoint_id})));
    if (previewAction.handoff) {
      card.append(consoleForm(state, "planning.replan", "Attach reviewed checkpoint and revise plan", [
        {id: "checkpoint_id", label: "Reviewed checkpoint ID", maxLength: 80},
        {id: "sha256", label: "Digest returned by the preview", maxLength: 64, pattern: "[a-f0-9]{64}"}
      ], (descriptor) => memoryReplan(plan, artifact, descriptor)));
    }
    const draft = state.history.findLast((row) => row.action === "memory.workflow-preview"
      && row.payload.workflow === "parallel" && row.payload.plan_id === plan.id
      && row.payload.artifact === artifact && row.payload.agent_id === route.worker);
    if (validMemoryPreview(draft?.result)) {
      card.append(consoleFields(draft.result, [["checkpoint_id", "Preview checkpoint"], ["sha256", "Preview digest"]]));
      if (job.memory_context?.sha256 !== draft.result.sha256) {
        card.append(consoleAction("Attach checkpoint and revise plan", "planning.replan",
          memoryReplan(plan, artifact, draft.result)));
      }
    }
    if (job.memory_context) card.append(consoleAction("Remove checkpoint and revise plan", "planning.replan",
      memoryReplan(plan, artifact, null)));
    panel.append(card);
  }
  return disclosed("Worker memory", panel);
}

function memoryReplan(plan, changedArtifact, descriptor) {
  const jobs = list(plan.jobs);
  const memory = Object.fromEntries(jobs.filter((job) => job.memory_context && job.artifact !== changedArtifact)
    .map((job) => [job.artifact, job.memory_context]));
  if (descriptor) memory[changedArtifact] = descriptor;
  return {
    id: plan.id, expected_digest: plan.digest, goal: plan.goal,
    ...(jobs.length === 1 ? {artifact: jobs[0].artifact} : {}),
    memory_context: memory
  };
}

function renderNotificationSettings(state) {
  const card = consoleCard("Notification delivery", "Send execution metadata or daily counts to a receiver you configure. Saving updates delivery settings. The background service sends eligible events.");
  const report = consoleSection(state, "notifications") || snapshot?.notifications || recentCommand(state, "parallel.notifications.configure");
  const statusLabels = {disabled: "Off", enabled: "On", configuration_unavailable: "Configuration unavailable"};
  if (report) {
    card.append(consoleRecord("Delivery status", "", statusLabels[report.state] || "Unavailable"));
    card.append(consoleFields(report, [["pending", "Pending"], ["delivered", "Delivered"], ["exhausted", "Retries exhausted"]]));
    if (report.last_attempt_at) card.append(element("p", `Last attempt ${at(report.last_attempt_at)}`, "subtle"));
    if (report.last_success_at) card.append(element("p", `Last acknowledged delivery ${at(report.last_success_at)}`, "subtle"));
  }
  const direct = report?.configurable === true;
  const handoff = (configuration, form) => copyLocalSetup(notificationSetupRequest(configuration), form);
  const configure = consoleForm(state, direct ? "parallel.notifications.configure" : handoff,
    direct ? "Save and enable delivery" : "Copy notification setup request", [
    {id: "endpoint", label: "Receiver URL", type: "url", maxLength: 1024, placeholder: "https://receiver.example/notifications"},
    {id: "events", label: "Deliver", options: [["execution", "Execution events"], ["daily_summary", "Daily summary"], ["both", "Both"]], value: "execution"},
    {id: "timezone", label: "Summary timezone", value: "UTC", maxLength: 80},
    {id: "bearer_env", label: "Optional credential environment variable name", required: false, maxLength: 64, pattern: "[A-Z][A-Z0-9_]{0,63}"},
    {id: "max_attempts", label: "Maximum attempts per delivery", type: "number", value: "5"}
  ], ({endpoint, events, timezone, bearer_env, max_attempts}) => notificationPayload(endpoint, events, timezone, bearer_env, max_attempts));
  const retryLimit = configure.querySelector('input[type="number"]');
  retryLimit.min = "1";
  retryLimit.max = "12";
  retryLimit.step = "1";
  card.append(disclosed("Set up notification delivery", configure));
  if (report?.state === "enabled") {
    if (direct) card.append(consoleAction("Disable notification delivery", "parallel.notifications.configure", {enabled: false}));
    else card.append(consoleForm(state, (payload, form) => handoff({enabled: false}, form), "Copy notification disable request", []));
  }
  return [card];
}

function notificationPayload(endpoint, events, timezone, credentialName, attempts, now = Date.now()) {
  return {
    enabled: true, endpoint, start_at: new Date(now).toISOString(),
    kinds: events === "both" ? ["execution", "daily_summary"] : [events], timezone,
    ...(credentialName ? {bearer_env: credentialName} : {}),
    max_attempts: Number(attempts)
  };
}

function parseToolArgument(type, value) {
  if (type === "array") return value.split(",").map((item) => item.trim()).filter(Boolean);
  if (type === "integer" || type === "number") return Number(value);
  return value;
}

function renderToolReceipt(receipt) {
  const card = consoleCard("Tool receipt");
  card.append(consoleFields(receipt, [["run_id", "Run"], ["status", "Status"], ["verified_at", "Verified at"],
    ["result_sha256", "Result digest"]]));
  if (receipt.result) card.append(consoleFields(receipt.result,
    Object.keys(receipt.result).filter((key) => typeof receipt.result[key] === "number").map((key) => [key, key.replaceAll("_", " ")])));
  return card;
}

function memoryPreviewAction(state, label = "Preview worker checkpoint") {
  if (consoleSection(state, "memory")?.workflow_preview === true) {
    return {action: "memory.workflow-preview", label, handoff: false};
  }
  return {action: (payload, form) => copyLocalSetup(memoryPreviewRequest(payload), form),
    label: "Copy checkpoint preview request", handoff: true};
}

function memoryPreviewRequest(payload) {
  return "Use this workspace’s installed Project OS. Run its documented worker_context workflow-preview command with the JSON below as stdin. "
    + "Return only the checkpoint ID and verified SHA-256 so I can review what to attach. Do not dispatch any work.\n\n"
    + JSON.stringify(payload, null, 2);
}

function notificationSetupRequest(configuration) {
  const reviewed = {...configuration};
  delete reviewed.start_at;
  return "In the active Project OS workspace, update only the notification_delivery key in .project-os/service/config.json "
    + "to match the settings below. Preserve all other settings. If creating the service configuration, set schema_version to 1. When enabling, set start_at to the current UTC time. "
    + "Use only the environment variable name shown for authentication. Do not print the credential or send a test message. "
    + "Refresh the dashboard to confirm the new delivery status.\n\n" + JSON.stringify(reviewed, null, 2);
}

async function copyLocalSetup(request, form) {
  let status = form.querySelector('[role="status"]');
  if (!status) {
    status = element("p", "", "subtle");
    status.setAttribute("role", "status");
    form.append(status);
  }
  try {
    await navigator.clipboard.writeText(request);
    status.textContent = "Copied. Paste the request into your local coding agent.";
  } catch {
    status.textContent = "Clipboard access failed. Try copying again.";
  }
}

function renderExactArguments(args) {
  return element("pre", JSON.stringify(args, null, 2), "artifact-preview");
}
