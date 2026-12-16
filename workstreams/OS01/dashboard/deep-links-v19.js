/* Verified, read-only selection for links produced by the Orbit CLI. */
(() => {
  const headings = {
    task: "Task", approval: "Approval", decision: "Decision", deliverable: "Deliverable",
    evidence: "Evidence", thread: "Thread", session: "Session", onboarding: "Onboarding"
  };
  const messages = {
    wrong_project: "This link belongs to a different project. Ask for a fresh link from that project.",
    target_stale: "This item has changed since the link was issued. Ask for a fresh link.",
    target_unavailable: "The linked item is no longer available.",
    invalid_target: "This dashboard link is invalid.",
    workspace_unavailable: "The linked project is unavailable."
  };
  let observedHash;
  let request;
  let panel;

  function erase() {
    request?.abort();
    panel?.remove();
  }

  function show(title, detail, target) {
    panel = document.createElement("section");
    panel.className = "panel";
    panel.id = "orbit-deep-link";
    panel.setAttribute("aria-labelledby", "orbit-deep-link-title");
    panel.dataset.linkState = target ? "selected" : "unavailable";
    if (target) panel.dataset.linkKind = target.kind;
    panel.tabIndex = -1;
    const header = document.createElement("header");
    header.className = "panel-heading";
    const label = document.createElement("div");
    const heading = document.createElement("h2");
    heading.id = "orbit-deep-link-title";
    heading.textContent = title;
    const description = document.createElement("p");
    description.textContent = detail;
    label.append(heading, description);
    header.append(label);
    panel.append(header);
    if (target) addDetailControl(header, target);
    document.querySelector(".page-heading").after(panel);
    panel.focus();
  }

  function addReadControl(header, target) {
    const {kind, id, parent, revision} = target;
    const routes = {
      deliverable: ["Open verified preview", "planning.artifact", {id: parent, job_id: id}],
      evidence: ["Open check receipt", "quality.status", {run_id: id}],
      task: ["Open plan task", "planning.show", {id: parent}]
    };
    const [label, action, args] = routes[kind];
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    header.append(button);
    const output = document.createElement("div");
    output.setAttribute("aria-live", "polite");
    header.after(output);
    button.addEventListener("click", async () => {
      button.disabled = true;
      output.textContent = "Loading linked record…";
      try {
        const state = currentConsole();
        if (state.scope || state.data?.project_id !== target.project_id) throw new Error();
        const result = await readV17Action(state, action, args);
        if (!output.isConnected || state !== currentConsole()) return;
        if (kind === "deliverable" && result?.artifact?.sha256 === revision && typeof result.preview === "string") {
          const preview = document.createElement("pre");
          preview.className = "artifact-preview";
          preview.textContent = result.preview;
          output.replaceChildren(preview);
          if (result.truncated) output.append(element("p", "Preview limited to 4 KiB.", "subtle"));
        } else if (kind === "evidence" && result?.run_id === id && result.evidence_sha256 === revision) {
          output.replaceChildren(qualityReviewReceipt(result));
        } else if (kind === "task" && Array.isArray(result?.tasks) && result.digest === revision) {
          const task = result.tasks.find(row => row.id === id);
          if (!task) throw new Error();
          const description = task.description ? element("p", task.description) : null;
          output.replaceChildren(...[description, consoleFields(task, [
            ["id", "Task"], ["dependencies", "Depends on"]
          ])].filter(Boolean));
        } else {
          output.textContent = "The linked item changed or is unavailable. Ask for a fresh link.";
        }
      } catch {
        if (output.isConnected) output.textContent = "Orbit could not load the linked record. Refresh and try again.";
      } finally {
        button.disabled = false;
      }
    });
  }

  function addDetailControl(header, target) {
    const {kind, id, parent} = target;
    if (kind === "deliverable" || kind === "evidence" && target.detail === "quality" || kind === "task" && parent) {
      addReadControl(header, target);
      return;
    }
    const encoded = encodeURIComponent(id);
    const routes = {
      approval: `#inbox/${encoded}`,
      session: `#sessions/${encoded}`,
      decision: parent ? `#orchestrator/${encodeURIComponent(parent)}` : null
    };
    if (["task", "thread"].includes(kind) || kind === "decision" && !parent) {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = `Open ${kind}`;
      button.addEventListener("click", () => {
        if (kind === "task") openDetail("task", id, button);
        else if (kind === "thread") selectWorkspaceThread(currentConsole(), id);
        else {
          const question = [...document.querySelectorAll("[data-orbit-question]")]
            .find(node => node.dataset.orbitQuestion === id);
          if (question) {
            question.tabIndex = -1;
            question.focus();
          }
        }
      });
      header.append(button);
    } else if (Object.hasOwn(routes, kind) && routes[kind]) {
      const link = document.createElement("a");
      link.className = "secondary-link";
      link.href = routes[kind];
      link.textContent = kind === "decision" ? "Open workflow" : `Open ${kind}`;
      header.append(link);
    }
  }

  function validated(target, page, params) {
    return target?.schema_version === 1 && target.page === page && Object.hasOwn(headings, target.kind)
      && target.project_id === params.get("project") && target.kind === params.get("kind")
      && target.id === params.get("id") && target.parent === params.get("parent")
      && target.revision === params.get("revision") && typeof target.title === "string"
      && (target.status === null || typeof target.status === "string");
  }

  async function readLink() {
    const hash = location.hash;
    if (hash === observedHash) return;
    observedHash = hash;
    erase();
    const match = /^#([a-z]+)\/\/link(?:\?(.*))?$/.exec(hash);
    if (!match) return;
    const [, page, query = ""] = match;
    if (!query || query.length > 800) {
      show("Link unavailable", messages.invalid_target);
      return;
    }
    const params = new URLSearchParams(query);
    request = new AbortController();
    const signal = request.signal;
    let failure = "Orbit could not verify this link. Try opening it again.";
    try {
      const response = await fetch(`/api/deep-link?${params}`, {
        cache: "no-store", credentials: "same-origin", redirect: "error",
        signal: AbortSignal.any([signal, AbortSignal.timeout(8000)])
      });
      const target = await response.json();
      if (signal.aborted || location.hash !== hash) return;
      if (response.ok && validated(target, page, params)) {
        const picker = document.getElementById("project-select");
        if (picker.value) switchProject({target: {value: ""}});
        const detail = [headings[target.kind], target.id, target.status?.replaceAll("_", " ")]
          .filter(Boolean).join(" · ");
        show(target.title, detail, target);
        return;
      }
      if (response.status === 401 || response.status === 403) failure = "This dashboard denied the link.";
      else if (Object.hasOwn(messages, target?.error)) failure = messages[target.error];
      else if (response.ok) failure = messages.invalid_target;
    } catch {
      if (signal.aborted || location.hash !== hash) return;
    }
    show("Link unavailable", failure);
  }

  window.orbitDeepLinks = {
    scopeChanged(selection) {
      if (!selection || !/^#[a-z]+\/\/link(?:\?|$)/.test(location.hash)) return;
      erase();
      location.hash = location.hash.split("//", 1)[0];
    }
  };
  window.addEventListener("hashchange", readLink);
  window.addEventListener("popstate", readLink);
  document.addEventListener("DOMContentLoaded", readLink, {once: true});
})();
