"""Static assets for the isolated mobile monitor."""

from pathlib import Path


DASHBOARD_ASSETS = Path(__file__).resolve().parents[1] / "workstreams/OS01/dashboard"

HTML = b"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Orbit Monitor by Keel Labs</title>
<link rel="icon" href="/orbit.svg" type="image/svg+xml">
<meta name="color-scheme" content="dark light">
<meta name="theme-color" content="#080A0D">
<script src="/theme.js"></script>
<link rel="stylesheet" href="/keel-theme.css">
<link rel="stylesheet" href="/monitor.css">
<script src="/monitor.js" defer></script>
</head>
<body>
<main>
<header>
  <div class="masthead">
    <div class="brand"><img src="/orbit.svg" width="36" height="36" alt="">
      <span class="brand-type"><strong>Orbit</strong><small><img src="/keel.svg" width="15" height="15" alt="">by Keel Labs</small></span>
    </div>
    <button id="theme-toggle" class="theme-toggle" type="button" aria-label="Switch to light mode">
      <svg class="theme-icon theme-icon-light" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><circle cx="10" cy="10" r="3.4"/><path d="M10 1.7v2m0 12.6v2M1.7 10h2m12.6 0h2M4.1 4.1l1.4 1.4m9 9 1.4 1.4m0-11.8-1.4 1.4m-9 9-1.4 1.4" stroke-linecap="round"/></svg>
          <svg class="theme-icon theme-icon-dark" viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" aria-hidden="true"><path d="M16.9 12.5A7.2 7.2 0 0 1 7.5 3.1 7.2 7.2 0 1 0 16.9 12.5Z"/></svg><span class="theme-label">Light</span>
    </button>
  </div>
  <h1>Project monitor</h1>
</header>
<form id="unlock" autocomplete="off">
  <label for="token">Monitoring token</label>
  <input id="token" type="password" required autocomplete="off" spellcheck="false">
  <button id="connect" type="submit">Connect</button>
</form>
<p id="message" role="status"></p>
<section id="snapshot" hidden>
  <div class="heading"><div><h2 id="project" tabindex="-1"></h2><p id="updated" class="monitor-updated"></p></div>
    <button id="disconnect" type="button" class="secondary-button">Disconnect</button></div>
  <dl>
    <div><dt>Mode</dt><dd id="mode"></dd></div>
    <div><dt>Pending approvals</dt><dd id="approvals"></dd></div>
    <div><dt>Open questions</dt><dd id="questions"></dd></div>
    <div><dt>Reserved slots</dt><dd id="slots"></dd></div>
    <div><dt>Tokens used</dt><dd id="used"></dd></div>
    <div><dt>Tokens reserved</dt><dd id="reserved"></dd></div>
    <div><dt>Uncertain runs</dt><dd id="uncertain"></dd></div>
  </dl>
