"use strict";

function dashboardReadState(page, needsConsole, snapshot, snapshotError, consoleState) {
  if (page === "onboarding") return "ready";
  const waitsForStatus = !snapshot && !snapshotError;
  const waitsForConsole = needsConsole && !consoleState.data && !consoleState.fault;
  if (page === "workspace") return waitsForConsole ? "loading" : "ready";
  return waitsForStatus || waitsForConsole ? "loading" : "ready";
}

function renderDashboardReadState(page, needsConsole, snapshot, snapshotError, consoleState) {
  const loading = dashboardReadState(page, needsConsole, snapshot, snapshotError, consoleState) === "loading";
  const skeleton = document.getElementById("dashboard-loading");
  skeleton.hidden = !loading;
  if (loading) {
    skeleton.dataset.layout = page === "workspace" || page === "orchestrator" ? "paired" : "list";
  }
  return loading;
}

function updateDashboardConnection(tone, label, detail = "") {
  const status = document.getElementById("connection");
  status.dataset.tone = tone;
  if (status.textContent !== label) status.textContent = label;
  if (detail) status.title = detail;
  else status.removeAttribute("title");
}

function renderCommandFeedback(state) {
  const node = document.getElementById("command-announcement");
  const message = state.pending ? state.pendingLabel || "Working…" : state.resultLabel || "";
  node.dataset.tone = state.pending ? "progress" : "success";
  if (node.textContent !== message) node.textContent = message;
}

function preserveSurfaceControls(node, update) {
  const active = document.activeElement;
  const controls = [...node.querySelectorAll("button, a[href], summary")];
  const key = (control) => [
    control.tagName, control.getAttribute("aria-label") || control.textContent.trim(),
    control.getAttribute("href"), control.closest("article")?.querySelector("h2, h3")?.textContent
  ].join("|");
  const focused = controls.includes(active) ? key(active) : active === document.body ? node.focusBookmark : null;
  const open = new Set(controls.filter((control) => control.tagName === "SUMMARY" && control.parentElement.open).map(key));
  update();
  node.focusBookmark = null;
  for (const control of node.querySelectorAll("button, a[href], summary")) {
    const identity = key(control);
    if (control.tagName === "SUMMARY" && open.has(identity)) control.parentElement.open = true;
    if (focused && identity === focused && document.activeElement === document.body) {
      if (control.disabled) node.focusBookmark = focused;
      else control.focus({preventScroll: true});
    }
  }
}
