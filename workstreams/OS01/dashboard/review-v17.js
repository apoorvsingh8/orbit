"use strict";

function reviewRows(title, rows, renderRow, empty) {
  const section = consoleCard(title);
  if (rows.length) {
    const records = element("div", null, "console-rows");
    for (const row of rows) records.append(renderRow(row));
    section.append(records);
  } else if (empty) {
    section.append(element("p", empty, "subtle"));
  }
  return section;
}

function reviewDiff(content, truncated = false) {
  const panel = element("div", null, "console-rows");
  if (typeof content === "string" && content) {
    const box = element("pre", content, "artifact-preview");
    box.setAttribute("aria-label", "Unified diff");
    box.tabIndex = 0;
    panel.append(box);
  } else {
    panel.append(element("p", "No diff text returned for this selection.", "subtle"));
  }
  if (truncated) panel.append(element("p", "The server returned a bounded diff preview.", "subtle"));
  return panel;
}

function reviewCheckTitle(id) {
  return typeof id === "string" ? id.replaceAll("_", " ").replaceAll("-", " ") : "Acceptance check";
}

function reviewIdField(id, label) {
  return {id, label, pattern: "[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", maxLength: 80};
}

function reviewRepositoryProposal(state, entry) {
  const shown = recentCommand(state, "repository.show", ({payload}) => payload.id === entry.id);
  const proposal = shown?.digest === entry.digest ? {...shown, ...entry, diff: shown.diff} : entry;
  const section = consoleCard(proposal.id, proposal.worker ? `Proposed by ${proposal.worker}` : "");
  section.append(consoleFields(proposal, [["status", "Status"], ["target", "Target branch"],
    ["base", "Baseline"], ["digest", "Proposal digest"], ["commit", "Applied commit"],
    ["rollback_commit", "Rollback commit"], ["run_id", "Review evidence run"]]));
  const paths = list(proposal.paths);
  if (paths.length) {
    const files = element("ul");
    for (const path of paths) files.append(element("li", typeof path === "string" ? path : path.path));
    section.append(disclosed("Scoped paths", files));
  }
  if (typeof proposal.diff !== "string") {
    section.append(consoleAction("Open proposed diff", "repository.show", {id: proposal.id}));
    return section;
  }
  section.append(reviewDiff(proposal.diff, proposal.truncated));
  section.append(consoleAction("Prepare local review summary", "repository.pr", {id: proposal.id}));
  const summary = recentCommand(state, "repository.pr", ({payload}) => payload.id === proposal.id);
  if (summary && (!summary.digest || summary.digest === proposal.digest)) {
    const preview = consoleCard("Local review summary");
    preview.append(consoleFields(summary, [["title", "Title"], ["base", "Baseline"], ["head", "Head"],
      ["digest", "Proposal digest"]]));
    if (typeof summary.body === "string" && summary.body) preview.append(element("pre", summary.body, "artifact-preview"));
    section.append(preview);
  }
  if (proposal.status === "proposed") {
    const checked = state.history.findLast(({action, payload, result}) => action === "quality.run"
      && payload.proposal?.id === proposal.id && payload.proposal.digest === proposal.digest && result?.status === "passed");
    const verdict = checked && recentCommand(state, "quality.gate", ({payload}) => payload.run_id === checked.result.run_id);
    section.append(element("p", "A check run can bind approval to quality evidence for this proposal.", "subtle"));
    section.append(consoleForm(state, "repository.review", "Record repository review", [
      reviewIdField("reviewer", "Reviewer ID"),
      {id: "decision", label: "Decision", options: [["", "Choose a decision"], ["approve", "Approve exact diff"], ["reject", "Reject diff"]]},
      {...reviewIdField("run_id", "Independent check run ID"), value: verdict?.passed ? checked.result.run_id : "", required: false}
    ], ({decision, reviewer, run_id}) => ({id: proposal.id, digest: proposal.digest, decision, reviewer,
      expires: new Date(Date.now() + 30 * 60 * 1000).toISOString(), ...(decision === "approve" && run_id ? {run_id} : {})})));
  }
  if (proposal.status === "approved") {
    const approvalEnd = proposal.approval?.expires || proposal.expires;
    section.append(element("p", approvalEnd
      ? `Approval expires ${at(approvalEnd)}. Applying updates the selected repository’s working tree.`
      : "Applying updates the selected repository’s working tree.", "subtle"));
    section.append(consoleAction("Apply approved diff", "repository.apply",
      {id: proposal.id, digest: proposal.digest},
      {primary: true, disabled: Boolean(approvalEnd) && Date.parse(approvalEnd) <= Date.now()}));
  }
  if (proposal.status === "merged" && proposal.commit) {
    const rollback = element("div", null, "console-rows");
    rollback.append(element("p", "Rollback creates an inverse commit on the exact applied revision. The server checks the current baseline before acting.", "subtle"),
      consoleAction("Create inverse commit", "repository.rollback", {
        id: proposal.id, digest: proposal.digest, commit: proposal.commit, confirm: "rollback"
      }));
    section.append(disclosed("Rollback applied change", rollback), renderHostedRepository(state, proposal));
  }
  return section;
}

