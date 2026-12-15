"use strict";

function missionBadge(status) {
  const colors = {verified: "completed", published: "completed", completed: "completed", pass: "completed",
    ready: "ready", dispatching: "assigned", failed: "blocked", fail: "blocked", uncertain: "stale",
    blocked: "blocked", held: "blocked", artifact_changed: "blocked", expired: "blocked", waiting_dependencies: "blocked", awaiting_approval: "pending", pending: "pending"};
  const labels = {start: "Awaiting dispatch", repair: "Repair eligible", verify: "Awaiting verification",
    publish: "Awaiting publication", artifact_changed: "Artifact changed"};
  return badge(colors[status] || "pending", labels[status] || displayState(status));
}

function missionLink(label, id) {
  const link = element("a", label, "mission-link");
  link.href = id ? `#missions/${encodeURIComponent(id)}` : "#missions";
  return link;
}

function missionTitle(mission) {
  return mission.title || mission.artifact || (list(mission.jobs).length === 1 && mission.jobs[0].artifact) || mission.id;
}

function missionTasks(mission) {
  return list(mission.tasks ?? mission.graph?.tasks ?? mission.jobs);
}

function missionJobs(mission) {
  return Array.isArray(mission.jobs) ? mission.jobs : [mission];
}

function artifactLabel(job) {
  return typeof job.artifact === "string" && job.artifact ? job.artifact : job.id;
}

function missionList(missions) {
  const rows = list(missions).map((mission) => record(
    missionLink(missionTitle(mission), mission.id),
    `${mission.id} · ${missionTasks(mission).length} tasks`, missionBadge(mission.status)
  ));
  return section("Founder missions", rows, Array.isArray(missions)
    ? "No missions recorded for this project." : "Mission data is unavailable.");
}

function graphLayers(tasks) {
  const known = new Set(tasks.map((task) => task.id));
  const layers = [];
  const visited = new Set();
  let remaining = [...tasks];
  while (remaining.length) {
    const layer = remaining.filter((task) => list(task.dependencies).every((id) => visited.has(id)));
    if (!layer.length) break;
    for (const task of layer) visited.add(task.id);
    layers.push(layer);
    remaining = remaining.filter((task) => !visited.has(task.id));
  }
  return {layers, remaining, known};
}

function missionGraph(mission, projectTasks, queue) {
  const tasks = missionTasks(mission);
  if (!tasks.length) return section("Task graph", [], "No mission tasks are available.");
  const graph = element("div", null, "mission-graph");
  const {layers, remaining, known} = graphLayers(tasks);
  const taskNames = new Map(tasks.map((task) => [task.id, task.title || artifactLabel(task)]));
  const appendLayer = (rows, name) => {
    const column = element("section", null, "graph-layer");
    column.append(element("h3", name));
    for (const task of rows) {
      const node = element("div", null, "graph-task");
      const attemptId = list(task.attempts).at(-1)?.id;
      const request = queue.find((item) => item.id === attemptId);
      const projectTask = projectTasks.find((row) => row.id === (task.task || request?.task || task.id));
      const title = projectTask ? taskButton(projectTask) : element("h4", task.title || artifactLabel(task));
      const heading = element("div", null, "service-reading");
      heading.append(title, missionBadge(task.status || (projectTask ? taskStatus(projectTask) : "pending")));
      node.append(heading);
      const assignment = task.assigned_worker || projectTask?.agent;
      const worker = assignment || task.agent;
      const provider = providerLabel(task.provider ?? request?.provider ?? mission.provider);
      if (provider) node.append(element("p", provider, "subtle"));
      if (typeof worker === "string" && worker) {
        node.append(element("p", `${assignment ? "Assigned to" : "Selected worker"} ${worker}`, "subtle"));
      }
      const prerequisites = list(task.dependencies);
      if (prerequisites.length) {
        const names = prerequisites.map((id) => known.has(id) ? taskNames.get(id) : `${id} (missing)`);
        node.append(element("p", `Depends on ${names.join(", ")}`, "subtle"));
      }
      if (task.reason) node.append(element("p", reasonText(task.reason), "subtle"));
      column.append(node);
    }
    graph.append(column);
  };
  for (const [index, layer] of layers.entries()) appendLayer(layer, `Stage ${index + 1}`);
  if (remaining.length) appendLayer(remaining, "Unresolved dependencies");
  return section("Task graph", [graph]);
}

