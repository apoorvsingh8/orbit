"use strict";

function catalogProjection(state, namespace) {
  const projection = consoleSection(state, namespace);
  return projection?.available !== false && Array.isArray(projection?.items) ? projection : null;
}

function catalogStatus(value) {
  return typeof value === "string" && value ? value.replaceAll("_", " ") : "Unreported";
}

function catalogUnavailable(state, projection, message) {
  return element("p", projection ? message : !state.data && !state.fault
    ? "Loading project information…" : "This workspace has no available projection for this view.", "subtle");
}

function catalogSearch(items, title, render, keywords) {
  const label = element("label", title, "plan-field");
  const input = element("input");
  input.type = "search";
  input.maxLength = 120;
  label.append(input);
  const status = element("p", "", "subtle");
  status.setAttribute("role", "status");
  const results = element("div", null, "console-rows");
  function update() {
    const query = input.value.trim().toLowerCase();
    const visible = query ? items.filter((item) => keywords(item).toLowerCase().includes(query)) : items;
    status.textContent = visible.length === 1 ? "1 result" : `${visible.length} results`;
    results.replaceChildren(...visible.map(render));
    if (!visible.length) results.append(element("p", "No results match your search.", "subtle"));
  }
  input.addEventListener("input", update);
  update();
  return [label, status, results];
}

function renderV17Marketplace(state) {
  const projection = catalogProjection(state, "integrations");
  const card = consoleCard("Registered connectors", "Review available connectors and the actions each supports.");
  if (projection?.items.length) {
    card.append(...catalogSearch(projection.items, "Search connectors", (connector) =>
      renderV17Connector(state, connector), (connector) =>
      [connector.id, connector.title, connector.name, connector.kind, connector.description].filter(Boolean).join(" ")));
  } else card.append(catalogUnavailable(state, projection, "No connectors are available in this workspace."));
  if (projection) {
    card.append(disclosed("Register a local integration", catalogRegisterIntegration(state)), renderV17IntegrationMatch(state));
    const catalog = consoleCard("Supported connector types", "The catalog lists reviewed staging requirements for each connector type.");
    catalog.append(consoleAction("Load connector catalog", "integrations.catalog", {}));
    const entries = recentCommand(state, "integrations.catalog");
    if (entries) catalog.append(consoleRows(list(entries.items), "No connector types are published.", (entry) => {
      const tile = consoleCard(entry.id, entry.description);
      for (const requirement of list(entry.requires)) tile.append(element("p", requirement, "subtle"));
      tile.append(consoleAction("Review setup", "integrations.recommend", {id: entry.id}));
      const guide = recentCommand(state, "integrations.recommend", ({payload}) => payload.id === entry.id);
      for (const step of list(guide?.steps)) tile.append(element("p", step, "subtle"));
      return tile;
    }));
    card.append(catalog);
    if (list(projection.discovered).length) {
      const observed = consoleCard("Discovered connectors");
      observed.append(consoleRows(projection.discovered, "", (item) =>
        consoleRecord(item.id, [item.provider, item.tier, item.server].filter(Boolean).join(" · "), "Execution unavailable")));
      card.append(observed);
    }
  }
  const links = element("div", null, "console-actions");
  links.append(pageLink("Discovery and bundled tools", "#capabilities"), pageLink("Execution grants", "#inbox"));
  card.append(links);
  return [card];
}

function renderV17Connector(state, connector) {
  const row = consoleCard(connector.title || connector.name || connector.id, connector.description);
  const facts = {state: catalogStatus(connector.state), validation: catalogStatus(connector.validation),
    execution: catalogStatus(connector.execution), guard: catalogStatus(connector.guard)};
  row.append(consoleFields(connector, [["id", "Connector"], ["kind", "Category"], ["path", "Pinned file"], ["sha256", "Pinned digest"]]),
    consoleFields(facts, [["state", "State"], ["validation", "Validation"], ["execution", "Execution"], ["guard", "Isolation guard"]]));
  const actions = element("div", null, "console-actions");
  actions.append(consoleAction("Validate pin", "integrations.validate", {id: connector.id}));
  if (connector.state === "pinned") {
    actions.append(disclosed("Revoke registration", consoleAction("Revoke integration", "integrations.revoke", {id: connector.id})));
  }
  row.append(actions);
  const checked = recentCommand(state, "integrations.validate", ({payload}) => payload.id === connector.id)?.item;
  if (checked) row.append(consoleRecord("Pin validation", catalogStatus(checked.validation), catalogStatus(checked.execution)));
  if (connector.execution === "exact_grant_and_guard_required" && connector.tool?.input_schema) {
    row.append(disclosed("Preview and approve a tool call", renderV17ExternalTool(state, connector)));
  }
  return row;
}

