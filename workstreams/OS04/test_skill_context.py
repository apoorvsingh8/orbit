from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from workstreams.OS04 import mission_worker


class SkillContextTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.root = Path(fixture.name)
        self.skill = self.root / ".agents/skills/format/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        self.skill.write_bytes(b"Use exact JSON.")
        self.spec = {"provider": "codex-subscription", "model": "fixture", "instruction": "Draft a plan"}
        self.skills = [{"id": "format", "sha256": sha256(self.skill.read_bytes()).hexdigest()}]

    def test_authorized_hash_bound_skill_reaches_only_selected_worker(self):
        with patch.object(mission_worker.cli_adapter, "run") as run:
            mission_worker.produce_candidate(self.root, self.spec, run_id="test", authorized=True,
                                             approved_skills=self.skills)
        self.assertIn("Use exact JSON.", run.call_args.args[1]["instruction"])
        self.assertEqual(self.spec["instruction"], "Draft a plan")

    def test_missing_authority_drift_and_symlink_block_before_provider(self):
        with patch.object(mission_worker.cli_adapter, "run") as run:
            with self.assertRaisesRegex(ValueError, "authorization"):
                mission_worker.produce_candidate(self.root, self.spec, run_id="test",
                                                 approved_skills=self.skills)
            self.skill.write_bytes(b"Changed.")
            with self.assertRaisesRegex(ValueError, "changed"):
                mission_worker.produce_candidate(self.root, self.spec, run_id="test", authorized=True,
                                                 approved_skills=self.skills)
            self.skill.unlink()
            outside = self.root / "outside"
            outside.write_bytes(b"Use exact JSON.")
            self.skill.symlink_to(outside)
            with self.assertRaises(OSError):
                mission_worker.produce_candidate(self.root, self.spec, run_id="test", authorized=True,
                                                 approved_skills=self.skills)
        run.assert_not_called()