function missionRequirements(mission) {
  const requirements = list(mission.requirements ?? mission.graph?.requirements);
  const rows = requirements.map((requirement) => record(
    element("h3", requirement.title || requirement.artifact || requirement.id),
    [requirement.id, ...list(requirement.check_ids)].filter(Boolean).join(" · ")
  ));
  if (!rows.length) {
    for (const job of missionJobs(mission)) {
      if (job.artifact) rows.push(record(element("h3", `Publish ${job.artifact}`), job.requirement));
    }
  }
  return section("Requirements", rows, "No public requirement records.");
}

function checkRows(checks, attempts) {
  const verification = list(attempts).at(-1);
  const reported = verification?.verification?.checks ?? verification?.verdict?.checks;
  const verdicts = new Map(list(reported).map((check) => [check.id, check]));
  const planned = new Map(list(checks).map((check) => [typeof check === "string" ? check : check.id, check]));
  const ids = new Set([...planned.keys(), ...verdicts.keys()]);
  return [...ids].map((id) => {
    const check = planned.get(id);
    const verdict = verdicts.get(id);
    const description = [check?.title || reasonText(check?.kind), reasonText(verdict?.code ?? check?.code)]
      .filter(Boolean).join(" · ");
    return record(element("h4", id), description, missionBadge(verdict?.status || check?.status || "pending"));
  });
}

function jobGroup(label, rows) {
  const group = element("div", null, "mission-job-group");
  if (label) group.append(element("h3", label));
  group.append(...rows);
  return group;
}

function missionChecks(mission) {
  const jobs = missionJobs(mission);
  const groups = jobs.flatMap((job) => {
    const rows = checkRows(job.checks ?? job.acceptance, job.attempts);
    return rows.length ? [jobGroup(jobs.length > 1 ? artifactLabel(job) : null, rows)] : [];
  });
  if (!groups.length && jobs.length !== 1) {
    groups.push(...checkRows(mission.checks ?? mission.graph?.acceptance, mission.attempts));
  }
  return section("Acceptance checks", groups, "No public acceptance checks.");
}

function missionGaps(mission) {
  const rows = list(mission.gaps).flatMap((gap) => {
    const reason = typeof gap === "string" ? gap : gap?.reason || gap?.code;
    if (!reason) return [];
    return [record(element("h3", typeof gap === "string" ? reasonText(gap) : gap.label || reasonText(reason)),
      typeof gap === "object" && gap?.action ? reasonText(gap.action) : null)];
  });
  const jobGaps = {
    artifact_changed: "Published bytes differ from the receipt",
    uncertain: "Confirm the run outcome before retrying",
    waiting_dependencies: "Verify prerequisite artifacts",
    expired: "Approval expired before this job could run",
    awaiting_approval: "Approve the exact mission plan",
    failed: "Review the failed acceptance check",
    stopped: "Review the stopped attempt"
  };
  for (const job of missionJobs(mission)) {
    const uncertain = job.reason === "dispatch_outcome_uncertain" || list(job.attempts).at(-1)?.status === "uncertain";
    const reason = uncertain ? jobGaps.uncertain : jobGaps[job.status] || reasonText(job.reason);
    if (reason && !["completed", "verified", "published"].includes(job.status)) {
      rows.push(record(element("h3", reason), artifactLabel(job), missionBadge(job.status)));
    }
  }
  if (!rows.length && mission.reason) {
    rows.push(record(element("h3", reasonText(mission.reason)), null, missionBadge(mission.status)));
  }
  return section("Gaps", rows, "No gaps reported.");
}

function missionAttempts(mission, queue) {
  const jobs = missionJobs(mission);
  const groups = jobs.flatMap((job) => {
    const rows = list(job.attempts).map((attempt, index) => {
      const label = `Attempt ${attempt.number ?? index + 1}`;
      const checks = list(attempt.verification?.checks ?? attempt.verdict?.checks);
      const failures = checks.filter((check) => check.status === "fail");
      const passed = checks.filter((check) => check.status === "pass").length;
      const result = failures.length ? `${failures.length} failed · ${failures.map((check) => check.id).join(", ")}`
        : passed ? `${passed} ${passed === 1 ? "check" : "checks"} passed` : null;
      const request = queue.find((row) => row.id === (attempt.queue_id ?? attempt.id));
      const provider = providerLabel(attempt.provider ?? request?.provider ?? job.provider ?? mission.provider);
      const details = [provider, reasonText(attempt.reason), result, attempt.run_id && `Run ${attempt.run_id}`,
        (attempt.parent_verdict_digest || index > 0) && "Repair attempt"].filter(Boolean);
      return record(element("h4", label), details.join(" · "), missionBadge(failures.length ? "fail" : attempt.status));
    });
    return rows.length ? [jobGroup(jobs.length > 1 ? artifactLabel(job) : null, rows)] : [];
  });
  const policy = mission.max_repairs;
  if (Number.isInteger(policy)) {
    groups.unshift(record(element("h3", "Repair limit"), `${policy} approved ${policy === 1 ? "repair" : "repairs"} per deliverable`));
  }
  return section("Attempts and repairs", groups, "No attempts recorded.");
}