function renderV17ExternalTool(state, connector) {
  const panel = consoleCard("Exact invocation", "Review input against this integration’s pinned schema.");
  panel.append(disclosed("View input schema", element("pre", JSON.stringify(connector.tool.input_schema, null, 2), "artifact-preview")));
  panel.append(consoleForm(state, ({input}, form) => {
    try {
      submitConsoleCommand("tools.preview", {tool_id: connector.id, arguments: catalogParseSchema(input)});
    } catch {
      catalogFormStatus(form, "Enter a valid JSON object for the input.");
    }
  }, "Preview reviewed invocation", [{id: "input", label: "Arguments as JSON", multiline: true, maxLength: 8000}]));
  const preview = state.history.findLast(({action, payload}) => action === "tools.preview" && payload.tool_id === connector.id);
  if (!preview?.result?.scope || !preview.result.estimate) return panel;
  const {scope, estimate} = preview.result;
  panel.append(element("pre", JSON.stringify(preview.payload.arguments, null, 2), "artifact-preview"),
    consoleFields(scope, [["target", "Target"], ["digest", "Invocation digest"], ["model", "Protocol"]]),
    consoleFields(estimate, [["cost_microusd", "Cost, µUSD"], ["tokens", "Tokens"], ["wall_seconds", "Time limit, seconds"], ["slots", "Worker slots"]]));
  const grants = list(consoleSection(state, "governance")?.approvals)
    .filter((item) => sameScope(item.scope, scope) && sameScope(item.estimate, estimate));
  const approved = grants.find((item) => item.status === "approved" && Date.parse(item.expires) > Date.now());
  const pending = grants.find((item) => item.status === "pending");
  const receipt = recentCommand(state, "tools.execute", (row) => row.payload.tool_id === connector.id &&
    JSON.stringify(row.payload.arguments) === JSON.stringify(preview.payload.arguments));
  if (receipt) {
    panel.append(consoleFields(receipt, [["id", "Receipt"], ["run_id", "Run"], ["status", "Outcome"], ["result_sha256", "Result digest"]]));
    if (receipt.result) panel.append(element("pre", JSON.stringify(receipt.result, null, 2), "artifact-preview"));
  } else if (approved) panel.append(consoleAction("Run approved invocation", "tools.execute", () => ({
    ...preview.payload, grant_id: approved.id, run_id: `tool-${crypto.randomUUID()}`
  }), {primary: true}));
  else if (pending) panel.append(pageLink("Review invocation grant in Inbox", `#inbox/${encodeURIComponent(pending.id)}`));
  else panel.append(consoleAction("Request exact invocation grant", "governance.request", () => ({
    id: `grant-${crypto.randomUUID()}`, scope, estimate, max_runs: 1
  })));
  return panel;
}

function renderV17IntegrationMatch(state) {
  const card = consoleCard("Match an integration to a task", "Matching compares capability IDs and provider compatibility.");
  card.append(consoleForm(state, "integrations.select", "Check compatible integrations", [
    {id: "task_id", label: "Task ID", maxLength: 80},
    {id: "capabilities", label: "Required capabilities, comma separated", maxLength: 400},
    {id: "provider", label: "Provider", options: [["", "Select a provider"], ["codex", "Codex"],
      ["claude", "Claude Code"], ["ollama", "Ollama"], ["lmstudio", "LM Studio"], ["manual", "Manual"]]}
  ], ({task_id, capabilities, provider}) => ({task_id, capabilities: catalogCsv(capabilities), provider})));
  const result = recentCommand(state, "integrations.select");
  if (result) {
    card.append(consoleFields(result, [["selected", "Recommended connector"], ["provider", "Provider"]]));
    if (result.selected) card.append(element("p", "The recommendation does not authorize a call.", "subtle"));
    card.append(consoleRows(list(result.items || result.matches), "No compatible integration was reported.", (item) =>
      consoleRecord(item.id || item.tool_id, item.description || item.reason, catalogStatus(item.status))));
  }
  return card;
}