function renderV17Repository(state) {
  const view = consoleSection(state, "repository");
  const card = consoleCard("Repository review", "Compare the proposed diff with its exact baseline before deciding whether to apply it.");
  if (!view || view.available === false) {
    card.append(element("p", "The repository view is unavailable for this workspace.", "subtle"));
    return card;
  }
  card.append(consoleAction("Inspect repository", "repository.inspect", {}));
  const current = recentCommand(state, "repository.inspect");
  if (current) {
    card.append(consoleFields({...current, clean: current.clean === true ? "Clean" : "Changes detected"}, [
      ["repository_id", "Repository"], ["target", "Branch"], ["base", "Current revision"], ["clean", "Working tree"]
    ]));
  }
  const target = consoleRoutePart(1);
  if (target) card.append(pageLink("All proposals", "#review"));
  const rows = list(view.items || view.proposals).filter((entry) => entry?.id && entry?.digest && (!target || target === entry.id));
  if (!rows.length) card.append(element("p", "No proposals yet. Start a repository workflow in Orchestrator.", "subtle"));
  else for (const entry of rows) card.append(reviewRepositoryProposal(state, entry));
  return card;
}

function reviewQualityInput(fields, proposal = null) {
  const payload = {
    profile: fields.profile,
    files: [...new Set(fields.files.split(/\r?\n/).map((path) => path.trim()).filter(Boolean))]
  };
  if (fields.assertion_path && fields.contains) payload.assertions = [{path: fields.assertion_path, contains: fields.contains}];
  if (fields.retest_of) payload.retest_of = fields.retest_of;
  if (proposal) payload.proposal = {id: proposal.id, digest: proposal.digest};
  return payload;
}

function qualityReviewReceipt(receipt) {
  const section = consoleCard("Check run");
  section.append(consoleFields(receipt, [["run_id", "Run"], ["status", "Outcome"],
    ["revision", "Source fingerprint"], ["evidence_sha256", "Evidence digest"]]));
  if (list(receipt.checks).length) {
    section.append(reviewRows("Check results", receipt.checks, (check) => {
      const row = element("div", null, "console-record");
      const title = check.label || reviewCheckTitle(check.id || check.check || check.kind);
      const status = check.passed === true ? "Passed" : check.passed === false ? "Failed" : check.status || check.outcome || "Recorded";
      const details = [check.path, check.message || check.reason, Number.isInteger(check.count) ? `${check.count} checks` : null]
        .filter(Boolean).join(" · ");
      row.append(element("strong", title), element("span", status, "pill"));
      if (details) row.append(element("p", details, "subtle"));
      return row;
    }));
  }
  for (const [title, field] of [["Verification gaps", "gaps"], ["Suggested repairs", "repairs"]]) {
    if (!list(receipt[field]).length) continue;
    const items = element("ul");
    for (const row of receipt[field]) {
      const detail = typeof row === "string" ? row : row.message || row.summary || row.reason || row.code || [row.task, ...list(row.paths)].filter(Boolean).join(" · ");
      if (detail) items.append(element("li", detail));
    }
    if (items.childElementCount) section.append(disclosed(title, items));
  }
  return section;
}

