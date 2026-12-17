"""Exercise host hook payloads with synthetic registrations."""

import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from project_os import coordinator_hook, sessions
from project_os.store import Store


class CoordinatorHookTests(unittest.TestCase):
    def setUp(self):
        fixture = TemporaryDirectory()
        self.addCleanup(fixture.cleanup)
        self.base = Path(fixture.name)
        self.root = self.base / "project"
        self.root.mkdir()
        self.cwd = self.root / "src"
        self.cwd.mkdir()
        Store(self.root).transact(lambda _: ("project.created", {"id": "test", "mode": "init"}), creating=True)
        sessions.track_chat(self.root, "claude", "coordinator-01")
        sessions.track_chat(self.root, "codex", "codex-coordinator")
        sessions.handle(self.root, "sessions.adopt", {
            "id": "observed-worker", "provider": "claude-subscription", "reference": "worker-01",
        })
        self.call = {
            "hook_event_name": "PreToolUse",
            "tool_name": "Agent",
            "tool_input": {"description": "Synthetic work", "subagent_type": "worker"},
            "tool_use_id": "fixture-tool-use",
            "session_id": "coordinator-01",
            "cwd": str(self.cwd),
        }

    def test_denies_only_the_coordinator_call(self):
        for tool in ("Agent", "Task"):
            with self.subTest(tool=tool):
                output = coordinator_hook.decide(self.root, "claude", dict(self.call, tool_name=tool))
                self.assertEqual(output, {"hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": coordinator_hook.DENIAL,
                }})

    def test_leaves_other_tools_roles_and_session_scopes_to_host(self):
        sibling = self.base / "project-other"
        sibling.mkdir()
        symlink = self.root / "escape"
        symlink.symlink_to(sibling, target_is_directory=True)
        for change in (
            {"session_id": "worker-01"},
            {"session_id": "coordinator-010"},
            {"session_id": "Coordinator-01"},
            {"session_id": "codex-coordinator"},
            {"session_id": ["coordinator-01"]},
            {"agent_id": "child-agent", "agent_type": "worker"},
            {"agent_id": "child-agent", "agent_type": "coordinator"},
            {"tool_name": "Bash"},
            {"tool_name": "AgentExtra"},
            {"cwd": str(sibling)},
            {"cwd": str(symlink)},
            {"cwd": "src"},
        ):
            with self.subTest(change=change):
                self.assertEqual(coordinator_hook.decide(self.root, "claude", dict(self.call, **change)), {})

    def test_codex_denies_coordinator_and_leaves_distinct_workers_and_identified_children_alone(self):
        sessions.handle(self.root, "sessions.adopt", {
            "id": "codex-worker-pointer", "provider": "codex-subscription", "reference": "codex-worker",
        })
        for tool in ("spawn_agent", "Agent"):
            with self.subTest(tool=tool):
                call = dict(self.call, session_id="codex-coordinator", tool_name=tool)
                output = coordinator_hook.decide(self.root, "codex", call)
                self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")
                for other in ("codex-worker", "codex-coordinator-2", "coordinator-01"):
                    self.assertEqual(coordinator_hook.decide(
                        self.root, "codex", dict(call, session_id=other)), {})
                self.assertEqual(coordinator_hook.decide(
                    self.root, "codex", dict(call, agent_id="identified-child")), {})

    def test_parent_registration_does_not_apply_in_nested_orbit_workspace(self):
        child = self.cwd / "nested"
        child.mkdir()
        Store(child).transact(lambda _: ("project.created", {"id": "nested", "mode": "init"}), creating=True)
        self.assertEqual(coordinator_hook.decide(self.root, "claude", dict(self.call, cwd=str(child))), {})
        sessions.track_chat(child, "claude", self.call["session_id"])
        output = coordinator_hook.decide(child, "claude", dict(self.call, cwd=str(child)))
        self.assertEqual(output["hookSpecificOutput"]["permissionDecision"], "deny")

    def test_registered_coordinators_receive_resume_and_compact_context(self):
        for provider, reference in (("codex", "codex-coordinator"), ("claude", "coordinator-01")):
            for source in ("compact", "resume", "startup", "fork"):
                with self.subTest(provider=provider, source=source):
                    event = {
                        "hook_event_name": "SessionStart", "source": source,
                        "session_id": reference, "cwd": str(self.root),
                    }
                    expected = {"hookSpecificOutput": {
                        "hookEventName": "SessionStart", "additionalContext": coordinator_hook.REMINDER,
                    }} if source in ("compact", "resume") else {}
                    self.assertEqual(coordinator_hook.decide(self.root, provider, event), expected)
                    self.assertEqual(coordinator_hook.decide(
                        self.root, provider, dict(event, session_id="worker-01")), {})

    def test_exact_orchestrator_role_required(self):
        for folder in sessions._base(self.root).iterdir():
            if not folder.is_dir():
                continue
            row = sessions._load(folder)
            if row["reference"] == self.call["session_id"]:
                sessions._save(folder, dict(row, session_type="orchestrator-backup"))
        self.assertEqual(coordinator_hook.decide(self.root, "claude", self.call), {})

    def test_module_reads_and_writes_host_json(self):
        command = [
            sys.executable, "-B", "-m", "project_os.coordinator_hook",
            "--root", str(self.root), "--provider", "claude",
        ]
        for data, decision in ((json.dumps(self.call), "deny"), ("invalid JSON", None)):
            with self.subTest(decision=decision):
                result = subprocess.run(command, input=data, capture_output=True, check=True, text=True)
                output = json.loads(result.stdout)
                self.assertEqual(output.get("hookSpecificOutput", {}).get("permissionDecision"), decision)
                self.assertEqual(result.stderr, "")

    @unittest.skipUnless(os.name == "posix", "POSIX hook commands")
    def test_setup_preserves_settings_and_generated_commands_run_from_the_host_cwd(self):
        project = self.base / "project with 'quotes' and $dollars"
        project.mkdir()
        Store(project).transact(lambda _: ("project.created", {"id": "quoted", "mode": "init"}), creating=True)
        owner_group = {"matcher": "Bash", "hooks": [{"type": "command", "command": "owner-hook"}]}
        owner_settings = {"env": {"OWNER_VALUE": "synthetic-owner-secret"}, "hooks": {"PreToolUse": [owner_group]}}
        for provider, tool in (("codex", "spawn_agent"), ("claude", "Agent")):
            with self.subTest(provider=provider):
                sessions.track_chat(project, provider, "coordinator-01")
                path = project / coordinator_hook.SETTINGS[provider]
                self.assertEqual(coordinator_hook.setup(project, provider)["status"], "preview")
                self.assertFalse(path.parent.exists())
                path.parent.mkdir()
                path.write_text(json.dumps(owner_settings), encoding="utf-8")
                path.chmod(0o640)
                original = path.read_bytes()
                preview = coordinator_hook.setup(project, provider)
                self.assertEqual(path.read_bytes(), original)
                self.assertNotIn("synthetic-owner-secret", json.dumps(preview))
                applied = coordinator_hook.setup(project, provider, apply=True)
                self.assertEqual(applied["additions"], preview["additions"])
                merged = json.loads(path.read_bytes())
                self.assertEqual(merged["env"], owner_settings["env"])
                self.assertEqual(merged["hooks"]["PreToolUse"][0], owner_group)
                self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o640)
                before = path.stat().st_ino
                self.assertEqual(coordinator_hook.setup(project, provider, apply=True)["status"], "configured")
                self.assertEqual(path.stat().st_ino, before)

                for event, inputs, field in (
                    ("PreToolUse", {"tool_name": tool}, "permissionDecision"),
                    ("SessionStart", {"source": "compact"}, "additionalContext"),
                ):
                    group = applied["additions"][event][0]
                    payload = dict(self.call, hook_event_name=event, cwd=str(project))
                    payload.update(inputs)
                    result = subprocess.run(group["hooks"][0]["command"], shell=True, cwd=project,
                                            input=json.dumps(payload), capture_output=True, text=True, check=True)
                    self.assertIn(field, json.loads(result.stdout)["hookSpecificOutput"])

    @unittest.skipUnless(os.name == "posix", "POSIX hook commands")
    def test_setup_refuses_ambiguous_and_linked_settings(self):
        path = self.root / coordinator_hook.SETTINGS["codex"]
        path.parent.mkdir()
        for contents in (b"not JSON", b'{"hooks": []}', b'{"hooks": {}, "hooks": {}}',
                         b'{"hooks": {"SessionStart": [42]}}'):
            with self.subTest(contents=contents):
                path.write_bytes(contents)
                with self.assertRaises(ValueError):
                    coordinator_hook.setup(self.root, "codex", apply=True)
                self.assertEqual(path.read_bytes(), contents)
        path.unlink()
        target = self.base / "owner-settings.json"
        target.write_text("{}", encoding="utf-8")
        path.symlink_to(target)
        with self.assertRaises(ValueError):
            coordinator_hook.setup(self.root, "codex", apply=True)
        self.assertEqual(target.read_text(), "{}")

    @unittest.skipUnless(os.name == "posix", "POSIX hook commands")
    def test_setup_cli_leaves_prior_orbit_definition_for_manual_review(self):
        command = [sys.executable, "-B", "-m", "project_os.coordinator_hook", "setup",
                   "--root", str(self.root), "--provider", "claude"]
        preview = subprocess.run(command, check=True, capture_output=True, text=True)
        path = Path(json.loads(preview.stdout)["path"])
        self.assertFalse(path.exists())
        path.parent.mkdir()
        old = {"hooks": {"PreToolUse": [{"matcher": "Agent", "hooks": [
            {"type": "command", "command": "/old/python -m project_os.coordinator_hook"}
        ]}]}}
        original = json.dumps(old)
        path.write_text(original, encoding="utf-8")
        review = json.loads(subprocess.run(command, check=True, capture_output=True, text=True).stdout)
        self.assertEqual(review["status"], "review-required")
        self.assertIn("PreToolUse", review["proposed_replacements"])
        self.assertNotIn("/old/python", json.dumps(review))
        result = subprocess.run([*command, "--apply"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 1)
        self.assertIn("already exists for PreToolUse", result.stderr)
        self.assertEqual(path.read_text(encoding="utf-8"), original)


if __name__ == "__main__":
    unittest.main()