function catalogCsv(value) {
  return [...new Set(String(value || "").split(",").map((part) => part.trim()).filter(Boolean))];
}

function catalogFormStatus(form, value) {
  let status = form.querySelector('[role="alert"]');
  if (!status) {
    status = element("p", "", "notice");
    status.setAttribute("role", "alert");
    form.append(status);
  }
  status.textContent = value;
}

function catalogParseSchema(source) {
  const schema = JSON.parse(source || "");
  if (!schema || typeof schema !== "object" || Array.isArray(schema)) throw new TypeError("An object schema is required");
  return schema;
}

function catalogRegisterIntegration(state) {
  const panel = consoleCard("Local manifest", "Use an existing workspace-relative file and its reviewed SHA-256. Registration only pins the file.");
  const form = consoleForm(state, (values, target) => {
    try {
      const {id, kind, path, sha256, capabilities, providers, name, input_schema, output_schema} = values;
      const manifest = {id, kind, path, sha256, capabilities: catalogCsv(capabilities), providers: catalogCsv(providers)};
      if (kind !== "skill") {
        if (!name) return catalogFormStatus(target, "Enter the exact tool name for this connector.");
        manifest.tool = {name, input_schema: catalogParseSchema(input_schema), output_schema: catalogParseSchema(output_schema)};
      }
      submitConsoleCommand("integrations.register", {manifest});
    } catch {
      catalogFormStatus(target, "Enter a valid JSON object for both tool schemas.");
    }
  }, "Register reviewed integration", [
    {id: "id", label: "Integration ID", maxLength: 80},
    {id: "kind", label: "Type", options: [["skill", "Skill"], ["mcp", "MCP server"], ["plugin", "Plugin"]], value: "skill"},
    {id: "path", label: "Workspace-relative file", maxLength: 255},
    {id: "sha256", label: "Reviewed SHA-256", maxLength: 64, pattern: "[a-f0-9]{64}"},
    {id: "capabilities", label: "Capability IDs, comma separated", maxLength: 400},
    {id: "providers", label: "Provider IDs, comma separated", maxLength: 400},
    {id: "name", label: "Tool name for MCP or plugin", required: false, maxLength: 80},
    {id: "input_schema", label: "Input schema for MCP or plugin", required: false, multiline: true, maxLength: 4000},
    {id: "output_schema", label: "Output schema for MCP or plugin", required: false, multiline: true, maxLength: 4000}
  ]);
  const kind = form.querySelector("select");
  function toolFields() {
    for (const field of [...form.querySelectorAll("label")].slice(-3)) field.hidden = kind.value === "skill";
  }
  kind.addEventListener("change", toolFields);
  toolFields();
  panel.append(form);
  return panel;
}

function renderV17Portfolio(state) {
  const projection = catalogProjection(state, "portfolio");
  const card = consoleCard("Enrolled projects", "Inspect enrolled projects and open the workspace that owns each record.");
  if (!projection?.items.length) {
    card.append(catalogUnavailable(state, projection, "No projects are enrolled."));
  } else {
    card.append(...catalogSearch(projection.items, "Search projects", renderV17PortfolioProject,
      (project) => [project.id, project.project_id, project.label, project.title, project.status].filter(Boolean).join(" ")));
  }
  return projection ? [card, renderV17Dependencies(state, projection), renderV17PortfolioUsage(state, projection)] : [card];
}

function renderV17PortfolioProject(project) {
  const id = project.id || project.project_id;
  const card = consoleCard(project.label || project.title || id);
  card.append(consoleFields(project, [["status", "State"], ["mode", "Authority mode"], ["pending_approvals", "Pending approvals"]]));
  const actual = id === hostProject || projectDirectory.some((row) => row.id === id);
  const current = selectedProject ? selectedProject === id : hostProject === id;
  if (actual && !current) {
    const button = element("button", "Open workspace");
    button.type = "button";
    button.addEventListener("click", () => {
      switchProject({target: {value: id === hostProject ? "" : id}});
      location.hash = "#overview";
    });
    card.append(button);
  } else if (current) card.append(element("span", "Current workspace", "pill"));
  return card;
}

