"""Opt-in subscription smoke through the guarded command and artifact pipeline."""

from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from project_os import commands, governance
from project_os.service_store import ServiceJournal, replace
from project_os.store import Store
from workstreams.OS04 import mission_worker


PROVIDER = os.environ.get("PROJECT_OS_SMOKE_PROVIDER")
MODEL = os.environ.get("PROJECT_OS_SMOKE_MODEL")
QUOTA_VERIFIED = os.environ.get("PROJECT_OS_SMOKE_INCLUDED_QUOTA") == "verified"
EVIDENCE_DIR = os.environ.get("PROJECT_OS_SMOKE_EVIDENCE_DIR")


@unittest.skipUnless(PROVIDER and MODEL and QUOTA_VERIFIED,
                     "explicitly set the provider, exact model and independently verified included-quota opt-in")
class LiveWorkerTests(unittest.TestCase):
    def test_one_approved_synthetic_artifact(self):
        self.assertIn(PROVIDER, ("codex-subscription", "claude-subscription"))
        claude = PROVIDER == "claude-subscription"
        if claude:
            self.assertEqual(os.environ.get("PROJECT_OS_SMOKE_CLAUDE_CREDITS_DISABLED"), "verified")
        with TemporaryDirectory(prefix="project-os-live-", dir=os.environ.get("PROJECT_OS_SMOKE_FIXTURE_DIR")) as directory:
            root = Path(directory).resolve()
            journal = ServiceJournal(root)
            journal.store.transact(lambda _: ("project.created", {"id": "live-smoke", "mode": "init"}), creating=True)
            Store(root).transact(lambda _: ("agent.registered", {
                "id": "worker", "provider": "claude" if claude else "codex",
                "capabilities": ["document-specialist"], "scopes": ["reports"],
            }))
            journal.prepare()
            replace(journal.path / "config.json", {"schema_version": 1, "allow_subscription": True,
                    "isolate_subscription_home": not claude, "claude_usage_credits_disabled": claude})
            serial = 0

            def command(action, **payload):
                nonlocal serial
                serial += 1
                code, reply = commands.dispatch(root, {"action": action, "request_id": f"smoke-{serial}",
                                                       "payload": payload})
                self.assertEqual(code, 200, (action, reply.get("error", {}).get("code")))
                return reply["result"]

            report = command("capabilities.probe", provider=PROVIDER, model=MODEL)
            self.assertTrue(report["available"], report.get("reason"))
            expires = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat().replace("+00:00", "Z")
            artifact = "reports/ready.md"
            plan = command("planning.draft", id="smoke", provider=PROVIDER, model=MODEL, worker="worker",
                           artifact=artifact, goal='Write reports/ready.md containing "synthetic ready". Return one line only, using synthetic ready as a Markdown heading.')
            self.assertEqual(plan["status"], "draft")
            command("planning.approve", id=plan["id"], digest=plan["digest"], expires=expires)
            job, = command("parallel.preview", plan_id=plan["id"])["jobs"]
            self.assertEqual((job["scope"]["provider"], job["scope"]["model"]), (PROVIDER, MODEL))
            command("governance.policy", mode="approved", tools=[job["scope"]["tool"]], max_dispatches=1,
                    limits=job["estimate"])
            grant = command("governance.request", id="smoke-grant", scope=job["scope"], estimate=job["estimate"], max_runs=1)
            command("governance.approve", id=grant["id"], fingerprint=grant["fingerprint"], expires=expires)
            observed = []

            def observe(*args, **options):
                receipt = actual_worker(*args, **options)
                # Keep only adapter-defined metadata. The candidate stays in the isolated workspace.
                observed.append({key: receipt[key] for key in (
                    "run_id", "status", "reason", "execution_stage", "diagnostic",
                    "exit_code", "usage", "observed_model",
                ) if key in receipt})
                return receipt

            actual_worker = mission_worker.produce_candidate
            with patch.object(mission_worker, "produce_candidate", side_effect=observe):
                execution = command("parallel.execute", plan_id=plan["id"], grants={job["id"]: grant["id"]},
                                    workers=1, wait=True)
            details = {"provider": PROVIDER, "requested_model": MODEL, "cli_version": report.get("cli_version"),
                       "plan_sha256": plan["digest"], "grant_sha256": grant["fingerprint"],
                       "adapter": observed, "job_status": execution["jobs"][0]["status"]}
            try:
                self.assertEqual(len(observed), 1)
                self.assertEqual(execution["jobs"][0]["status"], "awaiting_verification")
                self.assertFalse((root / artifact).exists())
                run_id = observed[0]["run_id"]
                state = governance._read(root)
                run = governance._run(state, run_id)
                self.assertEqual(run["usage_basis"], "measured")
                self.assertGreater(run["actual"]["tokens"], 0)
                command("parallel.verify", plan_id=plan["id"], job_id=job["id"])
                checked = command("planning.artifact", id=plan["id"], job_id=job["id"])["artifact"]
                content = (root / artifact).read_bytes()
                digest = sha256(content).hexdigest()
                self.assertIn(b"synthetic ready", content)
                self.assertEqual((checked["run_id"], checked["sha256"]), (run_id, digest))
                details["verifier"] = {"run_id": run_id, "sha256": digest, "verdict": "pass"}
                if EVIDENCE_DIR:
                    folder = Path(EVIDENCE_DIR).resolve(strict=True)
                    self.assertTrue(folder.is_dir())
                    self.assertLessEqual(len(content), 128)
                    self.assertEqual(content.decode().strip().lstrip("#").strip().casefold(), "synthetic ready")
                    name = f"{run_id}.md"
                    fd = os.open(folder / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                    with os.fdopen(fd, "wb") as output:
                        output.write(content)
                    details["artifact"] = {"file": name, "sha256": digest}
                if claude:
                    self.assertEqual(observed[0]["observed_model"], MODEL)
            finally:
                print(json.dumps(details, sort_keys=True), flush=True)
