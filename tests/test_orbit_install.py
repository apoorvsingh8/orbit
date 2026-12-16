"""Acceptance of the Orbit launchers, actual Project OS upgrade and packaged skills."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from zipfile import ZipFile

from project_os import __version__
from test_candidate import CandidateFixture


ENABLED = os.environ.get("PROJECT_OS_ORBIT_ACCEPT") == "1"
BASELINE_SHA = "7ce4744b3bb8633b8cb4fbb2accc2449f6fb1f0c5e47534a2b7a3a12a53cdda1"
FULL_NAME = "Orbit by Keel Labs"
MARKER = {"schema_version": 1, "toolkit": "project-os"}


@unittest.skipUnless(ENABLED, "set PROJECT_OS_ORBIT_ACCEPT=1 to test the Orbit distribution")
class OrbitInstallation(CandidateFixture):
    def setup_with(self, launcher, *args):
        return self.json_cli(launcher, "--workspace", self.workspace, "--install-dir", self.install,
                             "--no-launch", "--no-browser", *args)

    def public_state(self, launcher):
        return self.json_cli(self.install / launcher, "--root", self.workspace, "resume")

    def verify_launchers(self):
        for label in ("orbit", "project-os"):
            executable = self.install / label
            self.assertTrue(executable.is_file())
            self.assertTrue(os.access(executable, os.X_OK))
        help_result = self.invoke(self.install / "orbit", "--help")
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertRegex(help_result.stdout, r"^usage: orbit\s")
        python = self.bin / "python3"
        if not python.exists():
            python.symlink_to(sys.executable)
        version = subprocess.run([self.install / "orbit", "--version"], env=self.env, cwd=self.base,
                                 capture_output=True, text=True, timeout=10)
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertEqual(version.stdout, self.invoke(self.install / "project-os", "--version").stdout)
        self.assertEqual(version.stdout.strip(), __version__)
        self.assertEqual(self.public_state("orbit"), self.public_state("project-os"))

    def test_clean_install_uses_primary_cli_and_brands_new_skills(self):
        result = self.setup_with(self.extraction / "setup.py", "--project-id", "candidate", "--plans", "codex,claude")
        self.verify_launchers()
        self.assertEqual(result["project"]["launcher"], str(self.install / "orbit"))
        self.assertEqual(json.loads((self.install / "installation.json").read_text()), MARKER)
        routing = self.workspace / "PROJECT-OS.md"
        self.assertIn("Orbit", routing.read_text(encoding="utf-8"))
        self.assertNotIn("Project OS", routing.read_text(encoding="utf-8"))
        self.assertFalse((self.workspace / "ORBIT.md").exists())
        for relative, provider in ((".agents/skills/project-orchestrator", "codex"),
                                   (".claude/skills/project-orchestrator", "claude")):
            self.assertEqual(result["skills"][provider]["status"], "installed")
            installed = self.workspace / relative / "SKILL.md"
            skill = installed.read_text(encoding="utf-8")
            self.assertIn("Orbit", skill)
            self.assertIn("name: project-orchestrator", skill)
            self.assertNotIn("Project OS", skill)
        self.assert_no_worker()

    def test_project_local_skill_honors_explicit_cli_and_ignores_unrelated_orbit(self):
        self.setup_with(self.extraction / "setup.py", "--project-id", "candidate", "--plans", "codex")
        self.verify_launchers()
        bridge = self.workspace / ".agents/skills/project-orchestrator/runtime.py"
        marker = self.base / "unexpected-program"
        unrelated = self.bin / "orbit"
        unrelated.write_text("#!/bin/sh\n: > " + shlex.quote(str(marker)) + "\nexit 93\n", encoding="ascii")
        unrelated.chmod(0o700)
        argv = [sys.executable, "-I", "-B", str(bridge), "--root", str(self.workspace), "resume"]
        implicit = subprocess.run(argv, env=self.env, cwd=self.base, capture_output=True, text=True, timeout=15)
        self.assertFalse(marker.exists(), "Skill tried to execute an arbitrary executable named orbit")
        if implicit.returncode == 0:
            self.assertEqual(json.loads(implicit.stdout)["project"]["id"], "candidate")
        explicit = subprocess.run(argv, env={**self.env, "PROJECT_OS_CLI": str(self.install / "orbit")},
                                   cwd=self.base, capture_output=True, text=True, timeout=15)
        self.assertEqual(explicit.returncode, 0, explicit.stderr)
        self.assertEqual(json.loads(explicit.stdout), self.public_state("orbit"))
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_ORBIT_BASELINE_ZIP"),
                         "provide the independently pinned v1.8 Project OS archive")
    def test_existing_project_os_install_upgrades_in_place_and_rollback_preserves_tasks(self):
        archive = Path(os.environ["PROJECT_OS_ORBIT_BASELINE_ZIP"]).resolve(strict=True)
        self.assertEqual(sha256(archive.read_bytes()).hexdigest(), BASELINE_SHA)
        baseline = self.base / "Original Project OS ZIP"
        baseline.mkdir()
        with ZipFile(archive) as package:
            # Extraction is permitted only after pinning the entire known legacy archive.
            self.assertIsNone(package.testzip())
            package.extractall(baseline)
        legacy = self.setup_with(baseline / "setup.py", "--project-id", "candidate", "--plans", "codex")
        old_release = legacy["release"]
        self.assertFalse((self.install / "orbit").exists())
        self.cli("task", "add", "existing-task", "Keep this synthetic v1.8 task",
                 "--capability", "review", "--scope", "reports")
        self.cli("agent", "register", "existing-worker", "--capability", "review", "--scope", "reports")
        claim = self.cli("assign", "existing-task", "existing-worker")["claim"]
        self.cli("command", body=json.dumps({"action": "orchestrator.plan", "request_id": "existing-request",
                 "payload": {"id": "existing-goal", "goal": "Keep this synthetic v1.8 conversation",
                             "repository_id": "root"}}))
        routing = self.workspace / "PROJECT-OS.md"
        routing.write_bytes(routing.read_bytes() + b"\nExisting operator notes must survive.\n")
        skill = self.workspace / ".agents/skills/project-orchestrator/SKILL.md"
        skill.write_bytes(skill.read_bytes() + b"\nExisting operator guidance must survive.\n")
        preserved = {routing: routing.read_bytes(), skill: skill.read_bytes(),
                     self.install / "installation.json": (self.install / "installation.json").read_bytes()}
        events_dir = self.workspace / ".project-os/events"
        originals = {item.name: item.read_bytes() for item in events_dir.glob("*.json")}
        old_conversation = self.workspace / ".project-os/orchestrator/existing-goal.json"
        preserved[old_conversation] = old_conversation.read_bytes()

        setup = self.extraction / "setup.py"
        orbit_archive = Path(os.environ.get("PROJECT_OS_CANDIDATE_ZIP", self.base / "candidate.zip"))
        pin = sha256(orbit_archive.read_bytes()).hexdigest()
        upgrade_args = ("installation", "update", "--install-dir", self.install, "--archive", orbit_archive)
        self.assertEqual(self.setup_with(setup)["release"], old_release, "Regular setup must not select a new release")
        bad_checksum = self.invoke(setup, *upgrade_args, "--sha256", "0" * 64)
        self.assertNotEqual(bad_checksum.returncode, 0)
        self.assertEqual((self.install / "current").read_text().strip(), old_release)
        conflicting = self.install / "orbit"
        unrelated = b"Unrelated file owned by this test fixture.\n"
        conflicting.write_bytes(unrelated)
        rejected = self.invoke(setup, *upgrade_args, "--sha256", pin)
        self.assertNotEqual(rejected.returncode, 0)
        self.assertEqual(conflicting.read_bytes(), unrelated)
        self.assertEqual((self.install / "current").read_text().strip(), old_release)
        conflicting.unlink()
        upgraded = self.json_cli(setup, *upgrade_args, "--sha256", pin)
        orbit_release = upgraded["release"]
        self.assertNotEqual(orbit_release, old_release)
        reopened = self.setup_with(setup)
        self.assertEqual(reopened["project"]["mode"], "existing")
        self.assertEqual(reopened["project"]["project_id"], "candidate")
        self.verify_launchers()
        state = self.public_state("orbit")
        task = state["tasks"]["existing-task"]
        self.assertEqual(task["assignment"]["claim"], claim)
        self.assertEqual(task["assignment"]["agent"], "existing-worker")
        self.assertEqual(state["agents"]["existing-worker"]["scopes"], ["reports"])
        denied = self.invoke(self.install / "orbit", "--root", self.workspace,
                             "heartbeat", "existing-task", "--claim", "bad-claim")
        self.assertNotEqual(denied.returncode, 0)
        self.assertEqual(self.setup_with(setup)["release"], orbit_release)
        self.assertEqual({item.name for item in self.install.glob("releases/*")}, {old_release, orbit_release})
        self.assertFalse((self.workspace / ".orbit").exists())
        self.assertFalse((self.workspace / "ORBIT.md").exists())
        self.assertFalse((self.install.parent / "orbit").exists())

        settings = self.install / "setup.py"
        verified = self.json_cli(settings, "installation", "verify")
        self.assertEqual(verified["release"], orbit_release)
        rollback = self.json_cli(settings, "installation", "rollback", "--release", old_release)
        self.assertEqual(rollback["release"], old_release)
        self.assertIn("existing-task", self.public_state("project-os")["tasks"])
        self.assertEqual(self.setup_with(setup)["release"], old_release)
        self.assertEqual(self.json_cli(setup, *upgrade_args, "--sha256", pin)["release"], orbit_release)
        self.verify_launchers()

        self.assertEqual({item.name: item.read_bytes() for item in events_dir.glob("*.json")}, originals)
        for item, initial in preserved.items():
            self.assertEqual(item.read_bytes(), initial, str(item.relative_to(self.base)))
        self.json_cli(self.install / "orbit", "--root", self.workspace,
                      "task", "add", "new-orbit-task", "Synthetic task written with the new launcher")
        self.assertIn("new-orbit-task", self.public_state("project-os")["tasks"])
        self.assert_no_worker()

    @unittest.skipUnless(os.environ.get("PROJECT_OS_ORBIT_KEEL") == "1", "set PROJECT_OS_ORBIT_KEEL=1")
    def test_keel_local_font_and_complete_inter_license_ship(self):
        files = self.extraction / "workstreams/OS01/dashboard"
        font = files / "inter-latin.woff2"
        self.assertEqual(font.read_bytes()[:4], b"wOF2")
        license_text = (files / "Inter-OFL.txt").read_text(encoding="utf-8")
        for phrase in ("Copyright", "SIL OPEN FONT LICENSE", "PERMISSION & CONDITIONS", "DISCLAIMER"):
            self.assertIn(phrase, license_text)
        notice = (self.extraction / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        self.assertIn("Inter", notice)
        self.assertIn("Inter-OFL.txt", notice)

    @unittest.skipUnless(os.environ.get("PROJECT_OS_ORBIT_KEEL") == "1", "set PROJECT_OS_ORBIT_KEEL=1")
    def test_orbit_mit_license_and_existing_third_party_attribution_ship(self):
        license_text = (self.extraction / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertRegex(license_text, r"(?m)^Copyright \(c\) 2026 \S")
        self.assertIn("Permission is hereby granted, free of charge", license_text)
        self.assertIn('THE SOFTWARE IS PROVIDED "AS IS"', license_text)
        third_party = "workstreams/OS02/project-orchestrator/THIRD-PARTY-LICENSE.txt"
        notices = (self.extraction / "THIRD-PARTY-NOTICES.md").read_text(encoding="utf-8")
        self.assertIn(third_party, notices)
        archive_name = os.environ.get("PROJECT_OS_ORBIT_BASELINE_ZIP")
        inherited = (self.extraction / third_party).read_bytes()
        if archive_name:
            reference = Path(archive_name).resolve(strict=True)
            self.assertEqual(sha256(reference.read_bytes()).hexdigest(), BASELINE_SHA)
            with ZipFile(reference) as baseline:
                self.assertEqual(inherited, baseline.read(third_party))

    def test_archive_readme_and_start_here_use_brand_and_normal_entry_point(self):
        for name in ("README.md", "START-HERE.md"):
            text = (self.extraction / name).read_text(encoding="utf-8")
            self.assertIn(FULL_NAME, text)
            self.assertIn("setup.py", text)
        start = (self.extraction / "START-HERE.md").read_text(encoding="utf-8")
        for phrase in ("installation update", "--archive", "--sha256"):
            self.assertIn(phrase, start, "The ZIP entry point must describe the tested one-time upgrade")
        for item in ("orbit", "project-os", "workstreams/OS01/dashboard/orbit.svg",
                     "docs/browser-testing.md", "docs/ios-simulator-testing.md"):
            with self.subTest(member=item):
                self.assertTrue((self.extraction / item).is_file())