function renderV17Dependencies(state, projection) {
  const card = consoleCard("Cross-project dependencies", "A dependency binds exact plan revisions and requires verified upstream evidence.");
  const options = [["", "Select an enrolled project"], ...projection.items.map((row) => {
    const id = row.id || row.project_id;
    return [id, row.title || row.label || id];
  }).filter(([id]) => id)];
  const nodeFields = (prefix, label) => [
    {id: `${prefix}_project`, label: `${label} project`, options},
    {id: `${prefix}_plan`, label: `${label} plan ID`, maxLength: 80},
    {id: `${prefix}_job`, label: `${label} job ID`, maxLength: 80},
    {id: `${prefix}_digest`, label: `${label} plan digest`, maxLength: 64, pattern: "[a-f0-9]{64}"}
  ];
  const node = (prefix, values) => Object.fromEntries(["project", "plan", "job", "digest"]
    .map((key) => [key, values[`${prefix}_${key}`]]));
  if (options.length > 1) {
    card.append(disclosed("Bind a dependency", consoleForm(state, "portfolio.dependency", "Bind reviewed dependency", [
      ...nodeFields("down", "Dependent"), ...nodeFields("up", "Prerequisite"),
      {id: "sha256", label: "Required upstream artifact SHA-256", maxLength: 64, pattern: "[a-f0-9]{64}", required: false}
    ], (values) => ({
      downstream: node("down", values), upstream: node("up", values), ...(values.sha256 ? {sha256: values.sha256} : {})
    }))));
    card.append(disclosed("Check job readiness", consoleForm(state, "portfolio.readiness", "Check dependency readiness",
      nodeFields("read", "Target"), (values) => ({node: node("read", values)}))));
    const ready = recentCommand(state, "portfolio.readiness");
    if (ready) card.append(consoleRecord("Readiness", catalogStatus(ready.status)), ...list(ready.blocked)
      .map((blocked) => consoleRecord(blocked.project, blocked.job, "Waiting for verified evidence")));

  }
  const routeFields = [
    ...nodeFields("route", "Target"),
    {id: "grant_id", label: "Existing exact grant ID", maxLength: 80},
    {id: "observed_at", label: "Availability observation time, UTC ISO 8601", maxLength: 40},
    {id: "availability", label: "Observed availability", options: [["unknown", "Unknown"], ["available", "Available"], ["unavailable", "Unavailable"], ["quota_exhausted", "Quota exhausted"]], value: "unknown"},
    {id: "capabilities", label: "Observed capability IDs, comma separated", maxLength: 400, required: false},
    {id: "required", label: "Required capability IDs, comma separated", maxLength: 400, required: false}
  ];
  if (options.length > 1) card.append(disclosed("Review a routing candidate", consoleForm(state, "portfolio.route", "Review approved route", routeFields, (values) => {
    const target = node("route", values);
    return {node: target, required: catalogCsv(values.required), candidates: [{
      node: target, grant_id: values.grant_id, observed_at: values.observed_at, availability: values.availability,
      capabilities: catalogCsv(values.capabilities)
    }]};
  })));
  const route = state.history.findLast(({action}) => action === "portfolio.route");
  if (route) {
    card.append(consoleRecord("Route preview", catalogStatus(route.result.reason), catalogStatus(route.result.status)));
    if (route.result.status === "ready" && route.result.route) {
      card.append(consoleFields(route.result.route, [["provider", "Provider"], ["model", "Model"], ["worker", "Worker"], ["grant_id", "Exact grant"]]));
      const saved = recentCommand(state, "portfolio.reserve", ({payload}) =>
        JSON.stringify(payload.node) === JSON.stringify(route.payload.node) &&
        payload.candidates?.[0]?.grant_id === route.result.route.grant_id);
      if (saved) card.append(consoleRecord(saved.id || "Reservation", "", catalogStatus(saved.status)));
      if (saved?.status !== "reserved") card.append(consoleAction("Reserve reviewed route capacity", "portfolio.reserve",
        () => ({...route.payload, id: `lease-${crypto.randomUUID()}`})));
    }
  }
  const latest = recentCommand(state, "portfolio.dependency");
  const dependencies = Array.isArray(projection.dependencies) ? projection.dependencies : latest ? [latest] : [];
  if (dependencies.length) card.append(consoleRows(dependencies, "", (item) =>
    consoleRecord(`${item.downstream?.project || "Dependent"} · ${item.downstream?.job || ""}`,
      `Requires ${item.upstream?.project || "prerequisite"} · ${item.upstream?.job || ""}`, item.status)));
  else card.append(element("p", "No dependency bindings are visible.", "subtle"));
  return card;
}

