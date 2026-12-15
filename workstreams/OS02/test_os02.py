"""Isolated scaffold and skill-install integration checks."""

import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import install_skill


HERE = Path(__file__).resolve().parent
SKILL = HERE / "project-orchestrator"
SPEC = importlib.util.spec_from_file_location("scaffold", SKILL / "scaffold.py")
scaffold = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scaffold)


class IsolatedProject(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix=".os02-test-", dir=HERE)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "workspace"

    def put(self, path, content):
        destination = self.root / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")

    def cli(self, script, *args, **options):
        return subprocess.run([sys.executable, "-I", "-B", str(script), *map(str, args)],
                              cwd=self.root, capture_output=True, text=True, **options)

    def test_init_and_repeated_setup(self):
        preview = scaffold.init_workspace(self.root, dry_run=True)
        self.assertFalse(self.root.exists())
        first = scaffold.init_workspace(self.root)
        self.assertEqual(first["created"], preview["planned"])
        for operation in (scaffold.init_workspace, scaffold.adopt_workspace):
            second = operation(self.root)
            self.assertTrue(second["ok"])
            self.assertEqual(second["created"], [])
            self.assertEqual(second["unchanged"], first["created"])

    def test_adopt_preserves_collision_and_other_files(self):
        self.put("AGENTS.md", "# Existing instructions\n")
        self.put("src/code.py", "# Preserve me\n")
        before = (self.root / "AGENTS.md").stat()
        self.assertFalse(scaffold.init_workspace(self.root)["ok"])
        self.assertFalse((self.root / "CONTEXT.md").exists())
        preview = scaffold.adopt_workspace(self.root, dry_run=True)
        self.assertTrue(preview["ok"])
        self.assertFalse((self.root / "CONTEXT.md").exists())
        report = scaffold.adopt_workspace(self.root)
        self.assertEqual(report["created"], preview["planned"])
        self.assertEqual([item["path"] for item in report["collisions"]], ["AGENTS.md"])
        self.assertEqual((self.root / "AGENTS.md").stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual((self.root / "AGENTS.md").read_text(), "# Existing instructions\n")
        self.assertEqual((self.root / "src/code.py").read_text(), "# Preserve me\n")
        self.assertFalse(scaffold.walk_workspace(self.root)["ok"])
        self.put("AGENTS.md", "# Existing instructions\n\n[Project stages](CONTEXT.md)\n")
        self.assertTrue(scaffold.walk_workspace(self.root)["ok"])

    def test_adopt_preflight_blocks_case_symlink_and_directory_obstructions(self):
        self.root.mkdir()
        external = self.root.parent / "other"
        external.mkdir()
        (self.root / "_shared").symlink_to(external, target_is_directory=True)
        self.put("agents.md", "# Different spelling\n")
        (self.root / "CONTEXT.md").mkdir()
        report = scaffold.adopt_workspace(self.root)
        self.assertFalse(report["ok"])
        self.assertEqual(report["created"], [])
        self.assertTrue({"AGENTS.md", "CONTEXT.md", "_shared/checks.md"} <=
                        {item["path"] for item in report["collisions"]})
        self.assertEqual(list(external.iterdir()), [])

    def test_walk_follows_order_and_holds_failed_or_missing_checks(self):
        scaffold.init_workspace(self.root)
        initial = scaffold.walk_workspace(self.root)
        self.assertTrue(initial["ok"])
        self.assertEqual(initial["next_stage"], "01_frame")
        self.assertEqual(initial["stages"][0]["status"], "waiting_for_inputs")
        self.put("stages/01_frame/brief.md", "# Brief\n")
        self.assertEqual(scaffold.walk_workspace(self.root)["stages"][0]["status"], "waiting_for_output")
        self.put("stages/01_frame/output/plan.md", "# Plan\n")
        self.assertEqual(scaffold.walk_workspace(self.root)["stages"][0]["status"], "waiting_for_check")
        self.put("stages/01_frame/output/check.md", "fail: confirm scope\n")
        self.put("stages/02_deliver/output/delivery.md", "# Delivery\n")
        self.put("stages/02_deliver/output/check.md", "pass\n")
        held = scaffold.walk_workspace(self.root)
        self.assertEqual([stage["status"] for stage in held["stages"]],
                         ["failed", "blocked_by_prior_stage", "blocked_by_prior_stage"])
        self.put("stages/01_frame/output/check.md", "pass\n")
        self.assertEqual(scaffold.walk_workspace(self.root)["next_stage"], "03_verify")
        self.put("stages/03_verify/output/handoff.md", "# Handoff\n")
        self.put("stages/03_verify/output/check.md", "pass\n")
        self.assertIsNone(scaffold.walk_workspace(self.root)["next_stage"])

    def test_invalid_manifest_and_broken_contract_paths(self):
        scaffold.init_workspace(self.root)
        path = self.root / "stages/01_frame/CONTEXT.md"
        path.write_text(path.read_text().replace("`brief.md`", "`other.md`"))
        self.assertFalse(scaffold.walk_workspace(self.root)["ok"])
        self.put("_shared/stages.yaml", '{"schema_version":1,"stages":[{"id":"../evil"}]}')
        self.assertIn("invalid stage ID", scaffold.walk_workspace(self.root)["errors"][0])

    def test_install_upgrade_and_cold_start_from_outside_checkout_root(self):
        self.root.mkdir()
        skills = self.root.parent / "skills"
        skills.mkdir()
        unrelated = skills / "other"
        unrelated.mkdir()
        (unrelated / "SKILL.md").write_text("unrelated")
        install_skill.install_skill(skills)
        installed = skills / "project-orchestrator"
        self.assertIn("name: project-orchestrator", (installed / "SKILL.md").read_text())
        self.assertEqual(self.cli(installed / "scaffold.py", "init", self.root).returncode, 0)
        walk = self.cli(installed / "scaffold.py", "walk", self.root)
        self.assertEqual(walk.returncode, 0, walk.stderr)
        self.assertEqual(json.loads(walk.stdout)["next_stage"], "01_frame")
        with self.assertRaises(ValueError):
            install_skill.install_skill(skills)

        source = self.root.parent / "candidate"
        shutil.copytree(SKILL, source)
        current_skill = (installed / "SKILL.md").read_text()
        local_edit = current_skill + "\nLocal instruction.\n"
        (installed / "SKILL.md").write_text(local_edit)
        (source / "SKILL.md").write_text(current_skill + "\nUpstream instruction.\n")
        (source / "SCAFFOLD.md").write_text("updated")
        (source / "NEW.md").write_text("new")
        with patch.object(install_skill, "SOURCE", source):
            report = install_skill.install_skill(skills, upgrade=True)
            replay = install_skill.install_skill(skills, upgrade=True)
        self.assertEqual(report["preserved"], ["SKILL.md"])
        self.assertEqual(report["updated"], ["SCAFFOLD.md"])
        self.assertEqual(report["created"], ["NEW.md"])
        self.assertEqual(replay["updated"], [])
        self.assertEqual((installed / "SKILL.md").read_text(), local_edit)
        self.assertEqual((unrelated / "SKILL.md").read_text(), "unrelated")

        checkout = self.root.parent / "checkout"
        package = checkout / "project_os"
        package.mkdir(parents=True)
        (package / "__main__.py").write_text("import os, sys\nprint(os.getcwd(), *sys.argv[1:])\n")
        environment = os.environ.copy()
        environment.pop("PROJECT_OS_CLI", None)
        environment["PROJECT_OS_ROOT"] = str(checkout)
        launched = self.cli(installed / "runtime.py", "--version", env=environment)
        self.assertEqual(launched.returncode, 0, launched.stderr)
        self.assertEqual(launched.stdout.strip(), f"{self.root.resolve()} --version")


    def test_service_skill_upgrade_preserves_edited_entry(self):
        skills = self.root.parent / "skills"
        skills.mkdir()
        old_source = self.root.parent / "old-skill"
        shutil.copytree(SKILL, old_source)
        for filename in ("monitor_service.py", "references/monitor-service.md"):
            (old_source / filename).unlink()
        old_entry = (old_source / "SKILL.md").read_text().split("\nFor an authorized v0.2")[0]
        (old_source / "SKILL.md").write_text(old_entry)
        with patch.object(install_skill, "SOURCE", old_source):
            install_skill.install_skill(skills)
        installed = skills / "project-orchestrator"
        local = old_entry + "\nLocal operator instructions.\n"
        (installed / "SKILL.md").write_text(local)

        upgrade = install_skill.install_skill(skills, upgrade=True)
        self.assertIn("SKILL.md", upgrade["preserved"])
        self.assertEqual((installed / "SKILL.md").read_text(), local)
        self.assertIn("monitor_service.py", upgrade["created"])
        self.assertIn("references/monitor-service.md", upgrade["created"])
        self.assertTrue((installed / "references/monitor-service.md").is_file())


if __name__ == "__main__":
    unittest.main()