function renderV17Quality(state) {
  const view = consoleSection(state, "quality");
  const card = consoleCard("Independent checks", "Preview an allowlisted check against selected files. A passing run still needs an acceptance verdict.");
  if (!view || view.available === false) {
    card.append(element("p", "The check registry is unavailable for this workspace.", "subtle"));
    return card;
  }
  const profiles = list(view.profiles || view.items);
  const labels = {"python-build": "Python compile", "python-tests": "Python tests", "web-smoke": "Web smoke checks"};
  const options = profiles.filter((row) => row?.available !== false).map((item) => {
    const id = typeof item === "string" ? item : item.id || item.profile;
    return [id, item.title || item.label || labels[id] || reviewCheckTitle(id)];
  }).filter(([id]) => id);
  for (const item of profiles.filter((row) => row?.available === false)) {
    card.append(element("p", `${labels[item.id] || item.id}: ${item.reason || (item.requires ? `Requires ${item.requires}` : "Unavailable on this host")}.`, "subtle"));
  }
  const proposals = list(consoleSection(state, "repository")?.items)
    .filter((row) => row?.id && row?.digest && ["proposed", "approved"].includes(row.status));
  const previewCommand = "quality.preview";
  if (options.length) {
    const browser = createV17BrowserScenario(view.browser_configured === true);
    const form = consoleForm(state, (fields, form) => {
      const proposal = proposals.find((row) => row.id === fields.proposal_id);
      const payload = reviewQualityInput(fields, proposal);
      if (!payload.files.length || Boolean(fields.assertion_path) !== Boolean(fields.contains)) {
        let message = form.querySelector('[role="alert"]');
        if (!message) {
          message = element("p", "", "notice");
          message.setAttribute("role", "alert");
          form.append(message);
        }
        message.textContent = !payload.files.length ? "Enter one or more workspace file paths."
          : "Enter both a file path and expected text for the assertion.";
        return;
      }
      const scenario = browser.review(fields.profile, payload.files);
      if (scenario === false) return;
      if (scenario) payload.browser = scenario;
      submitConsoleCommand(previewCommand, payload);
    }, "Preview independent check", [
      {id: "profile", label: "Check profile", options: [["", "Select a check"], ...options]},
      ...(proposals.length ? [{id: "proposal_id", label: "Check source", required: false,
        options: [["", "Current workspace files"], ...proposals.map((row) => [row.id, `Proposal ${row.id}`])]}] : []),
      {id: "files", label: "File paths, one per line", multiline: true, maxLength: 6000},
      {id: "assertion_path", label: "Assertion file path", required: false, maxLength: 240},
      {id: "contains", label: "Text expected in assertion file", required: false, maxLength: 500, preserveWhitespace: true},
      {...reviewIdField("retest_of", "Earlier run ID for a retest"), required: false}
    ]);
    form.insertBefore(browser.node, form.querySelector('button[type="submit"], button:last-of-type'));
    card.append(form);
  } else {
    card.append(element("p", "This host has no available check profiles.", "subtle"));
  }
  const latestPreview = state.history.findLast(({action}) => action === previewCommand);
  if (latestPreview?.result.scope && latestPreview.result.estimate) {
    card.append(reviewQualityAuthorization(state, latestPreview));
  }
  const selectedRun = consoleRoutePart(2);
  if (selectedRun) card.append(consoleAction("Load linked test evidence", "quality.status", {run_id: selectedRun}, {primary: true}));
  card.append(disclosed("Find an earlier check run", consoleForm(state, "quality.status", "Load check receipt", [
    reviewIdField("run_id", "Run ID")
  ])));
  const latestRun = state.history.findLast(({action, result}) =>
    ["quality.run", "quality.status"].includes(action) && (!selectedRun || result?.run_id === selectedRun))?.result;
  if (latestRun?.run_id) {
    card.append(qualityReviewReceipt(latestRun));
    if (latestRun.evidence_sha256) {
      card.append(consoleAction("Verify acceptance", "quality.gate", {run_id: latestRun.run_id}, {primary: true}));
    }
    const verdict = recentCommand(state, "quality.gate", ({payload}) => payload.run_id === latestRun.run_id);
    if (verdict) {
      const evidence = consoleCard("Independent verdict", verdict.passed ? "Accepted for the checked source."
        : "Acceptance has not passed for this source.");
      evidence.append(consoleFields(verdict, [["run_id", "Run"], ["status", "Verdict"],
        ["revision", "Checked revision"], ["evidence_sha256", "Evidence digest"], ["reason", "Reason"]]));
      card.append(evidence);
    }
  }
  return card;
}