function renderV17PortfolioUsage(state, projection) {
  const card = consoleCard("Shared capacity", "Shared limits sit above the grant and resource checks for each project.");
  const metrics = [["cost_microusd", "Cost, µUSD"], ["tokens", "Tokens"], ["wall_seconds", "Time, seconds"], ["slots", "Worker slots"]];
  if (projection.shared) {
    for (const [key, title] of [["limits", "Limits"], ["used", "Used"], ["reserved", "Reserved"]]) {
      if (projection.shared[key]) {
        const row = consoleCard(title);
        row.append(consoleFields(projection.shared[key], metrics));
        card.append(row);
      }
    }
    card.append(disclosed("Review shared limits", consoleForm(state, "portfolio.policy", "Save reviewed shared limits",
      metrics.map(([id, label]) => ({id, label, type: "number", value: String(projection.shared.limits?.[id] ?? 0)})),
      (values) => ({limits: Object.fromEntries(Object.entries(values).map(([key,value]) => [key, Number(value)]))}))));
  }
  if (list(projection.leases).length) card.append(consoleRows(projection.leases, "", (lease) => {
    const row = consoleCard(lease.id);
    row.append(consoleFields(lease, [["status", "Status"], ["observed_at", "Observed"]]));
    if (["reserved", "uncertain"].includes(lease.status)) row.append(consoleAction("Reconcile observed usage", "portfolio.reconcile", {id: lease.id}));
    return row;
  }));
  return card;
}

function renderV17Intelligence(state) {
  const projection = catalogProjection(state, "intelligence");
  const card = consoleCard("Project intelligence", "Search indexed workspace evidence and review its citations.");
  if (!projection) {
    card.append(catalogUnavailable(state, null, ""));
    return [card];
  }
  const recent = latestEvidenceView(state, ["intelligence.search", "intelligence.advise"]);
  card.append(consoleForm(state, ({query, mode}) => submitConsoleCommand(mode, {query}), "Find evidence", [
    {id: "query", label: "Indexed evidence query", maxLength: 300, value: recent?.payload.query},
    {id: "mode", label: "Result type", options: [
      ["intelligence.search", "Evidence"], ["intelligence.advise", "Grounded advice"]
    ], value: recent?.action || "intelligence.search"}
  ]));
  if (recent) {
    const revisions = new Map(projection.items.map((row) => [row.id, row.revision]));
    const current = list(recent.result.items).filter((item) => revisions.get(item.id) === item.revision);
    card.append(consoleRows(current, "No current indexed evidence matched this query.", renderIntelligenceResult));
    if (current.length === list(recent.result.items).length) {
      for (const recommendation of list(recent.result.recommendations)) {
        const label = recommendation.kind === "review_conflict" ? "Review conflicting decisions" : "Review referenced evidence";
        card.append(renderIntelligenceResult({title: label, sources: recommendation.sources}));
      }
    }
  } else card.append(consoleRows(projection.items, "No sources have been indexed in this workspace.", renderIntelligenceResult));
  return [card, renderIntelligenceAuthoring(state, projection), renderIntelligenceAnalysis(state, projection), renderIntelligenceShares(state, projection)];
}

