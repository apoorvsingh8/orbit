"""Synthetic verification for the opt-in Claude Code lifecycle recorder."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from project_os.claude_events import CACHE, MAX_INPUT_BYTES, record, summary


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SESSION = "10000000-0000-4000-8000-000000000001"
OTHER = "10000000-0000-4000-8000-000000000002"
AT = "2026-12-15T10:00:00Z"


def cli(root, *args):
    subprocess.run([sys.executable, "-B", "-m", "project_os", "--root", str(root), *args],
                   cwd=ROOT, check=True, capture_output=True)


class ClaudeEventTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="claude-events-", dir=HERE)
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name).resolve()
        self.workspace = self.base / "workspace"
        cli(self.workspace, "init", "synthetic-claude")
        self.path = self.workspace / ".project-os" / "service" / CACHE

    def register(self, agent="observer", provider="claude-subscription", session=SESSION, root=None):
        fields = ["agent", "register", agent, "--provider", provider]
        if session is not None:
            fields.extend(("--session-ref", session))
        cli(root or self.workspace, *fields)

    def payload(self, event="SessionStart", **fields):
        return {"session_id": SESSION, "cwd": str(self.workspace), "hook_event_name": event} | fields

    def hook(self, data, action="record"):
        command = [sys.executable, "-B", "-m", "project_os.claude_events", "--root",
                   str(self.workspace), action]
        return subprocess.run(command, input=data, cwd=ROOT, capture_output=True, check=True)

    def test_unobserved_projection_is_read_only(self):
        self.register()
        view = summary(self.workspace, now=AT)
        self.assertEqual(view["state"], "unobserved")
        self.assertEqual(view["registered"], 1)
        self.assertEqual(view["sessions"][0]["agent_id"], "observer")
        self.assertFalse(self.path.parent.exists())

    def test_registered_hooks_store_only_minimal_data_and_preserve_ledger(self):
        self.register()
        ledger = self.workspace / ".project-os" / "events"

        def evidence():
            return {path.name: sha256(path.read_bytes()).hexdigest() for path in ledger.iterdir()}

        before = evidence()
        document = self.payload("UserPromptSubmit", prompt="discard-private-prompt",
                                transcript_path="discard-private-path", cwd=str(self.workspace),
                                observed_at="2035-12-15T10:00:00Z", tool_input={"discard": True})
        self.assertTrue(record(self.workspace, document, now=AT))
        raw = json.loads(self.path.read_text())
        self.assertEqual(raw, {"schema_version": 1, "project_id": "synthetic-claude", "sessions": {
            SESSION: {"agent_id": "observer", "last_event": "prompt_submitted", "observed_at": AT},
        }})
        self.assertEqual(evidence(), before)
        self.assertFalse((self.path.parent / "status.json").exists())

    def test_cwd_and_registration_are_both_required(self):
        self.register()
        self.register("codex-agent", "codex", OTHER)
        sibling = self.base / "sibling"
        cli(sibling, "init", "sibling")
        self.register("sibling-agent", root=sibling)
        child = self.workspace / "child"
        child.mkdir()
        escape = self.workspace / "outside"
        escape.symlink_to(sibling, target_is_directory=True)
        for payload in (self.payload(cwd=str(sibling)), self.payload(cwd=str(escape)),
                        self.payload(cwd="child"), self.payload(session_id=OTHER),
                        self.payload(agent_id="subagent"), self.payload(session_id="../escape")):
            with self.subTest(payload=payload):
                self.assertFalse(record(self.workspace, payload, now=AT))
        self.assertFalse(self.path.exists())
        self.assertTrue(record(self.workspace, self.payload(cwd=str(child)), now=AT))
        self.assertEqual(summary(sibling, now=AT)["state"], "unobserved")

    def test_both_provider_labels_require_unambiguous_explicit_binding(self):
        self.register("legacy-label", "claude")
        self.register("unbound", "claude", None)
        self.assertEqual(summary(self.workspace, now=AT)["registered"], 1)
        self.assertTrue(record(self.workspace, self.payload(), now=AT))
        self.register("overlap", "claude-subscription")
        self.assertFalse(record(self.workspace, self.payload(), now=AT))
        self.assertEqual(summary(self.workspace, now=AT)["registered"], 0)
        self.assertEqual(summary(self.workspace, now=AT)["sessions"], [])

    def test_attention_expires_and_older_receipt_cannot_replace_signal(self):
        self.register()
        self.assertTrue(record(self.workspace, self.payload(
            "Notification", notification_type="permission_prompt"), now=AT))
        current = summary(self.workspace, now="2026-12-15T10:00:04Z", max_age_seconds=5)
        self.assertEqual(current["sessions"][0]["attention"], "permission_prompt_observed")
        stale = summary(self.workspace, now="2026-12-15T10:00:05Z", max_age_seconds=5)
        self.assertEqual(stale["state"], "stale")
        self.assertIsNone(stale["sessions"][0]["attention"])
        self.assertFalse(record(self.workspace, self.payload("Stop"), now="2026-12-15T09:59:59Z"))
        self.assertTrue(record(self.workspace, self.payload("Stop"), now="2026-12-15T10:00:06Z"))
        new = summary(self.workspace, now="2026-12-15T10:00:07Z")
        self.assertEqual(new["sessions"][0]["last_event"], "stop_observed")
        self.assertIsNone(new["sessions"][0]["attention"])

    def test_hook_cli_is_silent_and_ignores_unsupported_inputs(self):
        self.register()
        for data in (b"{", b"x" * (MAX_INPUT_BYTES + 1),
                     json.dumps(self.payload("PermissionRequest")).encode(),
                     json.dumps(self.payload("Notification", notification_type="auth_success")).encode()):
            proc = self.hook(data)
            self.assertEqual((proc.stdout, proc.stderr), (b"", b""))
        self.assertFalse(self.path.exists())
        proc = self.hook(json.dumps(self.payload("SessionEnd", reason="discard-me")).encode())
        self.assertEqual((proc.stdout, proc.stderr), (b"", b""))
        view = json.loads(self.hook(b"", "status").stdout)
        self.assertEqual(view["sessions"][0]["last_event"], "session_ended")
        self.assertNotIn("discard-me", self.path.read_text())

    def test_symlinked_cache_is_not_replaced(self):
        self.register()
        self.path.parent.mkdir()
        target = self.base / "do-not-touch"
        target.write_text("untouched")
        self.path.symlink_to(target)
        proc = self.hook(json.dumps(self.payload()).encode())
        self.assertEqual((proc.stdout, proc.stderr), (b"", b""))
        self.assertEqual(target.read_text(), "untouched")
        self.assertTrue(self.path.is_symlink())
