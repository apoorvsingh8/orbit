"""Independent acceptance through the portable installation and public CLI."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path, PurePosixPath
import shlex
import shutil
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

from project_os.onboarding import payload


ROOT = Path(__file__).resolve().parents[1]
MODEL = "fixture-reviewer"
GOAL = "Count the fictional inventory items and return the approved report."
CONTENT = '{"count": 2}'
EXPIRES_IN = timedelta(minutes=15)


class CandidateFixture(unittest.TestCase):
    """Keep launchers, credentials, runtime state and test artifacts isolated."""

    def setUp(self):
        temporary = TemporaryDirectory(prefix="project-os-candidate-")
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.home = self.base / "Synthetic Home"
        self.bin = self.base / "Fixture tools"
        self.extraction = self.base / "ZIP Extracted"
        self.workspace = self.base / "Candidate Workspace"
        self.install = self.home / ".local/share/project-os"
        self.calls = self.base / "fixture-run-log"
        for directory in (self.home, self.bin, self.extraction):
            directory.mkdir()
        self.env = {"HOME": str(self.home), "TMPDIR": str(self.base), "PATH": str(self.bin),
                    "LANG": "C", "PYTHONDONTWRITEBYTECODE": "1"}
        override = os.environ.get("PROJECT_OS_CANDIDATE_ZIP")
        if override:
            archive = Path(override).resolve(strict=True)
            self.assertEqual(sha256(archive.read_bytes()).hexdigest(),
                             os.environ.get("PROJECT_OS_CANDIDATE_SHA256"),
                             "Pin the expected digest before executing a candidate ZIP")
        else:
            archive = self.base / "candidate.zip"
            with ZipFile(archive, "w") as output:
                for name, data in payload(ROOT)[0].items():
                    output.writestr(name, data)
        self.extract(archive)
        self.install_recording_worker()
        if os.environ.get("PROJECT_OS_CANDIDATE_WITH_GIT") == "1":
            git = shutil.which("git")
            self.assertTrue(git, "Set up Git before opting in to the Git-present fixture")
            (self.bin / "git").symlink_to(git)

    def extract(self, path):
        with ZipFile(path) as bundle:
            names = set()
            for member in bundle.infolist():
                relative = PurePosixPath(member.filename)
                self.assertFalse(relative.is_absolute())
                self.assertNotIn("..", relative.parts)
                self.assertFalse(set(relative.parts) & {".git", ".scratch", ".project-os", "__pycache__"})
                self.assertNotIn("\\", member.filename)
                self.assertFalse(stat.S_ISLNK(member.external_attr >> 16))
                self.assertNotIn(member.filename.casefold(), names)
                names.add(member.filename.casefold())
            self.assertIsNone(bundle.testzip())
            bundle.extractall(self.extraction)
        self.assertTrue((self.extraction / "START-HERE.md").is_file())

    def install_recording_worker(self):
        """A local fake handles only status and the exact approved fixture request."""
        log, content, model, goal = map(repr, (str(self.calls), CONTENT, MODEL, GOAL))
        script = self.base / "recording-worker.py"
        script.write_text(f'''import json
from pathlib import Path
import sys
args = sys.argv[1:]
if args == ["--version"]:
    print("codex-cli 0.99.0")
elif args[-2:] == ["login", "status"]:
    print("Logged in using ChatGPT")
else:
    assert args[args.index("--sandbox") + 1] == "read-only", args
    assert args[args.index("--model") + 1] == {model}, args
    assert {goal} in sys.stdin.read()
    with Path({log}).open("a") as log:
        print("synthetic turn", file=log)
    for row in (
        dict(type="turn.started"),
        dict(type="item.completed", item=dict(type="agent_message", text={content})),
        dict(type="turn.completed", usage=dict(input_tokens=6, output_tokens=4)),
    ):
        print(json.dumps(row))
''', encoding="utf-8")
        launcher = self.bin / "codex"
        launcher.write_text("#!/bin/sh\nexec " + shlex.join([sys.executable, "-B", str(script)])
                            + ' "$@"\n', encoding="utf-8")
        launcher.chmod(0o700)
        for binary in ("claude", "ollama", "lms", "launchctl", "open", "xdg-open"):
            target = self.bin / binary
            target.write_text("#!/bin/sh\n: > " + shlex.quote(str(self.base / "unexpected-program"))
                              + "\nexit 93\n", encoding="utf-8")
            target.chmod(0o700)

    def invoke(self, launcher, *args, body=None):
        return subprocess.run([sys.executable, "-I", "-B", str(launcher), *map(str, args)],
                              cwd=self.base, env=self.env, input=body, capture_output=True,
                              text=True, timeout=25)

    def json_cli(self, launcher, *args, body=None):
        result = self.invoke(launcher, *args, body=body)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def cli(self, *args, body=None, root=None):
        return self.json_cli(self.install / "project-os", "--root", root or self.workspace,
                             *args, body=body)

    def setup_project(self, *args):
        return self.json_cli(self.extraction / "setup.py", "--workspace", self.workspace,
                             "--project-id", "candidate", "--plans", "codex", "--no-browser", *args)

    def configure(self, *, tokens=80, subscription=True, slots=1):
        directory = self.workspace / ".project-os/service"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "config.json").write_text(json.dumps({
            "schema_version": 1, "allow_subscription": subscription,
            "limits": {"cost_microusd": 0, "tokens": tokens, "wall_seconds": 30, "slots": slots},
        }), encoding="utf-8")

    def approved_mission(self, *, approve=True):
        self.cli("agent", "register", "fixture-worker", "--provider", "codex",
                 "--scope", "reports")
        (self.workspace / "reports").mkdir()
        policy = self.base / "policy.json"
        policy.write_text(json.dumps({
            "schema_version": 1, "provider": "codex-subscription", "model": MODEL,
            "timeout_seconds": 5, "estimate": {
                "cost_microusd": 0, "tokens": 20, "wall_seconds": 5, "slots": 1,
            },
            "max_repairs": 0, "agent": "fixture-worker", "artifact": "reports/count.json",
            "acceptance": {"type": "json", "required": {"count": "integer"},
                           "outcome": {"field": "count", "equals": 2}},
        }), encoding="utf-8")
        self.cli("mission", "policy", "add", "fixture", policy)
        draft = self.cli("mission", "start", "inventory", "--policy", "fixture", GOAL)
        expires = (datetime.now(timezone.utc) + EXPIRES_IN).isoformat().replace("+00:00", "Z")
        if approve:
            self.cli("mission", "approve", "inventory", "--digest", draft["digest"],
                     "--expires", expires)
        return draft, expires

    def assert_no_worker(self):
        self.assertFalse(self.calls.exists())
        self.assertFalse((self.base / "unexpected-program").exists())


class CandidatePortableTests(CandidateFixture):
    def test_zip_to_verified_deliverable_and_reopen(self):
        self.setup_project("--no-launch")
        self.configure()
        draft, expires = self.approved_mission(approve=False)
        target = self.workspace / "reports/count.json"
        denied = self.invoke(self.install / "project-os", "--root", self.workspace, "mission", "approve",
                             "inventory", "--digest", "0" * 64, "--expires", expires)
        self.assertNotEqual(denied.returncode, 0)
        self.cli("service", "tick", "--mode", "execute")
        self.assertFalse(target.exists())
        self.assert_no_worker()

        self.cli("mission", "approve", "inventory", "--digest", draft["digest"], "--expires", expires)
        self.cli("service", "tick")
        self.assert_no_worker()
        shutil.rmtree(self.extraction)
        reopened = self.json_cli(self.install / "setup.py", "--workspace", self.workspace, "--no-launch")
        self.assertEqual(reopened["project"]["mode"], "existing")
        self.assertEqual(reopened["project"]["project_id"], "candidate")

        for _ in range(8):
            self.cli("service", "tick", "--mode", "execute")
            mission, = self.cli("mission", "list")
            if mission["status"] == "completed":
                break
        self.assertEqual(mission["status"], "completed")
        self.assertEqual(json.loads(target.read_text(encoding="utf-8")), {"count": 2})
        publication = mission["jobs"][0]["publication"]
        self.assertEqual(publication["result_sha256"], sha256(target.read_bytes()).hexdigest())
        self.assertEqual(self.calls.read_text(encoding="utf-8").splitlines(), ["synthetic turn"])
        self.assertFalse((self.base / "unexpected-program").exists())

    def test_zip_rejects_subscription_and_insufficient_budget(self):
        self.setup_project("--no-launch")
        self.configure()
        draft, expires = self.approved_mission(approve=False)
        for config in ({"subscription": False}, {"tokens": 19}):
            with self.subTest(config=config):
                self.configure(**config)
                denied = self.invoke(self.install / "project-os", "--root", self.workspace, "mission",
                                     "approve", "inventory", "--digest", draft["digest"], "--expires", expires)
                self.assertNotEqual(denied.returncode, 0)
                self.cli("service", "tick", "--mode", "execute")
                self.assert_no_worker()
                self.assertFalse((self.workspace / "reports/count.json").exists())