function renderIntelligenceAnalysis(state, projection) {
  const card = consoleCard("Impact and context", "Inspect indexed relationships or prepare an exact reference pack for review.");
  const sources = projection.items.filter((row) => row.kind === "source" && row.status === "active");
  if (sources.length) card.append(consoleForm(state, "intelligence.impact", "Check source impact", [
    {id: "id", label: "Indexed source", options: [["", "Select a source"], ...sources.map((row) => [row.id, row.id])]}
  ]));
  const impact = recentCommand(state, "intelligence.impact");
  if (impact) {
    card.append(consoleRows(list(impact.dependents), "No indexed import dependencies were reported.", renderIntelligenceResult));
    if (list(impact.incomplete).length) card.append(element("p", `Incomplete coverage · ${impact.incomplete.join(", ")}`, "subtle"));
  }
  if (projection.items.length) card.append(disclosed("Build a reference pack", consoleForm(state, "intelligence.context-pack", "Preview reference pack", [
    {id: "ids", label: "Indexed record IDs, comma separated", maxLength: 600}
  ], ({ids}) => ({ids: catalogCsv(ids)}))));
  const pack = recentCommand(state, "intelligence.context-pack");
  if (pack?.descriptor) {
    card.append(consoleFields(pack.descriptor, [["sha256", "Reference pack digest"]]),
      copyRequest("Copy reference pack descriptor", JSON.stringify(pack.descriptor, null, 2), "Reference pack descriptor copied."));
  }
  card.append(consoleAction("Read verified worker performance", "intelligence.performance", {}));
  const performance = recentCommand(state, "intelligence.performance");
  if (performance) card.append(consoleRows(list(performance.items), "No verified local worker publications were recorded.", (item) => {
    const row = consoleCard(item.agent_id);
    row.append(consoleFields(item, [["verified_runs", "Verified runs"], ["measured_runs", "Measured runs"], ["measured_tokens", "Measured tokens"]]));
    return row;
  }));
  return card;
}

function renderIntelligenceAuthoring(state, projection) {
  const card = consoleCard("Index sources and decisions", "Indexed sources are pinned to their current content digest.");
  const share = {id: "sharing", label: "Eligible for a separate cross-project share",
    options: [["local", "No"], ["eligible", "Yes"]], value: "local"};
  const activeSources = projection.items.filter((row) => row.kind === "source" && row.status === "active");
  if (projection.source_index_available === false) {
    card.append(element("p", "The local source index is unavailable on this platform.", "subtle"));
    return card;
  }
  card.append(disclosed("Index a workspace file", consoleForm(state, "intelligence.index", "Index reviewed file", [
    {id: "id", label: "Source ID", maxLength: 80},
    {id: "path", label: "Workspace-relative file", maxLength: 200},
    share
  ], ({id, path, sharing}) => {
    const prior = activeSources.find((row) => row.id === id);
    const source = {id, path, shareable: sharing === "eligible", ...(prior ? {expected_revision: prior.revision} : {})};
    return {sources: [source], consent: source.shareable};
  })));
  const evidence = {id: "evidence", label: "Evidence source", options: [["", "Select an indexed source"],
    ...activeSources.map((row) => [row.id, row.title || row.id])]};
  if (activeSources.length) card.append(disclosed("Record a source-grounded decision or lesson", consoleForm(state, "intelligence.record", "Record reviewed guidance", [
    {id: "id", label: "Record ID", maxLength: 80},
    {id: "kind", label: "Record type", options: [["decision", "Decision"], ["lesson", "Lesson"]], value: "decision"},
    {id: "topic", label: "Topic", maxLength: 80},
    evidence,
    {id: "text", label: "Decision or lesson", multiline: true, maxLength: 4000},
    share
  ], ({sharing, evidence, ...body}) => ({...body, evidence: [evidence], consent: true, shareable: sharing === "eligible"}))));
  const current = projection.items.filter((row) => row.status === "active" && Number.isInteger(row.revision));
  if (current.length) card.append(disclosed("Revoke an indexed record", consoleForm(state, "intelligence.revoke", "Revoke reviewed record", [
    {id: "id", label: "Record to revoke", options: [["", "Select a record"], ...current.map((row) => [row.id, row.id])]}
  ], ({id}) => ({id, expected_revision: current.find((row) => row.id === id)?.revision}))));
  return card;
}

