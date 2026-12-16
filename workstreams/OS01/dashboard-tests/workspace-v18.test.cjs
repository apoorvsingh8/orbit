const {readFileSync} = require("node:fs");
const {join} = require("node:path");
const {runInNewContext} = require("node:vm");
const assert = require("node:assert/strict");
const test = require("node:test");

const source = readFileSync(join(__dirname, "../dashboard/workspace-v18.js"), "utf8");

function loadWorkspace(overrides = {}) {
  const state = {data: {project_id: "fixture"}};
  const mount = {replaceChildren() {}};
  const context = {
    currentConsole: () => state, route: () => ["workspace"], byId: () => mount, clearTimeout,
    writeToken: () => "synthetic-csrf", list: (value) => Array.isArray(value) ? value : [],
    ...overrides
  };
  const helpers = runInNewContext(`${source}
    ({workspaceStarter, workspacePriorityRows, workspaceSelection, workspaceClient, clearWorkspaceView, loadWorkspaceThread})`, context);
  return {state, ...helpers};
}

test("unsnoozed decisions surface before pinned threads without pending input", () => {
  const {workspacePriorityRows} = loadWorkspace();
  const result = workspacePriorityRows([
    {id: "snoozed", pinned: true, attention: true, snoozed_until: "2099-12-01T00:00:00Z"},
    {id: "plain", pinned: false}, {id: "needs-input", attention: true}
  ]);
  assert.equal(result.map(({id}) => id).join(","), "needs-input,snoozed,plain");
});

test("compare keeps a primary and only one secondary thread", () => {
  const {workspaceSelection} = loadWorkspace();
  const paired = workspaceSelection(["primary"], "secondary", true);
  assert.equal(paired.join(","), "primary,secondary");
  assert.equal(workspaceSelection(paired, "replacement", true).join(","), "primary,replacement");
  assert.equal(workspaceSelection(paired, "secondary", false).join(","), "secondary");
});

test("clearing a project view fences delayed detail responses before any transcript read", async () => {
  let resolve;
  const actions = [];
  const {state, workspaceClient, clearWorkspaceView, loadWorkspaceThread} = loadWorkspace({
    readV17Action(_state, action) {
      actions.push(action);
      return new Promise((finish) => { resolve = finish; });
    }
  });
  const client = workspaceClient(state);
  client.selected = ["thread-a"];
  const request = loadWorkspaceThread(state, "thread-a");
  clearWorkspaceView(state);
  resolve({project_id: "fixture", thread: {id: "thread-a", kind: "orchestrator", source_id: "run-a"}});
  await request;
  assert.deepEqual(actions, ["workspace.show"]);
  assert.equal(client.details.size, 0);
});

test("the starter copies the visible agent request and supports manual copying after denial", async () => {
  let clipboard = "";
  let denied = false;
  const {workspaceStarter} = loadWorkspace({
    element(tag, text) {
      return {
        tag, textContent: text, children: [],
        append(...children) { this.children.push(...children); },
        setAttribute() {},
        focus() { this.focused = true; },
        select() { this.selected = true; }
      };
    },
    action: (textContent, click) => ({textContent, click}),
    navigator: {
      clipboard: {
        async writeText(text) {
          if (denied) throw new Error("Clipboard blocked");
          clipboard = text;
        }
      }
    }
  });
  const [, prompt, manual, controls] = workspaceStarter().children;
  const [copy, status] = controls.children;
  assert.equal(manual.hidden, true);
  await copy.click();
  assert.equal(clipboard, prompt.textContent);
  assert.match(clipboard, /installed Orbit.*before starting work/);
  assert.equal(status.textContent, "Copied.");
  denied = true;
  await copy.click();
  assert.equal(manual.hidden, false);
  assert.equal(manual.value, prompt.textContent);
  assert.equal(manual.focused && manual.selected, true);
  assert.equal(status.textContent, "Copy the selected prompt.");
});
