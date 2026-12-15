"""Onboarding stores advisory choices without changing execution authority."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from project_os import plan_settings
from project_os.store import Store


class PlanSettingsTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1])
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.store = Store(self.root)
        self.store.transact(
            lambda _: ("project.created", {"id": "example", "mode": "init"}),
            creating=True,
        )
        self.settings = self.store.directory / "plan-settings.json"

    def test_existing_workspace_defaults_to_none_without_creating_settings(self):
        expected = {"schema_version": 1, "plans": ["none"], "preferred_worker": None}
        self.assertEqual(plan_settings.load(self.root), expected)
        self.assertFalse(self.settings.exists())
        self.assertEqual(plan_settings.save(self.root, plans=None)["plans"], ["none"])
        self.assertEqual(json.loads(self.settings.read_text()), expected)

    def test_multi_plan_preferences_survive_restart_and_repeated_setup(self):
        plans = ["claude", "local", "codex", "manual"]
        plan_settings.save(self.root, plans="claude, local,codex,manual", preferred_worker="local")
        expected = {"schema_version": 1, "plans": plans, "preferred_worker": "local"}
        program = ("import json, sys\nfrom project_os.plan_settings import load\n"
                   "print(json.dumps(load(sys.argv[1])))")
        restarted = subprocess.run(
            [sys.executable, "-B", "-c", program, str(self.root)], check=True,
            cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=8,
        )
        self.assertEqual(json.loads(restarted.stdout), expected)
        before = self.settings.stat().st_ino
        observed = plan_settings.save(self.root, plans=None)
        self.assertEqual(observed["plans"], plans)
        self.assertEqual(observed["preferred_worker"], "local")
        self.assertEqual(self.settings.stat().st_ino, before)
        self.assertEqual(plan_settings.save(self.root, plans=None, preferred_worker="claude")
                         ["preferred_worker"], "claude")
        self.assertEqual(plan_settings.save(self.root, plans=plans)["preferred_worker"], None)

    def test_provider_preferences_preserve_existing_authority_and_task_state(self):
        service = self.store.directory / "service"
        service.mkdir()
        config = service / "config.json"
        existing_config = b'{"schema_version":1,"allow_subscription":false,"limits":{} }\n'
        config.write_bytes(existing_config)
        self.store.transact(lambda _: ("agent.registered", {
            "id": "existing", "provider": "codex", "capabilities": [], "scopes": ["docs"],
        }))
        prior = self.store.replay()
        plan_settings.save(self.root, plans=["codex", "claude"], preferred_worker="claude")
        self.assertEqual(self.store.replay(), prior)
        self.assertEqual(config.read_bytes(), existing_config)
        self.assertFalse((service / "events").exists())

    def test_route_fields_map_worker_registration_and_detect_only_executable_names(self):
        observed = {"codex": "/fixture/private-path/codex", "ollama": "/fixture/ollama"}

        with patch("project_os.plan_settings.shutil.which", side_effect=observed.get) as which:
            public = plan_settings.save(self.root, plans=["codex", "claude", "local"],
                                        preferred_worker="claude")
        self.assertEqual([call.args[0] for call in which.call_args_list],
                         ["codex", "claude", "ollama", "lms"])
        rows = {row["plan"]: row for row in public["routes"]}
        self.assertTrue(rows["claude"]["selected"])
        self.assertTrue(rows["claude"]["preferred"])
        self.assertFalse(rows["codex"]["preferred"])
        self.assertEqual(rows["codex"]["workers"], [
            {"provider": "codex-subscription", "agent_provider": "codex", "executable": "codex",
             "installation": "detected", "readiness": "unverified",
             "required_settings": ["allow_subscription"]},
        ])
        claude = rows["claude"]["workers"][0]
        self.assertEqual(claude["provider"], "claude-subscription")
        self.assertEqual(claude["agent_provider"], "claude")
        self.assertEqual(claude["installation"], "not_detected")
        self.assertEqual(claude["readiness"], "unverified")
        self.assertIn("claude_usage_credits_disabled", claude["required_settings"])
        self.assertEqual([(item["provider"], item["agent_provider"], item["installation"])
                          for item in rows["local"]["workers"]],
                         [("ollama", "codex", "detected"), ("lmstudio", "codex", "not_detected")])
        self.assertEqual(rows["manual"]["workers"], [])
        self.assertEqual(rows["none"]["workers"], [])
        self.assertNotIn("private-path", json.dumps(public))
        self.assertNotIn("installation", self.settings.read_text())

    def test_public_skill_status_changes_after_workspace_install(self):
        plan_settings.save(self.root, plans=["codex", "claude"])
        routes = {row["plan"]: row for row in plan_settings.public(self.root)["routes"]}
        self.assertEqual(routes["codex"]["skill_status"], "missing")
        self.assertEqual(routes["claude"]["skill_status"], "missing")
        self.assertNotIn("skill_status", routes["local"])
        for host in (".agents", ".claude"):
            skill = self.root / host / "skills/project-orchestrator/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text("Private fixture content", encoding="utf-8")
        record = plan_settings.public(self.root)
        routes = {row["plan"]: row for row in record["routes"]}
        self.assertEqual(routes["codex"]["skill_status"], "present")
        self.assertEqual(routes["claude"]["skill_status"], "present")
        encoded = json.dumps(record)
        for private in ("Private fixture content", "SKILL.md", ".agents", ".claude", str(self.root)):
            self.assertNotIn(private, encoded)

    def test_symlinked_and_obstructed_skills_are_not_reported_present(self):
        actual = self.root / "external"
        target = actual / "skills/project-orchestrator/SKILL.md"
        target.parent.mkdir(parents=True)
        target.touch()
        (self.root / ".agents").symlink_to(actual, target_is_directory=True)
        claude = self.root / ".claude/skills/project-orchestrator/SKILL.md"
        claude.parent.mkdir(parents=True)
        claude.symlink_to(target)
        result = plan_settings.save(self.root, plans=["codex", "claude"])
        statuses = {row["plan"]: row["skill_status"] for row in result["routes"] if "skill_status" in row}
        self.assertEqual(statuses, {"codex": "unknown", "claude": "unknown"})
        claude.unlink()
        claude.mkdir()
        rows = {row["plan"]: row for row in plan_settings.public(self.root)["routes"]}
        self.assertEqual(rows["claude"]["skill_status"], "unknown")

    def test_non_executing_plans_and_invalid_selections(self):
        plan_settings.save(self.root, plans=["manual"], preferred_worker="manual")
        preferred = next(row for row in plan_settings.public(self.root)["routes"] if row["preferred"])
        self.assertEqual((preferred["kind"], preferred["workers"]), ("manual", []))
        before = self.settings.read_bytes()
        for plans, prefer in [
            ([], None), ({}, None), (["codex", "codex"], None),
            (["none", "claude"], None), (["other"], None), (["local"], "codex"),
            (["codex", None], None), (["codex"], ["codex"]),
        ]:
            with self.subTest(plans=plans, prefer=prefer), self.assertRaises(ValueError):
                plan_settings.save(self.root, plans=plans, preferred_worker=prefer)
            self.assertEqual(self.settings.read_bytes(), before)

    def test_none_cannot_be_preferred_even_when_selected(self):
        plan_settings.save(self.root, plans=["none"])
        for plans in (["none"], None):
            with self.subTest(plans=plans), self.assertRaisesRegex(ValueError, "cannot be a preferred worker"):
                plan_settings.save(self.root, plans=plans, preferred_worker="none")
        self.assertEqual(plan_settings.load(self.root)["plans"], ["none"])
        self.assertIsNone(plan_settings.load(self.root)["preferred_worker"])

    def test_unsupported_settings_and_symlinks_are_preserved(self):
        contents = b'{"schema_version":2,"plans":["manual"],"preferred_worker":null}\n'
        self.settings.write_bytes(contents)
        with self.assertRaisesRegex(ValueError, "Invalid plan settings"):
            plan_settings.save(self.root, plans=["none"])
        self.assertEqual(self.settings.read_bytes(), contents)
        target = self.root / "preserved-settings"
        self.settings.rename(target)
        self.settings.symlink_to(target)
        with self.assertRaisesRegex(ValueError, "cannot be a symlink"):
            plan_settings.save(self.root, plans=["none"])
        self.assertEqual(target.read_bytes(), contents)

    def test_uninitialized_directory_is_not_modified(self):
        different = self.root / "uninitialized"
        different.mkdir()
        with self.assertRaises(ValueError):
            plan_settings.save(different, plans=["manual"])
        self.assertFalse((different / ".project-os").exists())


if __name__ == "__main__":
    unittest.main()