function renderIntelligenceShares(state, projection) {
  const card = consoleCard("Approved project sharing",
    "Share selected current records with an enrolled project. The receiving project reads the latest valid share when requested.");
  const records = projection.items.filter((row) => row.shareable === true && row.status === "active");
  const projectId = state.data?.project_id;
  const choices = list(state.data?.projects).filter((row) => row.id !== projectId).map((row) => [row.id, row.label || row.id]);
  if (!choices.length) {
    card.append(element("p", "No other project is enrolled here.", "subtle"));
    return card;
  }
  const options = [["", "Select an enrolled project"], ...choices];
  if (records.length) card.append(disclosed("Share a reviewed record", consoleForm(state, "intelligence.share", "Approve share for 24 hours", [
    {id: "project", label: "Receiving project", options},
    {id: "record", label: "Record to share", options: [["", "Select a record"], ...records.map((row) => [row.id, row.id])]}
  ], ({project, record}) => ({
    id: `share-${crypto.randomUUID()}`, project, ids: [record], expires: new Date(Date.now() + 86400000).toISOString(), consent: true
  }))));
  const shared = recentCommand(state, "intelligence.share");
  if (shared) card.append(consoleFields(shared, [["id", "Share ID"], ["expires", "Expires"], ["status", "Status"]]));
  card.append(disclosed("Search an incoming share", consoleForm(state, "intelligence.reuse", "Search approved share", [
    {id: "source_project", label: "Source project", options},
    {id: "grant_id", label: "Share grant ID", maxLength: 80},
    {id: "query", label: "Incoming share query", maxLength: 300}
  ])));
  const result = recentCommand(state, "intelligence.reuse");
  if (result) card.append(consoleRows(list(result.items), "No shared evidence matched.", renderIntelligenceResult));
  card.append(disclosed("Revoke a share", consoleForm(state, "intelligence.revoke-share", "Revoke reviewed share", [
    {id: "id", label: "Share ID", maxLength: 80}
  ])));
  return card;
}

function renderIntelligenceResult(item) {
  const row = consoleCard(item.title || item.id, item.excerpt || item.summary);
  row.append(consoleFields(item, [["kind", "Type"], ["status", "Status"], ["observed_at", "Observed"]]));
  const citations = [item.citation, ...list(item.sources), ...list(item.evidence)].filter(Boolean);
  for (const source of citations) {
    if (typeof source === "string") {
      row.append(element("p", source, "subtle"));
      continue;
    }
    const title = source.title || source.path || source.id || "Source reference";
    const line = source.line || source.line_start;
    row.append(consoleRecord(title, [line && `Line ${line}`, source.kind, source.sha256].filter(Boolean).join(" · ")));
  }
  if (list(item.concepts).length) row.append(element("p", item.concepts.join(" · "), "subtle"));
  return row;
}

const v17RemoteCredentials = new WeakMap();

