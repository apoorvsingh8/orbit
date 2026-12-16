"""Offline CLI completion wakes a previously started backlog after its consumer exits."""
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from project_os import backlog, team, team_queue
from project_os.__main__ import parser, run
from project_os.model import ProjectError
from project_os.store import Store


@unittest.skipUnless(os.name == "posix", "Background queue requires POSIX")
class AutomaticHandoff(unittest.TestCase):
    def test_complete_wakes_dependent_exactly_once(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            store = Store(root)
            store.transact(lambda _: ("project.created", {"id": "demo"}), creating=True)
            rows, launches = {}, []

            def cli(*args):
                return run(parser().parse_args(["--root", str(root), *args]))

            def launch(path, request, digest, automatic=False):
                plan = team.preview(path, request)
                self.assertEqual(plan["digest"], digest)
                self.assertTrue(automatic)
                for job in plan["jobs"]:
                    launches.append(job["task"])
                    rows[job["task"]] = {"session": job["id"], "turn": "completed"}

            def consume(path):
                # Simulate a short-lived consumer. Only a real wake can trigger the next pass.
                team_queue.tick(path)
                team_queue.tick(path)
                return "started"

            auth = {"enabled": True, "routes": {"codex": "fixture"}}
            with (patch.object(backlog, "_require_host"),
                  patch.object(team.team_policy, "status", return_value=auth),
                  patch.object(team.team_policy, "host_slots", return_value=2),
                  patch.object(team, "activity", return_value=rows),
                  patch.object(team, "launch", side_effect=launch),
                  patch.object(team_queue, "ensure_consumer", side_effect=consume)):
                backlog.plan(root, {"tasks": [
                    {"id": key, "title": key, "brief": "Compute " + key, "scopes": [key + ".txt"],
                     "dependencies": deps, "acceptance": "Verified integer"}
                    for key, deps in (("a", []), ("b", ["a"]))]})
                cli("backlog", "start")
                self.assertEqual(launches, ["a"])
                self.assertEqual(team_queue.find(team_queue.snapshot(root), "a")["state"], "completed")
                cli("agent", "register", "coordinator", "--provider", "codex", "--capability", "general",
                    "--session-ref", "fixture", "--scope", ".")
                claim = cli("assign", "a", "coordinator")["claim"]
                with self.assertRaises(ProjectError):
                    cli("complete", "a", "--claim", claim)
                artifact = root / "a.txt"
                artifact.write_text("42\n")
                cli("evidence", "a", "--claim", claim, "a.txt")
                team_queue.tick(root)
                self.assertEqual(launches, ["a"])
                artifact.write_text("43\n")
                with self.assertRaises(ProjectError):
                    cli("complete", "a", "--claim", claim)
                self.assertEqual(launches, ["a"])
                artifact.write_text("42\n")
                cli("complete", "a", "--claim", claim)
                self.assertEqual(launches, ["a", "b"])
                team_queue.notify_completed(root)
                team_queue.tick(root)
                self.assertEqual(launches, ["a", "b"])
                self.assertEqual(backlog.status(root)["counts"], {"completed": 1, "pending": 1})
