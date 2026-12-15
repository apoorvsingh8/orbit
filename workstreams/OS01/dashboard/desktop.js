"use strict";

function hostThreads(sync = snapshot?.host_sync) {
  if (sync?.project_id && sync.project_id !== snapshot?.project?.id) return [];
  return list(sync?.threads);
}

function threadStatusLabel(status) {
  return {notLoaded: "Not loaded", not_loaded: "Not loaded", systemError: "System error"}[status]
    || displayState(status);
}

function observationAge(thread) {
  const storedAge = thread?.age_seconds;
  const delta = typeof snapshot?.observed_at === "string" && thread?.observed_at
    ? (Date.parse(snapshot.observed_at) - Date.parse(thread.observed_at)) / 1000 : NaN;
  const measured = Number.isFinite(storedAge) ? storedAge : delta;
  if (!Number.isFinite(measured) || measured < 0) return null;
  return measured + (snapshotReceivedAt === null ? 0 : (performance.now() - snapshotReceivedAt) / 1000);
}

function hostObservation(thread, sync = snapshot?.host_sync) {
  const age = observationAge(thread);
  const maxAge = Number.isFinite(thread?.max_age_seconds) ? thread.max_age_seconds : sync?.max_age_seconds;
  const sampled = Boolean(thread?.observed_at) && thread.state !== "unobserved";
  const stale = sampled && (thread.state === "stale" || snapshotReadFailed
    || (Number.isFinite(maxAge) && age !== null && age > maxAge));
  const current = sampled && !stale && thread.state === "current";
  const unloaded = ["notLoaded", "not_loaded"].includes(thread?.status);
  const attentionFlags = list(thread?.flags).filter((flag) => ["waitingOnUserInput", "waitingOnApproval"].includes(flag));
  return {
    sampled, stale, current, unloaded, age, maxAge, attentionFlags,
    attention: current && !unloaded && thread.source === "codex_desktop" && attentionFlags.length > 0,
  };
}

function workstreamHostObservation(stream) {
  const sample = hostThreads().find((thread) => thread.thread_id === stream.thread_ref);
  if (sample?.observed_at || (sample && !stream.thread_observed_at)) return sample;
  return {
    thread_id: stream.thread_ref,
    status: stream.thread_status,
    state: sample ? "historical" : stream.observation_freshness,
    source: stream.thread_source,
    flags: stream.thread_flags,
    observed_at: stream.thread_observed_at,
    last_transition: stream.thread_transition,
  };
}

function observationBadge(thread) {
  const observed = hostObservation(thread);
  if (!observed.sampled) return badge("pending", "Unobserved");
  if (observed.stale) return badge("stale", "Stale sample");
  if (!observed.current) return badge("pending", "Last sample");
  if (observed.unloaded) return badge("pending", "Not loaded");
  if (observed.attention) return badge("blocked", "Needs attention");
  return badge("ready", "Current sample");
}

function hostSignalLabel(thread) {
  const observed = hostObservation(thread);
  if (!observed.sampled) return null;
  if (observed.unloaded) return observed.current ? null : "Last sampled status Not loaded";
  const prefix = observed.current
    ? thread.source === "codex_desktop" ? "Observed Desktop status" : "Source-reported status"
    : "Last sampled status";
  return `${prefix} ${threadStatusLabel(thread.status)}`;
}

function coverage(rows) {
  const counts = {current: 0, stale: 0, notLoaded: 0, unobserved: 0};
  for (const thread of rows) {
    const state = hostObservation(thread);
    if (state.stale) counts.stale++;
    else if (state.current && state.unloaded) counts.notLoaded++;
    else if (state.current) counts.current++;
    else counts.unobserved++;
  }
  return counts;
}

function coverageLabel(counts) {
  return `${counts.current} current · ${counts.stale} stale · ${counts.notLoaded ?? 0} not loaded · ${counts.unobserved} unobserved`;
}

function coverageState(counts) {
  const gaps = counts.stale + (counts.notLoaded ?? 0) + counts.unobserved;
  if (counts.current) return gaps ? "partial" : "current";
  if (counts.stale) return "stale";
  return (counts.notLoaded ?? 0) > 0 ? "notLoaded" : "unobserved";
}

function runtimeSourceState(sync) {
  const state = sync.source_status || sync.source_availability
    || (sync.continuous === true ? "continuous" : sync.poll_outcome === "unavailable" ? "unavailable" : "unconfirmed");
  if (state === "continuous" && sync.continuous_source) {
    return hostThreads(sync).some((thread) => thread.source === sync.continuous_source && hostObservation(thread).current)
      ? state : "unconfirmed";
  }
  return state;
}

