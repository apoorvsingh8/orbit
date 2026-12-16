"""Durable memory through initialized synthetic workspace boundaries."""

from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import memory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCOPE = {"workstream_id": "docs", "task_id": "draft"}
EARLY = "2026-12-15T18:00:00Z"
LATE = "2026-12-18T18:00:00Z"


class MemoryTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory(prefix="memory-v1-", dir=HERE)
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name)
        self.root = self.base / "project"
        self.cli("init", "synthetic-project")
        self.cli("task", "add", "draft", "Review docs")
        self.notes = self.root / "notes.md"
        self.notes.write_text("A neutral preface\nInventory needs review.\n")
        self.cache = self.root / ".project-os" / "service" / memory.MEMORY_FILE

    def cli(self, *args, root=None):
        proc = subprocess.run([sys.executable, "-B", "-m", "project_os", "--root",
                               str(root or self.root), *args],
                              cwd=ROOT, check=True, capture_output=True, text=True)
        return json.loads(proc.stdout)

    def call(self, name, **payload):
        return memory.handle(self.root, f"memory.{name}", payload)

    def add(self, id, kind="knowledge", **payload):
        return self.call("add", **{"id": id, "kind": kind, "visibility": "project"} | payload)

    def test_sources_are_pinned_and_search_returns_bounded_line_citations(self):
        self.add("docs", "document", path="notes.md")
        (self.root / "answer.py").write_text("# inventory answer\n")
        self.add("code", "code", path="answer.py")
        result = self.call("search", query="inventory")
        citations = {row["id"]: row["citation"] for group in result["groups"] for row in group["records"]}
        self.assertEqual(citations["docs"], {"path": "notes.md", "line": 2,
                         "sha256": sha256(self.notes.read_bytes()).hexdigest()})
        self.assertEqual(citations["code"]["line"], 1)
        self.assertNotIn("Inventory needs review.", self.cache.read_text())
        self.notes.write_text("Inventory has changed.\n")
        self.assertEqual(len(self.call("search", query="inventory")["groups"]), 1)
        self.assertEqual(self.call("context")["status"], "review_required")

    def test_ineligible_sources_and_unconsented_summaries(self):
        private = self.root / ".env"
        private.write_text("synthetic")
        linked = self.root / "linked.md"
        linked.symlink_to(self.notes)
        for value in ("../notes.md", str(self.notes), ".env", "linked.md", "secrets.md"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.add("source", "document", path=value)
        with self.assertRaises(ValueError):
            self.add("summary", "summary", text="Unauthorised synthetic conversation")
        self.add("summary", "summary", text="Reviewed conversation summary", consent=True)
        self.assertTrue(self.call("search", query="reviewed")["groups"])

    def test_scope_local_visibility_and_project_isolation(self):
        self.add("local", text="private-marker", visibility="local")
        self.add("task", text="scoped-marker", scope=SCOPE)
        self.assertFalse(self.call("search", query="marker")["groups"])
        result = self.call("search", query="marker", scope=SCOPE)
        self.assertIn("scoped-marker", json.dumps(result))
        self.assertNotIn("private-marker", json.dumps(result))
        sibling = self.base / "sibling"
        self.cli("init", "sibling", root=sibling)
        self.assertFalse(memory.handle(sibling, "memory.search", {"query": "marker"})["groups"])
        self.assertFalse((sibling / ".project-os/service").exists())

    def test_decision_conflicts_require_review_and_supersession_is_durable(self):
        self.add("choice-a", "preference", key="format", text="CSV")
        self.add("choice-b", "preference", key="format", text="YAML")
        self.assertEqual(self.call("context")["status"], "review_required")
        approved = self.add("choice-c", "decision", key="format", text="JSON",
                            evidence=["notes.md"], supersedes=["choice-a", "choice-b"])
        self.assertEqual(approved["record"]["status"], "proposed")
        with self.assertRaises(ValueError):
            self.call("approve", id="choice-c", expected_revision=2)
        self.call("approve", id="choice-c", expected_revision=1)
        self.assertEqual(self.call("context")["status"], "ready")
        self.call("delete", id="choice-c", expected_revision=2)
        self.assertFalse(self.call("context")["groups"])

    def test_checkpoint_restarts_and_declines_changed_context_or_evidence(self):
        self.add("context-note", text="Ready to work", scope=SCOPE, evidence=["notes.md"])
        self.call("checkpoint", id="checkpoint", scope=SCOPE, next_steps=["context-note"])
        # A new process, independent of the checkpoint writer, resumes the same version.
        result = subprocess.check_output([sys.executable, "-B", "-c",
            "import json,sys; from project_os.memory import handle; "
            "print(json.dumps(handle(sys.argv[1], 'memory.resume', {'id':'checkpoint'})))",
            str(self.root)], cwd=ROOT, text=True)
        self.assertEqual(json.loads(result)["status"], "ready")
        self.notes.write_text("Different synthetic evidence")
        self.assertEqual(self.call("resume", id="checkpoint")["status"], "review_required")
        self.call("revoke", id="context-note", expected_revision=1)
        resumed = self.call("resume", id="checkpoint")
        self.assertFalse(resumed["checkpoint"]["next_steps"])
        self.assertNotIn("Ready to work", self.cache.read_text())

    def test_verified_claim_limits_worker_context(self):
        self.cli("agent", "register", "agent-a", "--provider", "codex")
        self.cli("agent", "register", "agent-b", "--provider", "claude")
        claim = self.cli("assign", "draft", "agent-a")["claim"]
        self.add("only-a", text="a-marker", scope=SCOPE, readers=["agent-a"])
        self.add("only-b", text="b-marker", scope=SCOPE, readers=["agent-b"])
        self.assertFalse(self.call("search", query="marker", scope=SCOPE)["groups"])
        result = memory.context_for(self.root, scope=SCOPE, agent_id="agent-a", claim=claim)
        self.assertIn("a-marker", json.dumps(result))
        self.assertNotIn("b-marker", json.dumps(result))
        self.call("access", id="only-a", expected_revision=1, readers=["agent-b"], visibility="project")
        self.assertNotIn("a-marker", json.dumps(
            memory.context_for(self.root, scope=SCOPE, agent_id="agent-a", claim=claim)))
        with self.assertRaises(ValueError):
            memory.context_for(self.root, scope=SCOPE, agent_id="agent-b", claim=claim)

    def test_redacted_export_rechecks_current_revision_and_selection(self):
        self.add("readable", text="sensitive narrative stays in memory", evidence=["notes.md"])
        preview = self.call("export-preview", ids=["readable"])
        self.assertNotIn("sensitive", json.dumps(preview))
        self.assertNotIn("notes.md", json.dumps(preview))
        self.assertEqual(self.call("export", ids=["readable"], digest=preview["digest"]), preview)
        with self.assertRaises(ValueError):
            self.call("export", ids=["readable"], digest="bad")
        self.call("revoke", id="readable", expected_revision=1)
        with self.assertRaises(ValueError):
            self.call("export", ids=["readable"], digest=preview["digest"])

    def test_retention_expiry_hides_data_and_purge_tombstones_content(self):
        with patch.object(memory, "utc_now", return_value=EARLY):
            self.add("expire", text="expire-me", retention_days=1)
        with patch.object(memory, "utc_now", return_value=LATE):
            self.assertFalse(self.call("search", query="expire-me")["groups"])
            self.assertEqual(self.call("purge"), {"purged": 1, "checkpoints_purged": 0})
        self.assertNotIn("expire-me", self.cache.read_text())
        with self.assertRaises(ValueError):
            self.add("expire", text="Reuse a deleted identifier")

    def test_same_checkpoint_is_portable_after_authorized_reassignment(self):
        self.cli("agent", "register", "codex-worker", "--provider", "codex")
        self.cli("agent", "register", "claude-worker", "--provider", "claude")
        first = self.cli("assign", "draft", "codex-worker")["claim"]
        self.add("checkpoint-note", scope=SCOPE, text="Provider-independent context")
        self.call("checkpoint", id="cross-provider", scope=SCOPE, next_steps=["checkpoint-note"])
        original = memory.resume_for(self.root, checkpoint_id="cross-provider",
                                     agent_id="codex-worker", claim=first)
        self.assertEqual(original["status"], "ready")
        self.cli("requeue", "draft", "--claim", first, "--reason", "synthetic transfer")
        second = self.cli("assign", "draft", "claude-worker")["claim"]
        with self.assertRaises(ValueError):
            memory.resume_for(self.root, checkpoint_id="cross-provider", agent_id="codex-worker", claim=first)
        self.assertEqual(memory.resume_for(self.root, checkpoint_id="cross-provider",
                                          agent_id="claude-worker", claim=second), original)

    def test_public_command_reads_never_replay_revoked_content(self):
        def command(action, request_id, **payload):
            result = subprocess.run(
                [sys.executable, "-B", "-m", "project_os", "--root", str(self.root), "command"],
                cwd=ROOT, input=json.dumps({"action": action, "request_id": request_id, "payload": payload}),
                text=True, capture_output=True, check=True,
            )
            return json.loads(result.stdout)["result"]

        phrase = "synthetic no-replay marker"
        command("memory.add", "create-note", id="approved-note", kind="knowledge",
                key="synthetic private topic", text=phrase)
        self.assertIn(phrase, json.dumps(command("memory.search", "live-search", query="no-replay")))
        command("memory.delete", "delete-note", id="approved-note", expected_revision=1)
        self.assertFalse(command("memory.search", "live-search", query="no-replay")["groups"])
        receipts = self.root / ".project-os/commands"
        self.assertFalse((receipts / "live-search.json").exists())
        for receipt in receipts.glob("*.json"):
            content = receipt.read_text()
            self.assertNotIn(phrase, content)
            self.assertNotIn("synthetic private topic", content)