</section>
</main>
</body>
</html>
"""

CSS = b"""* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; color: var(--ink); background: var(--ambient), var(--base); }
main { max-width: 40rem; margin: 0 auto; padding: clamp(1rem, 5vw, 2rem); }
header { margin-bottom: 1.35rem; }
.masthead { display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 8px; }
.brand { display: flex; align-items: center; gap: 6px; }
.brand img { flex: none; }
.brand-type { display: grid; gap: 2px; line-height: 1; }
.brand strong { font-size: 18px; font-weight: 700; letter-spacing: -.02em; }
.brand small { display: flex; align-items: center; gap: 1px; color: var(--muted); font-size: 12px; }
h1 { font-size: 24px; line-height: 1.25; font-weight: 600; letter-spacing: -.025em; margin: 24px 0 16px; }
form { display: grid; gap: .65rem; max-width: 28rem; background: var(--surface); padding: 16px; border: 1px solid var(--line); border-radius: var(--radius); box-shadow: var(--shadow-card); }
form button { justify-self: start; }
#message:empty { margin: 0; }
label { font-weight: 600; }
input, button { font: inherit; border-radius: 8px; padding: 10px 14px; min-height: 44px; }
input { width: 100%; border: 1px solid var(--line-strong); background: var(--surface); color: var(--ink); }
button { background: var(--primary); color: var(--on-primary); border: 1px solid transparent; cursor: pointer; font-weight: 650; border-radius: 999px; }
button:hover { background: var(--primary-hover); }
button:focus-visible, input:focus-visible { outline: 3px solid var(--focus); outline-offset: 3px; }
.theme-toggle { display: inline-flex; align-items: center; justify-content: center; gap: 7px; background: var(--surface); color: var(--ink); border-color: var(--line-strong); }
.theme-toggle:hover { background: var(--surface-hover); }
.secondary-button { background: var(--surface); color: var(--ink); border-color: var(--line-strong); }
.secondary-button:hover { background: var(--surface-hover); }
#message { color: var(--muted); line-height: 1.625; min-height: 1.625em; }
#message[data-tone="error"] { color: var(--danger); }
#message[data-tone="success"] { color: var(--success); }
#connect[aria-disabled="true"] { opacity: .7; cursor: wait; }
.monitor-updated { margin: 0 0 8px; color: var(--muted); font-size: 12px; font-variant-numeric: tabular-nums; }
.heading { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: .6rem; }
h2 { overflow-wrap: anywhere; font-size: 16px; font-weight: 500; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr)); gap: 12px; }
dl div { border: 1px solid var(--line); border-radius: var(--radius); padding: 16px; background: var(--surface); box-shadow: var(--shadow-card); }
dt { font-size: 12px; color: var(--muted); }
dd { margin: .35rem 0 0; font-size: 18px; font-weight: 650; font-variant-numeric: tabular-nums; }
[hidden] { display: none !important; }
"""

SCRIPT = b"""(() => {
  const node = (id) => document.getElementById(id);
  const form = node("unlock");
  const input = node("token");
  const panel = node("snapshot");
  const connect = node("connect");
  let token = "";
  let request = null;
  let timer = null;

  const show = (id, value) => { node(id).textContent = String(value ?? "Unavailable"); };
  function status(message, tone = "") {
    node("message").dataset.tone = tone;
    show("message", message);
  }
  function setConnecting(active) {
    connect.setAttribute("aria-disabled", String(active));
    form.setAttribute("aria-busy", String(active));
    show("connect", active ? "Connecting..." : "Connect");
  }
  function reset(message, {error = false, focus = false} = {}) {
    token = "";
    clearTimeout(timer);
    request?.abort();
    request = null;
    panel.hidden = true;
    form.hidden = false;
    input.value = "";
    for (const id of ["project", "mode", "approvals", "questions", "slots", "used", "reserved", "uncertain"]) {
      show(id, "");
    }
    show("updated", "");
    setConnecting(false);
    status(message, error ? "error" : "");
    if (focus) input.focus({preventScroll: true});
  }

  async function refresh(initial = false) {
    const active = new AbortController();
    request = active;
    const timeout = setTimeout(() => active.abort(), 6000);
    try {
      const response = await fetch("/api/monitor", {
        headers: {Authorization: "Bearer " + token}, cache: "no-store",
        credentials: "omit", redirect: "error", signal: active.signal
      });
      if (!response.ok) {
        if (request !== active) return;
        const denied = response.status === 401 || response.status === 403;
        reset(denied ? "Access denied. Check the monitoring token." : "Monitor unavailable. Try connecting again.", {error: true, focus: true});
        return;
      }
      const data = await response.json();
      if (request !== active) return;
      show("project", data.project_id);
      show("mode", data.mode);
      show("approvals", data.counts.pending_approvals);
      show("questions", data.counts.open_questions);
      show("slots", data.usage.reserved.slots);
      show("used", data.usage.used.tokens);
      show("reserved", data.usage.reserved.tokens);
      show("uncertain", data.usage.uncertain);
      show("updated", "Updated " + new Date().toLocaleTimeString());
      form.hidden = true;
      panel.hidden = false;
      setConnecting(false);
      if (initial) {
        status("Connected.", "success");
        node("project").focus({preventScroll: true});
      }
      timer = setTimeout(refresh, 15000);
    } catch {
      if (request === active) reset("Monitor disconnected. Reconnect to continue.", {error: true, focus: true});
    } finally {
      clearTimeout(timeout);
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    if (connect.getAttribute("aria-disabled") === "true" || !input.value.trim()) return;
    token = input.value.trim();
    input.value = "";
    setConnecting(true);
    status("Connecting...");
    refresh(true);
  });
  node("disconnect").addEventListener("click", () => reset("Disconnected.", {focus: true}));
  window.addEventListener("pagehide", () => reset("Disconnected."));
})();
"""

ASSETS = {
    "/": ("text/html; charset=utf-8", HTML),
    "/monitor.css": ("text/css; charset=utf-8", CSS),
    "/monitor.js": ("application/javascript; charset=utf-8", SCRIPT),
}

for _asset, _media_type in {
    "orbit.svg": "image/svg+xml",
    "keel.svg": "image/svg+xml",
    "inter-latin.woff2": "font/woff2",
    "keel-theme.css": "text/css; charset=utf-8",
    "theme.js": "application/javascript; charset=utf-8",
}.items():
    ASSETS[f"/{_asset}"] = (_media_type, (DASHBOARD_ASSETS / _asset).read_bytes())
