"use strict";

const assert = require("node:assert/strict");
const {readFileSync} = require("node:fs");
const {webcrypto, createHash} = require("node:crypto");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../dashboard/opt-in.js"), "utf8");

function evaluate(expression) {
  return vm.runInNewContext(script + "\n" + expression, {
    crypto: webcrypto, TextEncoder, list: (value) => Array.isArray(value) ? value : []
  });
}

test("monitor provisioning returns only the credential digest in the command payload", async () => {
  const draft = await evaluate('createMonitorCredential(1, Date.parse("2026-01-01T00:00:00Z"))');
  assert.match(draft.credential, /^[0-9a-f]{64}$/);
  assert.equal(draft.payload.token_digest, createHash("sha256").update(draft.credential).digest("hex"));
  assert.equal(draft.payload.expires, "2026-01-01T01:00:00.000Z");
  assert(!JSON.stringify(draft.payload).includes(draft.credential));
});

test("tool previews preserve repeated inventory states and type numbers explicitly", () => {
  assert.deepEqual(Array.from(evaluate('parseToolArgument("array", "open, ready, open")')), ["open", "ready", "open"]);
  assert.equal(evaluate('parseToolArgument("integer", "8")'), 8);
  assert.equal(evaluate('parseToolArgument("string", "008")'), "008");
});

test("a selected artifact can change its checkpoint without dropping other opt-ins", () => {
  const value = evaluate(`memoryReplan({
    id:"sample", digest:"previous", goal:"report",
    jobs: [
      {artifact:"reports/one.md", memory_context:{checkpoint_id:"old"}},
      {artifact:"reports/two.md", memory_context:{checkpoint_id:"retain"}}
    ]
  }, "reports/one.md", {checkpoint_id:"reviewed",sha256:"sha"})`);
  assert.deepEqual(JSON.parse(JSON.stringify(value)), {
    id: "sample", expected_digest: "previous", goal: "report",
    memory_context: {
      "reports/one.md": {checkpoint_id: "reviewed", sha256: "sha"},
      "reports/two.md": {checkpoint_id: "retain"}
    }
  });
});

test("notification setup scopes delivery kinds and carries only an environment reference", () => {
  const payload = evaluate('notificationPayload("https://receiver.example/notify", "both", "UTC", "FIXTURE_NOTIFY", "3", Date.parse("2026-01-01T00:00:00Z"))');
  assert.deepEqual(JSON.parse(JSON.stringify(payload)), {
    enabled: true, endpoint: "https://receiver.example/notify", start_at: "2026-01-01T00:00:00.000Z",
    kinds: ["execution", "daily_summary"], timezone: "UTC", bearer_env: "FIXTURE_NOTIFY", max_attempts: 3
  });
  const request = evaluate('notificationSetupRequest(notificationPayload("https://receiver.example/notify", "execution", "UTC", "", "3", 0))');
  assert.match(request, /schema_version to 1/);
  assert(!request.includes("1970"));
});