function reviewQualityAuthorization(state, preview) {
  const {scope, estimate, revision} = preview.result;
  const box = consoleCard("Exact check preview");
  if (preview.payload.proposal) box.append(consoleFields(preview.payload.proposal,
    [["id", "Repository proposal"], ["digest", "Proposal digest"]]));
  box.append(consoleFields(scope, [["target", "Target"], ["tool", "Tool"], ["digest", "Approval digest"]]),
    consoleFields(estimate, [["cost_microusd", "Estimated cost (µUSD)"],
      ["tokens", "Tokens"], ["slots", "Worker slots"], ["wall_seconds", "Wall time (seconds)"]]),
    element("p", `Source fingerprint ${revision}`, "subtle"));
  const approvals = list(consoleSection(state, "governance")?.approvals).filter((grant) =>
    sameScope(grant.scope, scope) && sameScope(grant.estimate, estimate));
  const completed = state.history.some(({action, payload, result}) =>
    action === "quality.run" && payload.revision === revision && result?.run_id);
  if (completed) return box;
  const active = approvals.find((grant) => grant.status === "approved" && Date.parse(grant.expires) > Date.now());
  const waiting = approvals.find((grant) => grant.status === "pending");
  if (active) {
    box.append(consoleAction("Run approved check", "quality.run", () => ({...preview.payload, revision,
      grant_id: active.id, run_id: `check-${crypto.randomUUID()}`}), {primary: true}));
  } else if (waiting) {
    box.append(pageLink("Review check grant in Inbox", `#inbox/${encodeURIComponent(waiting.id)}`, "console-primary-link"));
  } else {
    box.append(consoleAction("Request check permission", "governance.request", () => ({
      id: `grant-${crypto.randomUUID()}`, scope, estimate, max_runs: 1
    }), {primary: true}));
  }
  return box;
}

function renderV17Review(state, page) {
  if (page === "review") return [consoleStatus(state), renderV17Repository(state), renderV17Quality(state)];
  if (page === "deliverables") {
    const latest = state.history.findLast(({action}) => action === "quality.gate")?.result;
    const summary = consoleCard("Acceptance evidence", latest?.passed ? "Independent verdict available for the reviewed source."
      : "Inspect repository proposals, run checks, and review independent verdicts.");
    summary.append(pageLink("Open Review", "#review"));
    return [summary];
  }
  if (page === "orchestrator") return [pageLink("Review repository changes and checks", "#review")];
  return [];
}


function renderHostedRepository(state, proposal) {
  const panel = consoleCard("Private GitHub release", "These actions require a pinned private GitHub origin and explicit confirmation of the exact commit. Remote review records an existing independent approval and successful checks.");
  const published = proposal.publish;
  const github = proposal.github;
  const approvalCurrent = Date.parse(proposal.expires || proposal.approval?.expires) > Date.now();
  panel.append(consoleFields(proposal, [["branch", "Feature branch"], ["target", "Protected target"], ["commit", "Reviewed commit"]]));
  if (!approvalCurrent) {
    panel.append(element("p", "Current repository approval is required for hosted release actions.", "subtle"));
    return disclosed("GitHub release controls", panel);
  }
  if (proposal.push?.status === "pushed") {
    panel.append(consoleRecord("Private local mirror", proposal.push.commit, "Verified"));
  } else if (!proposal.push) {
    panel.append(disclosed("Publish to private local mirror",
      consoleAction("Publish exact commit to local mirror", "repository.push", {id: proposal.id, digest: proposal.digest, confirm: "push"})));
  }
  let next;
  if (!published && !github) next = ["repository.publish", "Publish private feature branch", slug => `publish:${slug}@${proposal.commit}`];
  if (published?.status === "published" && !github) next = ["repository.github", "Create private draft pull request", slug => `create-pr:${slug}@${proposal.commit}`];
  if (github?.status === "created" && !github.review_digest && !github.merge) {
    next = ["repository.github_review", "Record independent GitHub review", slug => `review:${slug}#${github.number}@${proposal.commit}`];
    panel.append(element("p", "Mark the draft ready on GitHub and obtain the required checks and independent approval before recording it here.", "subtle"));
  }
  if (github?.review_digest && !github.merge) {
    next = ["repository.github_merge", "Merge reviewed pull request", slug => `merge:${slug}#${github.number}@${proposal.commit}:${github.review_digest}`];
  }
  if (published) panel.append(consoleFields(published, [["status", "Branch publication"], ["repo", "Pinned GitHub repository"]]));
  if (github) panel.append(consoleFields(github, [["status", "Pull request"], ["number", "Number"], ["review_digest", "Independent review digest"]]));
  if (github?.merge) panel.append(consoleFields(github.merge, [["status", "Protected merge"], ["commit", "Verified merge commit"]]));
  if (!next) {
    if (published?.status === "uncertain" || github?.status === "uncertain" || github?.merge?.status === "uncertain") {
      panel.append(element("p", "Remote outcome is uncertain. Inspect the private repository before taking another action.", "notice"));
    }
  } else {
    const [action, label, confirm] = next;
    const known = github?.repo || published?.repo || "";
    const form = consoleForm(state, (values, node) => {
      const status = node.querySelector('[role="status"]');
      if (values.confirm !== confirm(values.repo)) {
        status.textContent = "Type the exact confirmation shown below.";
        return;
      }
      submitConsoleCommand(action, {id: proposal.id, digest: proposal.digest, repo: values.repo, confirm: values.confirm});
    }, label, [
      {id: "repo", label: "Private GitHub owner/repository", value: known, maxLength: 160,
        pattern: "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+"},
      {id: "confirm", label: "Type the exact action confirmation", maxLength: 300}
    ]);
    const preview = element("code", confirm(known || "owner/repository"));
    const status = element("p", "", "subtle");
    status.setAttribute("role", "status");
    const repoInput = form.querySelector("input");
    repoInput.addEventListener("input", () => { preview.textContent = confirm(repoInput.value.trim() || "owner/repository"); });
    form.append(preview, status);
    panel.append(form);
  }
  return disclosed("GitHub release controls", panel);
}