function renderV17PortfolioSettings(state) {
  const projection = catalogProjection(state, "portfolio");
  if (!projection) return [];
  const observed = projection.remote;
  const receipt = recentCommand(state, "portfolio.remote");
  const local = v17RemoteCredentials.get(state);
  if (local && Date.parse(observed?.expires) === Date.parse(local.payload.expires)) local.observed = true;
  const remote = local && !local.observed && receipt?.enabled &&
    Date.parse(receipt.expires) === Date.parse(local.payload.expires) ? receipt : observed ?? receipt;
  const card = consoleCard("Portfolio remote actions",
    "Allow a separate management credential to approve, answer, or acknowledge within explicitly selected projects.");
  if (remote && !remote.enabled && !state.pending) v17RemoteCredentials.delete(state);
  card.append(consoleFields(remote, [["enabled", "Configured"], ["expires", "Expires"]]));
  if (remote?.enabled) {
    card.append(element("p", `Projects · ${list(remote.projects).join(", ")}`, "subtle"),
      element("p", `Actions · ${list(remote.actions).map(catalogStatus).join(", ")}`, "subtle"));
  }
  if (!remote) card.append(element("p", "Remote action configuration status has not been reported.", "subtle"));
  const instructions = element("div", null, "console-rows");
  instructions.append(element("p", "Start a separate HTTPS listener on an approved private interface. Use the management credential only with its portfolio API.", "subtle"),
    element("pre", "project-os remote-monitor serve --portfolio-actions --root WORKSPACE --bind PRIVATE_IP --peer CLIENT_IP --host CERTIFICATE_HOST --cert CERT_PEM --key PRIVATE_KEY_PEM", "artifact-preview"));
  card.append(disclosed("Connect a management client", instructions));

  const projects = {label: "Project scope", id: "projects", options: projection.items
    .filter((row) => row.status === "ready").map((row) => [row.id, row.label || row.id])};
  const actions = {label: "Allowed remote actions", id: "actions", options: [
    ["approve", "Approve a reviewed grant"], ["answer", "Answer a reviewed question"], ["acknowledge", "Acknowledge a notification"]
  ]};
  if (projects.options.length && projection.remote_actions_available !== false) {
    const controls = [projects, actions].map(({label, id, options}) => {
      const field = element("fieldset", null, "plan-fieldset");
      field.append(element("legend", label));
      const inputs = new Map();
      for (const [value, title] of options) {
        const item = element("label", null, "plan-option");
        const input = element("input");
        input.type = "checkbox";
        input.disabled = !writeToken(state);
        input.name = id;
        item.append(input, document.createTextNode(title));
        field.append(item);
        inputs.set(value, input);
      }
      return {id, field, inputs};
    });
    const form = element("form", null, "console-form");
    const submit = element("button", "Issue one-hour management credential", "primary-button");
    submit.disabled = !writeToken(state) || Boolean(state.pending || state.retry || state.hold);
    form.append(...controls.map((group) => group.field), submit);
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (submit.disabled) return;
      const scopes = Object.fromEntries(controls.map(({id, inputs}) => [id,
        [...inputs].filter(([, input]) => input.checked).map(([value]) => value)]));
      if (!scopes.projects.length || !scopes.actions.length) return catalogFormStatus(form, "Select at least one project and one action.");
      submit.disabled = true;
      try {
        const draft = await createMonitorCredential(1);
        if (currentConsole() !== state) return;
        v17RemoteCredentials.set(state, draft);
        setTimeout(() => {
          if (v17RemoteCredentials.get(state) !== draft) return;
          v17RemoteCredentials.delete(state);
          state.revision += 1;
          if (currentConsole() === state) renderCommandCenter(route()[0]);
        }, 300000);
        const result = await submitConsoleCommand("portfolio.remote", {...draft.payload, ...scopes});
        if (!result && !state.retry && !state.hold) v17RemoteCredentials.delete(state);
      } catch {
        catalogFormStatus(form, "The browser could not generate a credential.");
        submit.disabled = false;
      }
    });
    card.append(disclosed("Review remote action scope", form));
  }
  const draft = v17RemoteCredentials.get(state);
  if (remote?.enabled && draft && Date.parse(remote.expires) === Date.parse(draft.payload.expires)) {
    const copy = element("button", "Copy management credential");
    const status = element("p", "This copy action is available for five minutes in this tab.", "subtle");
    status.setAttribute("role", "status");
    copy.addEventListener("click", async () => {
      if (v17RemoteCredentials.get(state) !== draft || Date.parse(remote.expires) <= Date.now()) return;
      try {
        await navigator.clipboard.writeText(draft.credential);
        v17RemoteCredentials.delete(state);
        copy.remove();
        status.textContent = "Credential copied.";
      } catch {
        status.textContent = "Clipboard access failed. Try copying again.";
      }
    });
    card.append(copy, status);
  }
  if (remote?.enabled !== false) card.append(disclosed("Revoke remote actions",
    consoleAction("Disable portfolio remote actions", "portfolio.remote", () => {
      v17RemoteCredentials.delete(state);
      return {enabled: false};
    })));
  return [card];
}

function renderV17Catalog(state, page) {
  if (page === "marketplace") return renderV17Marketplace(state);
  if (page === "portfolio") return renderV17Portfolio(state);
  if (page === "knowledge") return renderV17Intelligence(state);
  if (page === "settings") return renderV17PortfolioSettings(state);
  return [];
}
