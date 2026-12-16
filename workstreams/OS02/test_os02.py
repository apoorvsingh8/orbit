"""Isolated scaffold and skill-install integration checks."""

import importlib.util
import json
import os
import selectors
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from time import monotonic
import unittest
from unittest.mock import patch

import install_skill


HERE = Path(__file__).resolve().parent
SKILL = HERE / "project-orchestrator"
SPEC = importlib.util.spec_from_file_location("scaffold", SKILL / "scaffold.py")
scaffold = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scaffold)
RUNTIME_SPEC = importlib.util.spec_from_file_location("orbit_skill_runtime", SKILL / "runtime.py")
runtime = importlib.util.module_from_spec(RUNTIME_SPEC)
RUNTIME_SPEC.loader.exec_module(runtime)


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

    def test_runtime_ignores_unrelated_orbit_on_path_and_honors_explicit_launcher(self):
        cases = (
            ({}, {"orbit": "/tools/orbit", "project-os": "/tools/project-os"}, "/tools/project-os"),
            ({}, {"orbit": "/tools/orbit"}, None),
            ({"PROJECT_OS_CLI": "/trusted/orbit"},
             {"orbit": "/tools/orbit", "/trusted/orbit": "/trusted/orbit"}, "/trusted/orbit"),
        )
        for environment, tools, expected in cases:
            with self.subTest(expected=expected), patch.dict(os.environ, environment, clear=True), \
                    patch.object(sys, "argv", ["runtime.py", "--version"]), patch.object(sys, "platform", "linux"), \
                    patch.object(shutil, "which", side_effect=tools.get) as lookup, \
                    patch.object(os, "execv", side_effect=SystemExit(0)) as launch:
                lookup_name = environment.get("PROJECT_OS_CLI", "project-os")
                if expected is None:
                    with patch.object(sys, "stderr"):
                        self.assertEqual(runtime.main(), 1)
                    launch.assert_not_called()
                else:
                    with self.assertRaises(SystemExit):
                        runtime.main()
                    launch.assert_called_once_with(expected, [expected, "--version"])
                lookup.assert_called_once_with(lookup_name)

    def test_runtime_uses_the_windows_python_launcher_beside_packaged_alias(self):
        self.root.mkdir()
        legacy = self.root / "project-os"
        primary = self.root / "orbit"
        for launcher in (legacy, primary):
            launcher.write_bytes(b"Fixture launcher\n")
        for explicit, resolved, launcher in ((None, legacy.with_suffix(".cmd"), legacy),
                                             (str(primary), None, primary)):
            with self.subTest(explicit=explicit), patch.dict(os.environ, clear=True), \
                    patch.object(sys, "platform", "win32"), patch.object(sys, "argv", ["runtime.py", "--version"]), \
                    patch.object(shutil, "which", return_value=str(resolved) if resolved else None), \
                    patch.object(os, "execv", side_effect=SystemExit(0)) as launch:
                if explicit:
                    os.environ["PROJECT_OS_CLI"] = explicit
                with self.assertRaises(SystemExit):
                    runtime.main()
                launch.assert_called_once_with(sys.executable, [sys.executable, "-B", str(launcher.resolve()), "--version"])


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

    def test_claude_project_preview_adopt_and_repeat_install(self):
        self.put("AGENTS.md", "# Existing project rules\n")
        self.put("CLAUDE.md", "# Existing Claude instructions\n")
        self.put(".claude/settings.json", '{"unrelated":true}\n')
        self.put(".claude/skills/other/SKILL.md", "# Other skill\n")
        core = subprocess.run(
            [sys.executable, "-B", str(HERE.parents[1] / "project-os"), "--root", str(self.root),
             "adopt", "claude-demo", "--scaffold"],
            cwd=self.root, capture_output=True, text=True,
        )
        self.assertEqual(core.returncode, 0, core.stderr)
        preview = self.cli(HERE / "install_skill.py", "--claude-project", self.root, "--dry-run")
        self.assertEqual(preview.returncode, 0, preview.stderr)
        proposed = json.loads(preview.stdout)
        self.assertEqual(proposed["preserved"], ["CLAUDE.md"])
        self.assertEqual(len(proposed["planned"]), 2)
        self.assertFalse((self.root / install_skill.CLAUDE_SKILL).exists())

        install = self.cli(HERE / "install_skill.py", "--claude-project", self.root)
        self.assertEqual(install.returncode, 0, install.stderr)
        self.assertEqual(json.loads(install.stdout)["created"], proposed["planned"])
        self.assertEqual((self.root / "CLAUDE.md").read_text(), "# Existing Claude instructions\n")
        self.assertEqual((self.root / ".claude/settings.json").read_text(), '{"unrelated":true}\n')
        self.assertEqual((self.root / ".claude/skills/other/SKILL.md").read_text(), "# Other skill\n")
        self.assertEqual((self.root / "AGENTS.md").read_text(), "# Existing project rules\n")
        self.assertEqual(install_skill.install_claude_project(self.root)["created"], [])

    def test_claude_project_fresh_install_and_foreign_skill(self):
        self.root.mkdir()
        report = install_skill.install_claude_project(self.root)
        self.assertEqual(report["created"], list(install_skill.CLAUDE_FILES))
        entry = self.root / install_skill.CLAUDE_SKILL / "SKILL.md"
        playbook = entry.with_name("PLAYBOOK.md")
        self.assertIn("name: project-orchestrator", entry.read_text())
        self.assertIn("PLAYBOOK.md", entry.read_text())
        self.assertIn("claude-subscription", playbook.read_text())
        entry.write_text("# An existing skill\n")
        playbook.unlink()
        report = install_skill.install_claude_project(self.root)
        self.assertEqual(report["preserved"], [f"{install_skill.CLAUDE_SKILL}/SKILL.md"])
        self.assertEqual(report["skipped"], [f"{install_skill.CLAUDE_SKILL}/PLAYBOOK.md"])
        self.assertFalse(playbook.exists())
        self.assertEqual(entry.read_text(), "# An existing skill\n")

    def test_claude_upgrade_preserves_edited_skill_resources_and_project_files(self):
        self.put("CLAUDE.md", "# Team rules\n")
        self.put(".claude/settings.json", '{"unrelated":true}\n')
        self.put(f"{install_skill.CLAUDE_SKILL}/SKILL.md", "# Shipped 1.8 entry\n")
        self.put(f"{install_skill.CLAUDE_SKILL}/PLAYBOOK.md", "# Locally edited playbook\n")
        entry, playbook, instructions = install_skill.CLAUDE_FILES
        before = {path: (self.root / path).read_bytes()
                  for path in (entry, playbook, instructions, ".claude/settings.json")}
        legacy = install_skill._digest(before[entry])
        with patch.dict(install_skill.CLAUDE_V18, {entry: legacy}):
            preview = install_skill.install_claude_project(self.root, dry_run=True, upgrade=True)
            self.assertEqual(preview["planned"], [entry])
            self.assertFalse((self.root / install_skill.CLAUDE_LEDGER).exists())
            self.assertEqual({path: (self.root / path).read_bytes() for path in before}, before)
            upgraded = install_skill.install_claude_project(self.root, upgrade=True)
        self.assertEqual(upgraded["updated"], [entry])
        self.assertEqual(set(upgraded["preserved"]), {playbook, instructions})
        self.assertEqual((self.root / entry).read_bytes(), (install_skill.CHECKOUT / entry).read_bytes())
        self.assertEqual((self.root / playbook).read_bytes(), before[playbook])
        self.assertEqual((self.root / instructions).read_bytes(), before[instructions])
        self.assertEqual((self.root / ".claude/settings.json").read_bytes(), before[".claude/settings.json"])
        self.assertEqual(install_skill.install_claude_project(self.root, upgrade=True)["updated"], [])

    def test_claude_project_rejects_symlinks_and_case_collisions_before_writing(self):
        self.root.mkdir()
        outside = self.root.parent / "external-claude"
        outside.mkdir()
        folder = self.root / ".claude"
        folder.symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "obstructed"):
            install_skill.install_claude_project(self.root)
        self.assertFalse((self.root / "CLAUDE.md").exists())
        self.assertEqual(list(outside.iterdir()), [])
        folder.unlink()
        self.put("claude.md", "# Different spelling\n")
        with self.assertRaisesRegex(ValueError, "case collision"):
            install_skill.install_claude_project(self.root)
        self.assertFalse(folder.exists())

    def test_claude_install_refuses_user_settings_directories(self):
        home = self.root
        home.mkdir()
        config = home / ".claude"
        config.mkdir()
        with patch.object(Path, "home", return_value=home):
            for target in (home, config):
                with self.assertRaisesRegex(ValueError, "outside user-wide"):
                    install_skill.install_claude_project(target)
        self.assertEqual(list(config.iterdir()), [])
        self.assertFalse((home / "CLAUDE.md").exists())

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_CODEX_DISCOVERY") == "1",
                         "installed Codex discovery test is opt-in")
    def test_codex_app_server_discovers_and_enables_the_project_local_skill(self):
        cli = shutil.which("codex")
        self.assertIsNotNone(cli, "Codex is not on PATH")
        parent = self.root / ".agents" / "skills"
        parent.mkdir(parents=True)
        install_skill.install_skill(parent)
        config = self.root.parent / "codex-config"
        config.mkdir()
        process = subprocess.Popen(
            [cli, "app-server", "--listen", "stdio://", "-c", "analytics.enabled=false"],
            cwd=self.root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "CODEX_HOME": str(config)},
        )
        buffered = bytearray()

        def send(payload):
            process.stdin.write(json.dumps(payload).encode("utf-8") + b"\n")
            process.stdin.flush()

        with selectors.DefaultSelector() as ready:
            ready.register(process.stdout, selectors.EVENT_READ)

            def response(identity):
                deadline = monotonic() + 8
                while monotonic() < deadline:
                    while b"\n" in buffered:
                        line, _, remainder = buffered.partition(b"\n")
                        buffered[:] = remainder
                        row = json.loads(line)
                        if row.get("id") == identity:
                            self.assertIn("result", row, "Local inventory request failed")
                            return row["result"]
                    if ready.select(max(0, deadline - monotonic())):
                        content = os.read(process.stdout.fileno(), 65536)
                        if not content:
                            break
                        buffered.extend(content)
                self.fail("Timed out waiting for local Codex inventory")

            try:
                send({"id": 1, "method": "initialize", "params": {
                    "clientInfo": {"name": "orbit-discovery-fixture", "version": "1"}}})
                response(1)
                send({"method": "initialized", "params": {}})
                send({"id": 2, "method": "skills/list", "params": {"cwds": [str(self.root)], "forceReload": True}})
                result = response(2)
            finally:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate(timeout=5)
        scope, = result["data"]
        self.assertEqual(Path(scope["cwd"]).resolve(), self.root.resolve())
        entry = (parent / "project-orchestrator" / "SKILL.md").resolve()
        local = [item for item in scope["skills"] if item.get("name") == "project-orchestrator"
                 and item.get("path") and Path(item["path"]).resolve() == entry]
        self.assertTrue(local and local[0]["enabled"], "The project-local skill is not in the enabled inventory")

    @unittest.skipUnless(os.environ.get("PROJECT_OS_TEST_CLAUDE_DISCOVERY") == "1",
                         "installed Claude Code discovery test is opt-in")
    def test_claude_cli_discovers_local_skill_without_inference(self):
        cli = shutil.which("claude")
        self.assertIsNotNone(cli, "Claude Code is not on PATH")
        self.root.mkdir()
        config = self.root.parent / "claude-config"
        config.mkdir()
        install_skill.install_claude_project(self.root)
        request = {"type": "control_request", "request_id": "local-skill-discovery",
                   "request": {"subtype": "initialize", "hooks": {}}}
        result = subprocess.run(
            [cli, "--bare", "--print", "--verbose", "--input-format", "stream-json",
             "--output-format", "stream-json", "--no-session-persistence",
             "--setting-sources", "project", "--tools", "", "--strict-mcp-config",
             "--mcp-config", '{"mcpServers":{}}', "--add-dir", str(self.root)],
            cwd=self.root, text=True, input=json.dumps(request) + "\n", capture_output=True, timeout=15,
            env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                 "CLAUDE_CONFIG_DIR": str(config), "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                 "DISABLE_AUTOUPDATER": "1"},
        )
        self.assertEqual(result.returncode, 0, "Claude Code initialization-only request failed")
        commands = []
        for line in result.stdout.splitlines():
            try:
                response = json.loads(line).get("response", {})
            except (AttributeError, ValueError):
                continue
            if response.get("request_id") == request["request_id"]:
                commands = response.get("response", {}).get("commands", [])
        self.assertTrue(any(isinstance(command, dict) and command.get("name") == "project-orchestrator"
                            for command in commands), "project-orchestrator not in the command inventory")


if __name__ == "__main__":
    unittest.main()
