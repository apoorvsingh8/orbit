"""Static assets for the isolated mobile monitor."""

HTML = b"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Project OS monitor</title>
<link rel="stylesheet" href="/monitor.css">
<script src="/monitor.js" defer></script>
</head>
<body>
<main>
<header><p class="eyebrow">Project OS</p><h1>Project monitor</h1></header>
<form id="unlock" autocomplete="off">
  <label for="token">Monitoring token</label>
  <input id="token" type="password" required autocomplete="off" spellcheck="false">
  <button type="submit">Connect</button>
</form>
<p id="message" role="status">Enter a monitoring token to view this workspace.</p>
<section id="snapshot" hidden>
  <div class="heading"><h2 id="project"></h2><button id="disconnect" type="button">Disconnect</button></div>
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

CSS = b"""html { color-scheme: light dark; font: 1rem system-ui, sans-serif; }
body { margin: 0; background: light-dark(#eff4f3, #121e22); color: light-dark(#102a2a, #e4f6ed); }
main { margin: 0 auto; max-width: 38rem; padding: clamp(1rem, 5vw, 2rem); }
header { border-bottom: 1px solid #5c8178; margin-bottom: 1.6rem; }
.eyebrow { font-size: .9rem; font-weight: 650; }
h1 { margin-top: .3rem; font-size: clamp(1.65rem, 6vw, 2.5rem); }
form { display: grid; gap: .7rem; max-width: 28rem; }
label { font-weight: 650; }
input, button { font: inherit; border-radius: .5rem; padding: .75rem; min-height: 44px; box-sizing: border-box; }
input { width: 100%; border: 1px solid #5c8178; }
button { background: #286a55; color: #fff; border: 1px solid transparent; cursor: pointer; }
button:focus-visible, input:focus-visible { outline: 3px solid #7daab5; outline-offset: 2px; }
.heading { display: flex; justify-content: space-between; align-items: center; gap: .6rem; }
h2 { overflow-wrap: anywhere; }
dl { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 10rem), 1fr)); gap: .65rem; }
dl div { border: 1px solid #5c8178; border-radius: .65rem; padding: .75rem; }
dt { font-size: .9rem; }
dd { margin: .35rem 0 0; font-size: 1.3rem; font-weight: 650; }
[hidden] { display: none !important; }
"""

SCRIPT = b"""(() => {
  const node = (id) => document.getElementById(id);
  const form = node("unlock");
  const input = node("token");
  const panel = node("snapshot");
  let token = "";
  let request = null;
  let timer = null;

  const show = (id, value) => { node(id).textContent = String(value ?? "Unavailable"); };
  function reset(message) {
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
    show("message", message);
  }

  async function refresh() {
    const active = new AbortController();
    request = active;
    const timeout = setTimeout(() => active.abort(), 6000);
    try {
      const response = await fetch("/api/monitor", {
        headers: {Authorization: "Bearer " + token}, cache: "no-store",
        credentials: "omit", redirect: "error", signal: active.signal
      });
      if (!response.ok) throw new Error();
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
      show("message", "Updated " + new Date().toLocaleTimeString());
      form.hidden = true;
      panel.hidden = false;
      timer = setTimeout(refresh, 15000);
    } catch {
      if (request === active) reset("Monitoring is unavailable. Check access and reconnect.");
    } finally {
      clearTimeout(timeout);
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    request?.abort();
    token = input.value.trim();
    input.value = "";
    show("message", "Connecting...");
    refresh();
  });
  node("disconnect").addEventListener("click", () => reset("Disconnected."));
  window.addEventListener("pagehide", () => reset("Disconnected."));
})();
"""

ASSETS = {
    "/": ("text/html; charset=utf-8", HTML),
    "/monitor.css": ("text/css; charset=utf-8", CSS),
    "/monitor.js": ("application/javascript; charset=utf-8", SCRIPT),
}