function desktopHealth(sync) {
  const details = element("div", null, "desktop-fields");
  const source = sync.continuous_source;
  const state = runtimeSourceState(sync);
  const fields = [
    [snapshotReadFailed ? "Last reported background source" : "Background source", state === "continuous" && source
      ? `Continuous · ${sourceLabel(source)}` : displayState(state)],
    ["Last runtime poll", sync.last_poll_at ? `${at(sync.last_poll_at)} · ${displayState(sync.poll_outcome)}` : "Unobserved"],
    ["Last Desktop sample", sync.desktop?.last_observed_at ? at(sync.desktop.last_observed_at) : "Unobserved"],
    ["Freshness threshold", Number.isFinite(sync.max_age_seconds) ? seconds(sync.max_age_seconds) : null],
  ];
  if (snapshotReadFailed) fields.push(["Dashboard connection", "Previous snapshot"]);
  addFields(details, fields.filter(([, value]) => value != null));
  return section("Runtime status source", [details]);
}

function desktopThreadRecord(thread, streams) {
  const stream = streams.find((row) => row.thread_ref === thread.thread_id);
  const description = element("div", null, "record-lines");
  const observed = hostObservation(thread);
  if (observed.sampled) {
    const source = thread.source ? sourceLabel(thread.source) : "Source unreported";
    description.append(element("p", `${source} · ${at(thread.observed_at)} · Age ${seconds(observed.age)}`, "subtle"));
    const status = hostSignalLabel(thread);
    if (status) description.append(element("p", status, "subtle"));
    const transition = sampledTransition(thread.last_transition);
    if (transition) description.append(element("p", transition, "subtle"));
    if (observed.attention) {
      const signal = {waitingOnApproval: "Codex thread is waiting for approval.",
        waitingOnUserInput: "Codex thread is waiting for user input."};
      for (const flag of observed.attentionFlags) description.append(element("p", signal[flag], "subtle"));
    }
    if (!observed.attention && !observed.unloaded && list(thread.flags).length) {
      const label = observed.current ? "Observed flags" : "Last sampled flags";
      description.append(element("p", `${label} ${thread.flags.join(", ")}`, "subtle"));
    }
  } else description.append(element("p", "Awaiting a source sample", "subtle"));
  const title = element("div");
  title.append(stream ? workstreamButton(stream) : element("h3", thread.thread_id));
  title.append(description);
  return record(title, null, observationBadge(thread));
}

function activityRows(activity) {
  if (activity?.project_id && activity.project_id !== snapshot?.project?.id) return [];
  return list(activity?.threads);
}

function activityCounts(activity) {
  const rows = activityRows(activity);
  if (!rows.length) return {current: 0, stale: 0, unobserved: 0};
  const counts = {current: 0, stale: 0, unobserved: 0};
  for (const row of rows) {
    const observed = hostObservation(row, activity);
    if (observed.current) counts.current++;
    else if (observed.stale) counts.stale++;
    else counts.unobserved++;
  }
  return counts;
}

function activityPollLabel(activity, historical = false) {
  if (snapshotReadFailed && !historical) return "Previous snapshot";
  if (activity.enabled === false) return "Disabled";
  const labels = {current: "Succeeded", partial: "Partial response", unavailable: "Unavailable",
    no_targets: "No registered chats", unobserved: "Awaiting poll"};
  return labels[activity.poll_outcome] || displayState(activity.poll_outcome);
}

function activityHealth(activity) {
  const details = element("div", null, "desktop-fields");
  const counts = activityCounts(activity);
  const color = activity.poll_outcome === "unavailable" || snapshotReadFailed ? "stale"
    : activity.poll_outcome === "partial" ? "blocked" : activity.poll_outcome === "current" ? "ready" : "pending";
  const heading = element("div", null, "service-reading");
  heading.append(badge(color, activityPollLabel(activity)), element("span", sourceLabel(activity.source), "subtle"));
  details.append(heading);
  const fields = [
    ["Coverage", `${counts.current} current · ${counts.stale} stale · ${counts.unobserved} unobserved`],
    ["Last poll attempt", at(activity.last_poll_at)],
    ["Last accepted read", at(activity.last_observed_at ?? activity.last_success_at)],
    ["Latest source update", at(activity.last_updated_at)],
  ];
  if (Number.isFinite(activity.interval_seconds)) {
    const continuous = activity.continuous === true && counts.current > 0 && activity.sample_mode !== "manual";
    const cadence = activity.sample_mode === "manual" ? "Last read was manual"
      : continuous ? "Continuous polling reported" : "Continuous polling unconfirmed";
    fields.push(["Poll cadence", `${seconds(activity.interval_seconds)} · ${cadence}`]);
  }
  const change = activity.last_availability_change;
  if (change?.observed_at) {
    const from = {...activity, enabled: true, poll_outcome: change.from};
    const to = {...activity, enabled: true, poll_outcome: change.to};
    fields.push(["Last source change", `${activityPollLabel(from, true)} → ${activityPollLabel(to, true)} · ${at(change.observed_at)}`]);
  }
  addFields(details, fields);
  return section("Persisted activity source", [details]);
}

