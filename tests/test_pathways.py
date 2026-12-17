"""Offline pathways through both coordinator commands and the Orbit CLI."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from project_os.commands import dispatch
from project_os.pathways import FRAME, PATHWAYS, handle
from project_os.store import Store


class PathwayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    def write(self, path, body="synthetic fixture"):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")

    def cli(self, *args):
        result = subprocess.run(
            [sys.executable, "-B", "-m", "project_os", "--root", str(self.root), *args],
            cwd=Path(__file__).resolve().parents[1], capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def command(self, verb, request_id, **payload):
        status, reply = dispatch(self.root, {
            "schema_version": 1, "action": f"pathways.{verb}",
            "request_id": request_id, "payload": payload,
        })
        self.assertEqual(status, 200, reply)
        return reply["result"]

    def preview(self, goal, **payload):
        return handle(self.root, "pathways.preview", {"goal": goal, **payload})["route"]

    def test_all_eight_requested_outcomes_and_empty_folder(self):
        goals = (
            ("Brainstorm product names", "ideate"),
            ("Research import formats", "research"),
            ("Draft requirements for import", "write-requirements"),
            ("Implement existing requirements", "implement-existing-requirements"),
            ("Build a requirements tracker", "build-new"),
            ("Improve import", "improve-existing"),
            ("Run tests for import", "test-qa"),
            ("Run regression tests for the current build", "test-qa"),
            ("Execute the end-to-end acceptance checks", "test-qa"),
            ("Fix import", "diagnose-repair"),
        )
        for goal, pathway in goals:
            with self.subTest(goal=goal):
                route = self.preview(goal)
                self.assertEqual(route["pathway"], pathway)
                self.assertEqual(route["label"], PATHWAYS[pathway][0])
                self.assertTrue(route["next_deliverable"])
                self.assertTrue(route["next_check"])
        self.assertEqual(list(self.root.iterdir()), [])

    def test_generic_change_routes_on_legacy_file_evidence(self):
        self.write("legacy.py")
        result = self.cli("pathway", "preview", "Add CSV export", "--implementation", "legacy.py")
        self.assertIsNone(result["project"])
        self.assertEqual(result["route"]["pathway"], "improve-existing")
        self.assertEqual(result["route"]["implementation"], ["legacy.py"])
        self.assertEqual(self.preview("Improve CSV export")["pathway"], "improve-existing")
        self.assertEqual(self.preview("Please fix CSV export")["pathway"], "diagnose-repair")
        self.assertFalse((self.root / ".project-os").exists())

    def test_requirements_evidence_missing_present_and_override(self):
        missing = self.preview("Implement existing requirements")
        self.assertEqual(missing["status"], "needs-input")
        self.assertEqual(missing["requirements"], [])
        self.assertTrue(missing["question"])
        self.write("src/legacy.py")
        self.assertEqual(self.preview("Implement CSV export")["pathway"], "improve-existing")
        self.write("specs/accepted.md")
        present = self.preview("Implement CSV export", requirements=["specs/accepted.md"])
        self.assertEqual(present["pathway"], "implement-existing-requirements")
        self.assertEqual(present["status"], "selected")
        self.assertEqual(present["requirements"], ["specs/accepted.md"])
        explicit = self.preview("Implement CSV export", pathway="research", requirements=["specs/accepted.md"])
        self.assertEqual((explicit["pathway"], explicit["source"]), ("research", "explicit"))

    def test_greenfield_and_unrelated_spec_do_not_override_intent(self):
        (self.root / ".git").mkdir()
        self.cli("init", "fixture", "--scaffold")
        empty = self.preview("Build a small import tool")
        self.assertEqual(empty["implementation"], [])
        self.assertEqual(empty["pathway"], "build-new")
        self.write("PRD.md")
        self.assertEqual(self.preview("Build a small import tool")["pathway"], "build-new")
        self.assertEqual(self.preview("Build a new tool")["pathway"], "build-new")
        self.assertEqual(self.preview("Build the existing spec")["pathway"], "implement-existing-requirements")
        self.assertEqual(
            self.preview("Implement the accepted parser spec, preserve the CLI")["pathway"],
            "implement-existing-requirements",
        )
        self.assertEqual(self.preview("Build from the approved PRD")["pathway"], "implement-existing-requirements")
        self.write("src/import.py")
        self.assertEqual(self.preview("Implement CSV export")["pathway"], "improve-existing")
        self.assertEqual(self.preview("Build a new tool")["pathway"], "build-new")

    def test_chat_and_cli_share_durable_routes_without_retaining_prose_or_changing_scope(self):
        self.cli("init", "fixture", "--scaffold")
        self.cli("task", "add", "change", "Example change", "--scope", "src/import.py")
        self.cli("agent", "register", "synthetic-worker", "--scope", "src/import.py")
        self.cli("assign", "change", "synthetic-worker")
        store = Store(self.root)
        _, before = store.replay()
        private_goal = "Fix synthetic-private-message"
        route = self.command("record", "record-1", goal=private_goal, conversation="chat-a")["route"]
        self.assertEqual(route["pathway"], "diagnose-repair")
        self.assertIn(FRAME, route["stage_contracts"])
        self.assertEqual(self.command("record", "record-1", goal=private_goal, conversation="chat-a")["route"], route)
        self.assertEqual(self.cli("pathway", "show", "--conversation", "chat-a")["route"], route)
        self.assertNotIn(private_goal, "".join(p.read_text() for p in store.events.glob("*.json")))
        self.assertNotIn(private_goal, (store.directory / "commands/record-1.json").read_text())
        _, after = store.replay()
        self.assertEqual({k: v for k, v in after.items() if k != "pathways"}, before)

    def test_new_goal_after_completed_task_reclassifies_without_reset(self):
        self.cli("adopt", "fixture")
        first = self.cli("pathway", "record", "Improve import", "--conversation", "chat-a")["route"]
        self.cli("task", "add", "change", "Example change", "--scope", "src/import.py")
        self.cli("agent", "register", "worker", "--scope", "src/import.py")
        claim = self.cli("assign", "change", "worker")["claim"]
        self.write("src/import.py")
        self.cli("evidence", "change", "src/import.py", "--claim", claim)
        self.cli("complete", "change", "--claim", claim)
        other = self.command("record", "record-2", goal="Research import options", conversation="chat-b")["route"]
        transition = self.command("record", "record-3", goal="Test the import", conversation="chat-a")["route"]
        self.assertEqual(transition["pathway"], "test-qa")
        self.assertEqual(transition["previous_sequence"], first["sequence"])
        self.assertEqual(self.command("show", "latest")["route"], transition)
        self.assertEqual(self.command("show", "other", conversation="chat-b")["route"], other)
        self.assertIsNone(self.command("show", "unknown", conversation="chat-c")["route"])
        state = Store(self.root).replay()[1]
        self.assertEqual(state["project"]["id"], "fixture")
        self.assertEqual(state["tasks"]["change"]["status"], "completed")
        self.assertEqual(state["tasks"]["change"]["scopes"], ["src/import.py"])

    def test_ambiguous_goal_stays_unsaved_and_missing_input_keeps_explicit_route(self):
        self.cli("init", "fixture")
        ambiguous = self.command("record", "ambiguity", goal="Please help")
        self.assertFalse(ambiguous["recorded"])
        self.assertEqual(ambiguous["route"]["status"], "needs-clarification")
        self.assertIsNone(self.command("show", "empty")["route"])
        blocked = self.command("record", "missing", goal="Handle this", pathway="implement-existing-requirements")
        self.assertTrue(blocked["recorded"])
        self.assertEqual(blocked["route"]["status"], "needs-input")
        self.assertEqual(self.command("show", "blocked")["route"], blocked["route"])

    def test_enrolled_project_route_is_isolated(self):
        self.cli("init", "host")
        peer = self.root / "peer"
        peer.mkdir()
        Store(peer).transact(lambda state: ("project.created", {"id": "peer", "mode": "adopt"}), creating=True)
        self.cli("projects", "add", "peer", str(peer))
        recorded = self.command("record", "peer-route", goal="Research formats", _project="peer")
        self.assertEqual(recorded["project"], "peer")
        self.assertIsNone(self.cli("pathway", "show")["route"])
        self.assertEqual(self.cli("pathway", "show", "--project", "peer")["route"], recorded["route"])

    def test_paths_stay_in_workspace(self):
        self.write("src.py")
        self.assertEqual(self.preview("Improve import", implementation=["src.py"])["implementation"], ["src.py"])
        for path in ("../spec.md", "/tmp/spec.md", ".project-os/cache.sqlite3", "."):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.preview("Implement existing requirements", requirements=[path])