function artifactVerification(path, digest) {
  if (typeof path !== "string" || !path || path.startsWith("/") || /[\u0000-\u001f]/.test(path)) return null;
  if (path.split("/").some((part) => part === ".." || part === "." || !part)) return null;
  if (typeof digest !== "string" || !/^[a-f0-9]{64}$/.test(digest)) return null;
  const quoted = `'./${path.replaceAll("'", "'\"'\"'")}'`;
  const command = `shasum -a 256 ${quoted}`;
  const block = element("div", null, "artifact-verification");
  block.append(element("p", "From this project's workspace root, run the command and compare the SHA-256."));
  const terminal = element("div", null, "verification-command");
  const status = element("span", "", "subtle");
  status.setAttribute("role", "status");
  const copy = element("button", "Copy command");
  copy.type = "button";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(command);
      status.textContent = "Command copied.";
    } catch {
      status.textContent = "Clipboard unavailable. Select the command to copy it.";
    }
  });
  terminal.append(element("code", command), copy);
  block.append(terminal, status);
  return block;
}

function missionOutcome(mission) {
  const rows = missionJobs(mission).flatMap((job) => {
    const published = job.publication;
    const path = published?.path ?? published?.artifact;
    const digest = published?.result_sha256 ?? published?.sha256 ?? published?.artifact_sha256;
    const verification = artifactVerification(path, digest);
    if (!verification) return [];
    const verificationAttempt = list(job.attempts).find((attempt) => published.run_id && attempt.run_id === published.run_id);
    const recordedChecks = published.check_ids ?? published.checks ?? list(verificationAttempt?.verification?.checks)
      .filter((check) => check.status === "pass").map((check) => check.id);
    const fields = [
      ["Artifact", path], ["SHA-256", digest], ["Run ID", published.run_id],
      ["Verified checks", list(recordedChecks).join(", ")]
    ];
    const body = element("div", null, "mission-body");
    const status = job.status === "artifact_changed"
      ? missionBadge("artifact_changed") : badge("completed", "Published");
    body.append(status);
    addFields(body, fields.filter(([, value]) => value));
    body.append(verification);
    return [body];
  });
  return section("Outcomes", rows, "No verified artifact has been published.");
}

function missionDetail(mission, tasks, queue) {
  const root = element("div", null, "mission-detail");
  root.append(missionLink("All missions"));
  const summary = element("div", null, "mission-body");
  const heading = element("div", null, "service-reading");
  heading.append(element("h3", missionTitle(mission)), missionBadge(mission.status));
  summary.append(heading);
  const fields = [["Mission ID", mission.id], ["Target", mission.artifact], ["Plan digest", mission.digest],
    ...providerFields(mission), ["Approval expires", mission.expires ? at(mission.expires) : null]];
  addFields(summary, fields.filter(([, value]) => typeof value === "string" && value));
  const panels = element("div", null, "group");
  panels.append(missionGaps(mission), missionChecks(mission), missionRequirements(mission), missionAttempts(mission, queue));
  root.append(section("Founder goal", [summary]), missionOutcome(mission), missionGraph(mission, tasks, queue), panels);
  return root;
}

function missionView(snapshot, id) {
  if (!id) return missionList(snapshot.missions);
  const mission = list(snapshot.missions).find((row) => row.id === id);
  if (mission) return missionDetail(mission, list(snapshot.tasks), list(snapshot.queue));
  const link = missionLink("All missions");
  const notice = element("div", null, "mission-body");
  notice.append(element("p", "This mission is unavailable in the selected project."), link);
  return section("Founder missions", [notice]);
}
