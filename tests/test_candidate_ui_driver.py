"""Headless Chromium driver for candidate acceptance. Node 22+ provides CDP WebSocket."""

DRIVER = r"""
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const {once} = require("node:events");
const {setTimeout: pause} = require("node:timers/promises");

async function main() {
  const [binary, profile, origin] = process.argv.slice(1);
  assert.match(origin, /^http:\/\/127\.0\.0\.1:\d+$/);
  const browser = spawn(binary, ["--no-first-run", "--no-default-browser-check",
    "--disable-background-networking", "--disable-component-update", "--disable-sync",
    "--remote-debugging-port=0", "--user-data-dir=" + profile, "about:blank"],
  {stdio: ["ignore", "ignore", "pipe"]});
  const closed = once(browser, "exit");
  let socket;
  try {
    const port = await new Promise((resolve, reject) => {
      const limit = setTimeout(() => reject(Error("Chromium debugging port unavailable")), 7000);
      let output = "";
      browser.stderr.on("data", chunk => {
        output += chunk.toString();
        const match = output.match(/DevTools listening on ws:\/\/127\.0\.0\.1:(\d+)/);
        if (match) { clearTimeout(limit); resolve(match[1]); }
      });
      browser.once("error", error => { clearTimeout(limit); reject(error); });
      browser.once("exit", () => { clearTimeout(limit); reject(Error("Chromium exited")); });
    });
    const targets = await (await fetch("http://127.0.0.1:" + port + "/json/list")).json();
    socket = new WebSocket(targets.find(item => item.type === "page").webSocketDebuggerUrl);
    await new Promise((resolve, reject) => {
      socket.addEventListener("open", resolve, {once: true});
      socket.addEventListener("error", reject, {once: true});
    });
    let id = 0;
    const pending = new Map();
    socket.addEventListener("message", event => {
      const response = JSON.parse(event.data);
      if (!pending.has(response.id)) return;
      const [resolve, reject] = pending.get(response.id);
      pending.delete(response.id);
      if (response.error) reject(Error(response.error.message));
      else resolve(response.result);
    });
    const send = (method, params = {}) => new Promise((resolve, reject) => {
      pending.set(++id, [resolve, reject]);
      socket.send(JSON.stringify({id, method, params}));
    });
    const evaluate = async expression => {
      const row = await send("Runtime.evaluate", {expression, returnByValue: true, awaitPromise: true});
      if (row.exceptionDetails) throw Error(row.exceptionDetails.exception?.description || expression);
      return row.result.value;
    };
    const ready = async (expression, name) => {
      const deadline = Date.now() + 6500;
      while (Date.now() < deadline) {
        if (await evaluate(expression)) return;
        await pause(80);
      }
      throw Error("Missing browser state: " + name + "\n" + await evaluate("document.body.innerText.slice(-1000)"));
    };
    const click = async text => {
      const selector = `Array.from(document.querySelectorAll('button, a')).find(e =>
        e.textContent.trim() === ${JSON.stringify(text)} && !e.disabled && e.getClientRects().length)`;
      await ready(`Boolean(${selector})`, text);
      await evaluate(`${selector}.click()`);
    };
    const route = name => evaluate(`location.hash = ${JSON.stringify(name)}`);
    await send("Page.navigate", {url: origin + "/#settings"});
    await click("Show authority and usage");
    await click("Apply offline fixture policy");
    await route("orchestrator");
    await ready("Boolean(document.querySelector('.goal-form textarea:not(:disabled)'))", "goal input");
    await evaluate(`(() => {
      const field = document.querySelector('.goal-form textarea');
      field.value = 'Write a Markdown report at reports/browser.md containing "Browser fixture"';
      field.dispatchEvent(new Event('input', {bubbles: true}));
    })()`);
    await click("Draft plan");
    await click("Approve plan");
    await click("Review execution scope");
    await click("Request execution grant");
    await click("Review execution grant in Inbox");
    await click("Approve execution grant");
    await route("orchestrator");
    await click("Execute approved work");
    await click("Verify and publish artifact");
    await route("deliverables");
    await ready("document.body.innerText.includes('Verified artifact') && document.body.innerText.includes('reports/browser.md')",
                "verified deliverable");
    const visible = await evaluate("document.body.innerText");
    const digest = visible.match(/(?:^|[^a-f0-9])([a-f0-9]{64})(?:[^a-f0-9]|$)/);
    assert(digest, "Artifact digest not visible");
    console.log(JSON.stringify({sha256: digest[1]}));
  } finally {
    socket?.close();
    browser.kill("SIGTERM");
    await Promise.race([closed, pause(2000)]);
  }
}

main().catch(error => { console.error(error); process.exitCode = 1; });
"""