function createV17BrowserScenario(configured, initial = null) {
  const panel = element("div", null, "console-rows");
  const drawer = disclosed("Optional rendered browser check", panel);
  if (!configured) {
    panel.append(element("p", "The host has no approved browser checker. Web smoke checks use static inspection.", "subtle"));
    return {node: drawer, review: () => null};
  }
  const entry = element("input");
  entry.placeholder = "index.html";
  entry.maxLength = 160;
  entry.value = initial?.entry || "";
  const steps = [];
  const sequence = element("div", null, "console-rows");
  const addButton = element("button", "Add browser step");
  addButton.type = "button";
  const state = currentConsole();
  const enabled = v17ConversationIsWritable(state);
  entry.disabled = addButton.disabled = !enabled;
  const status = element("p", "", "subtle");
  status.setAttribute("role", "status");
  function add(step, focus = false) {
    const row = element("fieldset", null, "v17-policy-group");
    row.append(element("legend", `Step ${steps.length + 1}`));
    const select = v17Select([["text", "Expect visible text"], ["click", "Click a test ID"]]);
    select.value = step?.click ? "click" : "text";
    const value = element("input");
    value.value = step?.text || step?.click || "";
    value.maxLength = 128;
    select.disabled = value.disabled = !enabled;
    row.append(v17Labeled("Step type", select), v17Labeled("Expected text or test ID", value));
    sequence.append(row);
    steps.push({select, value});
    addButton.disabled = !enabled || steps.length >= 12;
    if (focus) select.focus();
  }
  for (const step of list(initial?.steps)) add(step);
  drawer.open = Boolean(initial);
  addButton.addEventListener("click", () => add(null, true));
  panel.append(element("p", "Use an in-scope HTML entry. Clicks use data-testid. End with an expected text assertion.", "subtle"),
    v17Labeled("Browser HTML entry", entry), sequence, addButton, status);
  return {node: drawer, review(profile, files) {
    const name = entry.value.trim();
    const ordered = steps.map(({select, value}) => ({[select.value]: value.value.trim()}))
      .filter((step) => Boolean(step.text || step.click));
    status.textContent = "";
    if (!name && !ordered.length) return null;
    if (profile !== "web-smoke" || !name.endsWith(".html") || !files.includes(name) || !ordered.length
        || !ordered.at(-1).text || ordered.some((step) => step.click && !/^[A-Za-z0-9_-]{1,64}$/.test(step.click))) {
      drawer.open = true;
      status.textContent = "Select the Web smoke profile, an in-scope HTML entry, and bounded steps ending with expected text.";
      return false;
    }
    return {entry: name, steps: ordered};
  }};
}
