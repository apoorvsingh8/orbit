"""Local ZIP workspace setup with a disposable copy of the installed toolkit."""

from pathlib import Path
import json
import shutil
import subprocess
import sys
import tempfile
import unittest

from project_os import onboard_workspace
from project_os import plan_settings


CHECKOUT = Path(__file__).resolve().parents[1]


class WorkspaceOnboardingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = tempfile.TemporaryDirectory(prefix=".workspace-install-test-", dir=CHECKOUT / "tests")
        cls.addClassCleanup(fixture.cleanup)
        cls.toolkit = Path(fixture.name) / "Durable Toolkit"
        cls.toolkit.mkdir()
        for name in ("project-os", "setup.py", "CLAUDE.md"):
            shutil.copy2(CHECKOUT / name, cls.toolkit / name)
        for name in ("project_os", "workstreams", ".claude"):
            shutil.copytree(CHECKOUT / name, cls.toolkit / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "test_*.py", ".os02-test-*"))

    def setUp(self):
        fixture = tempfile.TemporaryDirectory(prefix=".workspace-root-test-", dir=self.toolkit.parent)
        self.addCleanup(fixture.cleanup)
        self.directory = Path(fixture.name)
        self.root = self.directory / "Project's Working Folder"

    def prepare(self, project_id=None):
        return onboard_workspace.prepare_workspace(self.root, project_id=project_id, toolkit=self.toolkit)

    def skills(self, *plans):
        return onboard_workspace.install_project_skills(self.root, plans=plans, toolkit=self.toolkit)

    def command(self, *args):
        result = subprocess.run([sys.executable, "-B", str(self.toolkit / "project-os"),
                                 "--root", str(self.root), *args],
                                cwd=self.directory, capture_output=True, text=True, check=True)
        return json.loads(result.stdout)

    def test_create_and_repeat_use_the_installed_launcher_without_rewriting_ledger(self):
        first = self.prepare()
        self.assertEqual(first["mode"], "init")
        self.assertEqual(first["project_id"], "project-s-working-folder")
        self.assertEqual(first["launcher"], str(self.toolkit / "project-os"))
        self.assertEqual(first["agent_routing"]["status"], "created")
        route = (self.root / "PROJECT-OS.md").read_text()
        self.assertIn(str(self.toolkit / "project-os"), route)
        self.assertIn("plan-settings.json", route)
        self.assertIn("preferred_worker", route)
        self.assertIn("PROJECT-OS.md", (self.root / "AGENTS.md").read_text())
        self.assertNotIn(chr(92) + chr(96), route)
        shell = route.split("```sh\n", 1)[1].split("```", 1)[0]
        readback = subprocess.run(["/bin/sh", "-n"], input=shell, text=True, capture_output=True)
        self.assertEqual(readback.returncode, 0, readback.stderr)

        self.command("task", "add", "keep", "Keep this task on repeat")
        before = {path.name: path.read_bytes() for path in (self.root / ".project-os/events").iterdir()}
        self.assertEqual(self.prepare()["mode"], "existing")
        self.assertEqual(self.prepare()["agent_routing"]["status"], "present")
        files = self.root / ".project-os/events"
        self.assertEqual({path.name: path.read_bytes() for path in files.iterdir()}, before)
        self.assertIn("keep", self.command("resume")["tasks"])
        with self.assertRaisesRegex(onboard_workspace.WorkspaceSetupError, "already belongs to project"):
            self.prepare("different-id")

    def test_adoption_keeps_existing_instructions_and_routing(self):
        self.root.mkdir()
        custom_agent = self.root / "AGENTS.md"
        custom_route = self.root / "PROJECT-OS.md"
        custom_agent.write_text("# Existing agent rules\n")
        custom_route.write_text("# Local routing\n")
        result = self.prepare("adopted")
        self.assertEqual(result["mode"], "adopt")
        self.assertEqual(result["project_id"], "adopted")
        self.assertIn("AGENTS.md", [collision["path"] for collision in result["collisions"]])
        self.assertEqual(result["agent_routing"]["status"], "preserved")
        self.assertEqual(custom_agent.read_text(), "# Existing agent rules\n")
        self.assertEqual(custom_route.read_text(), "# Local routing\n")

    def test_mixed_plans_install_project_local_skills_and_keep_saved_settings(self):
        self.prepare()
        local_config = self.root / ".claude/settings.json"
        local_config.parent.mkdir()
        local_config.write_text('{"operatorOwned":true}\n')
        service_config = self.root / ".project-os/service/config.json"
        service_config.parent.mkdir()
        service_config.write_text('{"schema_version":1,"allow_subscription":false}\n')
        existing_budget_config = service_config.read_bytes()
        selected = ["codex", "claude", "local", "manual"]
        plan_settings.save(self.root, plans=selected, preferred_worker="claude")
        before = (self.root / ".project-os/plan-settings.json").read_bytes()
        result = self.skills(*selected)
        self.assertEqual(result["codex"]["status"], "installed")
        self.assertEqual(result["claude"]["status"], "installed")
        self.assertEqual(result["local"]["status"], "instructions")
        self.assertEqual(result["manual"]["status"], "instructions")
        self.assertTrue((self.root / ".agents/skills/project-orchestrator/SKILL.md").is_file())
        self.assertTrue((self.root / ".claude/skills/project-orchestrator/SKILL.md").is_file())
        self.assertEqual(local_config.read_text(), '{"operatorOwned":true}\n')
        updated = self.skills(*selected)
        self.assertEqual(updated["codex"]["status"], "present")
        self.assertEqual(updated["claude"]["status"], "present")
        self.assertEqual((self.root / ".project-os/plan-settings.json").read_bytes(), before)
        self.assertEqual(service_config.read_bytes(), existing_budget_config)
        self.assertEqual(self.command("resume")["agents"], {})

    def test_selected_skills_preserve_conflicts_and_report_symlink_obstruction(self):
        self.prepare()
        foreign = self.root / ".agents/skills/project-orchestrator"
        foreign.mkdir(parents=True)
        (foreign / "SKILL.md").write_text("# Existing Codex skill\n")
        outside = self.directory / "outside"
        outside.mkdir()
        (self.root / ".claude").symlink_to(outside, target_is_directory=True)
        result = self.skills("codex", "claude")
        self.assertEqual(result["codex"]["status"], "preserved")
        self.assertEqual(result["claude"]["status"], "blocked")
        self.assertEqual((foreign / "SKILL.md").read_text(), "# Existing Codex skill\n")
        self.assertEqual(list(outside.iterdir()), [])

    def test_no_plan_leaves_host_files_absent_and_validates_mixed_none(self):
        self.prepare()
        with self.assertRaisesRegex(onboard_workspace.WorkspaceSetupError, "none alone"):
            self.skills("codex", "none")
        self.assertEqual(self.skills("none")["none"]["status"], "instructions")
        self.assertFalse((self.root / ".agents").exists())
        self.assertFalse((self.root / ".claude").exists())

    def test_setup_routing_and_preserved_preferences_after_extraction_removal(self):
        extraction = self.directory / "Extracted package"
        install_dir = self.directory / "Stable toolkit's install"
        shutil.copytree(self.toolkit, extraction)

        def setup(script, *args):
            result = subprocess.run(
                [sys.executable, "-B", str(script), "--workspace", str(self.root), *args],
                cwd=self.directory, capture_output=True, text=True, check=True,
            )
            return json.loads(result.stdout)

        first = setup(extraction / "setup.py", "--install-dir", str(install_dir), "--plans", "codex,claude",
                      "--preferred-worker", "claude", "--no-launch", "--no-browser")
        self.assertEqual(first["project"]["launcher"], str(install_dir / "project-os"))
        self.assertEqual(first["skills"]["codex"]["status"], "installed")
        self.assertEqual(first["skills"]["claude"]["status"], "installed")
        route_path = self.root / "PROJECT-OS.md"
        route = route_path.read_text()
        self.assertNotIn(str(extraction), route)
        self.assertNotIn("/releases/", route)
        self.assertIn("plans --workspace", route)
        shutil.rmtree(extraction)
        second = setup(install_dir / "setup.py", "--no-launch", "--no-browser")
        self.assertEqual(second["project"]["mode"], "existing")
        self.assertEqual(second["settings"]["plans"], ["codex", "claude"])
        self.assertEqual(second["settings"]["preferred_worker"], "claude")
        self.assertEqual(second["project"]["agent_routing"]["status"], "present")
        self.assertEqual(route_path.read_text(), route)
        shell = route.split("```sh\n", 1)[1].split("```", 1)[0]
        readback = subprocess.run(["/bin/sh", "-ec", shell], cwd=self.directory,
                                  text=True, capture_output=True, check=True)
        self.assertIn('"preferred_worker": "claude"', readback.stdout)

    def test_symlinked_roots_and_state_are_rejected_without_writes(self):
        outside = self.directory / "other"
        outside.mkdir()
        self.root.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(onboard_workspace.WorkspaceSetupError, "root cannot be a symlink"):
            self.prepare()
        self.root.unlink()
        self.root.mkdir()
        (self.root / ".project-os").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(onboard_workspace.WorkspaceSetupError, "obstructed workspace directory"):
            self.prepare()
        self.assertEqual(list(outside.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