function activityThreadRecord(thread, activity, streams) {
  const stream = streams.find((row) => row.thread_ref === thread.thread_id);
  const description = element("div", null, "record-lines");
  const observed = hostObservation(thread, activity);
  if (observed.sampled) {
    const updateAge = observationAge({observed_at: thread.updated_at, age_seconds: thread.updated_age_seconds});
    description.append(element("p", `Source update ${at(thread.updated_at)} · Age ${seconds(updateAge)}`, "subtle"),
      element("p", `Read ${at(thread.observed_at)} · Age ${seconds(observed.age)}`, "subtle"));
    const turn = thread.last_turn;
    const turns = {inProgress: "in progress", completed: "completed", interrupted: "interrupted", failed: "failed"};
    if (turn?.observed_at && Object.hasOwn(turns, turn.status)) {
      description.append(element("p", `Historical turn ${turns[turn.status]} · Read ${at(turn.observed_at)}`, "subtle"));
    }
    if (thread.previous_update?.updated_at) {
      description.append(element("p", `Previous source update ${at(thread.previous_update.updated_at)}`, "subtle"));
    }
  } else description.append(element("p", "No activity sample recorded", "subtle"));
  const title = element("div");
  title.append(stream ? workstreamButton(stream) : element("h3", thread.thread_id), description);
  const label = observed.current ? "Current read" : observed.stale ? "Stale read" : "Unobserved";
  return record(title, null, badge(observed.current ? "ready" : observed.stale ? "stale" : "pending", label));
}

function claudeHookSource(sync) {
  const hooks = sync?.claude;
  return hooks?.source === "claude_code_hooks" && hooks.project_id === snapshot.project?.id ? hooks : null;
}

function claudeHookPanel(hooks) {
  if (hooks.state === "unavailable") {
    return section("Claude Code hook events", [], "Hook observations are unavailable.");
  }
  const labels = {
    session_start_observed: "Session start observed",
    prompt_submitted: "Prompt submission observed",
    stop_observed: "Stop hook observed",
    session_ended: "Session end observed",
    permission_prompt_observed: "Permission prompt observed",
    idle_prompt_observed: "Idle prompt observed"
  };
  const sessions = list(hooks.sessions);
  const observed = sessions.map((session) => ({
    session,
    event: Object.hasOwn(labels, session.last_event) ? labels[session.last_event] : null,
    observation: hostObservation(session, hooks)
  }));
  const rows = observed.map(({session, event, observation}) => {
    const description = element("div", null, "record-lines");
    if (event && observation.sampled) {
      description.append(element("p", event, "subtle"),
        element("p", `Received ${at(session.observed_at)} · Age ${seconds(observation.age)}`, "subtle"));
    } else {
      description.append(element("p", "No hook event recorded", "subtle"));
    }
    const title = element("div");
    title.append(element("h3", text(session.agent_id, "Registered agent")), description);
    const status = !event || !observation.sampled ? badge("pending", "Unobserved")
      : observation.current ? badge("ready", "Recent event") : badge("stale", "Historical event");
    return record(title, null, status);
  });
  if (!rows.length) return section("Claude Code hook events", [], "No registered Claude Code sessions.");
  const recent = observed.filter(({event, observation}) => event && observation.current).length;
  const historical = observed.filter(({event, observation}) => event && observation.sampled && !observation.current).length;
  const coverage = element("div", null, "desktop-fields");
  coverage.append(element("p", `${recent} recent · ${historical} historical · ${rows.length - recent - historical} unobserved`, "subtle"));
  return section("Claude Code hook events", [coverage, ...rows]);
}

function desktopPage(sync, streams) {
  if (!sync) return section("Desktop observations", [], "Desktop telemetry is unavailable.");
  const rows = hostThreads(sync);
  const result = element("div", null, "desktop-page");
  const activity = sync.activity;
  if (activity && (!activity.project_id || activity.project_id === snapshot.project?.id)) {
    result.append(activityHealth(activity), section("Recorded chat activity",
      activityRows(activity).map((thread) => activityThreadRecord(thread, activity, streams)), "No registered chats."));
  }
  result.append(desktopHealth(sync), section("Registered runtime observations",
    rows.map((thread) => desktopThreadRecord(thread, streams)), "No registered runtime observations."));
  const hooks = claudeHookSource(sync);
  if (hooks) result.append(claudeHookPanel(hooks));
  return result;
}

function nextObservationExpiry() {
  if (snapshotReadFailed) return null;
  const host = snapshot?.host_sync;
  const streams = list(snapshot?.workstreams).map(workstreamHostObservation);
  const hooks = claudeHookSource(host);
  const samples = [
    ...[...hostThreads(host), ...streams].map((thread) => hostObservation(thread, host)),
    ...activityRows(host?.activity).map((thread) => hostObservation(thread, host.activity)),
    ...list(hooks?.sessions).map((session) => hostObservation(session, hooks)),
  ];
  const delays = samples.map((observed) => {
    return observed.current && observed.age !== null && Number.isFinite(observed.maxAge)
      ? Math.max(1, Math.ceil((observed.maxAge - observed.age) * 1000) + 10) : null;
  }).filter((delay) => delay !== null);
  return delays.length ? Math.min(...delays) : null;
}
