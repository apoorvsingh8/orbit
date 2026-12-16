"""Opt-in checks for sanitized live-provider evidence from the release owner.

These checks do not call providers. The operator supplies independently
collected evidence and a trusted archive checksum.
"""

from hashlib import sha256
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest


SHA256 = re.compile(r"[a-f0-9]{64}\Z")
PROVIDERS = {"codex-subscription": "chatgpt", "claude-subscription": "claude.ai"}
RECEIPT_FIELDS = {
    "provider", "account_route", "requested_model", "observed_model", "route_verified",
    "paid_fallback_disabled", "synthetic_input", "execution", "run_id",
    "plan_sha256", "grant_sha256", "artifact", "usage", "verifier",
}


def checked(condition, failure):
    if not condition:
        raise ValueError(failure)


def unique_object(pairs):
    output = {}
    for name, value in pairs:
        checked(name not in output, "Duplicate key in the receipt envelope")
        output[name] = value
    return output


def file_sha256(file):
    with file.open("rb") as source:
        digest = sha256()
        while chunk := source.read(64 * 1024):
            digest.update(chunk)
        return digest.hexdigest()


def valid_digest(value):
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def verify_receipt(receipt, provider, evidence_dir):
    checked(isinstance(receipt, dict) and set(receipt) == RECEIPT_FIELDS,
            "Invalid or overbroad provider receipt")
    checked(receipt["provider"] == provider and receipt["account_route"] == PROVIDERS[provider],
            "The tested provider and account route differ from the approved subscription")
    checked(all(receipt[key] is True for key in (
        "route_verified", "paid_fallback_disabled", "synthetic_input",
    )), "The live route or paid-usage preflight is unverified")
    checked(receipt["execution"] == "live", "Recording and preflight runs cannot satisfy live release")
    requested = receipt["requested_model"]
    checked(isinstance(requested, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}", requested)
            and requested == receipt["observed_model"], "Exact model evidence differs or is missing")
    checked(isinstance(receipt["run_id"], str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,79}", receipt["run_id"]),
            "Missing sanitized run identity")
    checked(all(valid_digest(receipt[key]) for key in ("plan_sha256", "grant_sha256")),
            "Missing digest-bound plan or grant evidence")
    usage = receipt["usage"]
    checked(isinstance(usage, dict) and set(usage) == {"basis", "tokens"},
            "Missing normalized token evidence")
    checked(usage["basis"] == "measured" and type(usage["tokens"]) is int and usage["tokens"] > 0,
            "Live release requires measured usage")
    artifact, verifier = receipt["artifact"], receipt["verifier"]
    checked(isinstance(artifact, dict) and set(artifact) == {"file", "sha256"}
            and valid_digest(artifact["sha256"]), "Missing verified artifact identity")
    checked(isinstance(verifier, dict) and set(verifier) == {"run_id", "sha256", "verdict"}
            and verifier == {"run_id": receipt["run_id"], "sha256": artifact["sha256"], "verdict": "pass"},
            "Verification does not bind the observed run and exact artifact bytes")
    name = artifact["file"]
    checked(isinstance(name, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name),
            "Artifact must be a safe local filename")
    target = evidence_dir / name
    checked(target.is_file() and not target.is_symlink() and 0 < target.stat().st_size <= 1024 * 1024,
            "Verified synthetic artifact is missing or unsafe")
    checked(file_sha256(target) == artifact["sha256"], "Verified artifact bytes changed")


def verify_evidence(path, archive, expected):
    checked(valid_digest(expected) and file_sha256(archive) == expected,
            "Exact candidate archive digest differs")
    checked(path.is_file() and not path.is_symlink() and path.stat().st_size <= 64 * 1024,
            "Provider evidence must be a small regular file")
    try:
        document = json.loads(path.read_bytes(), object_pairs_hook=unique_object)
    except (ValueError, UnicodeError):
        raise ValueError("Provider evidence is not a unique-key JSON object") from None
    checked(isinstance(document, dict) and set(document) == {"schema_version", "candidate_sha256", "runs"}
            and type(document["schema_version"]) is int and document["schema_version"] == 1
            and document["candidate_sha256"] == expected,
            "Provider evidence is for a different or unspecified candidate")
    runs = document["runs"]
    checked(isinstance(runs, list) and len(runs) == len(PROVIDERS), "Require one receipt per subscription")
    grouped = {run.get("provider"): run for run in runs if isinstance(run, dict)
               and isinstance(run.get("provider"), str)}
    checked(set(grouped) == set(PROVIDERS), "Codex and Claude each need exact candidate receipts")
    for provider, receipt in grouped.items():
        verify_receipt(receipt, provider, path.parent)
    checked(len({run["run_id"] for run in runs}) == len(PROVIDERS), "Live run identity was reused")
    checked(file_sha256(archive) == expected, "Candidate archive changed while checking provider evidence")


class ReleaseReceiptValidationTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(prefix="project-os-receipt-check-")
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.archive = self.folder / "fixture.zip"
        self.archive.write_bytes(b"synthetic-digest-input")
        self.expected = file_sha256(self.archive)
        self.path = self.folder / "evidence.json"
        self.runs = []
        for index, (provider, route) in enumerate(PROVIDERS.items()):
            artifact = self.folder / f"result-{index}.json"
            artifact.write_text('{"fixture":"valid"}', encoding="utf-8")
            digest = file_sha256(artifact)
            run_id = f"synthetic-run-{index}"
            self.runs.append({
                "provider": provider, "account_route": route, "requested_model": "example-model",
                "observed_model": "example-model", "route_verified": True, "paid_fallback_disabled": True,
                "synthetic_input": True, "execution": "live", "run_id": run_id,
                "plan_sha256": "a" * 64, "grant_sha256": "b" * 64,
                "artifact": {"file": artifact.name, "sha256": digest},
                "usage": {"basis": "measured", "tokens": 12},
                "verifier": {"run_id": run_id, "sha256": digest, "verdict": "pass"},
            })

    def validate(self, candidate=None):
        self.path.write_text(json.dumps({"schema_version": 1, "candidate_sha256": candidate or self.expected,
                                         "runs": self.runs}), encoding="utf-8")
        verify_evidence(self.path, self.archive, self.expected)

    def test_exact_provenance_and_offline_negative_controls(self):
        self.validate()
        with self.assertRaisesRegex(ValueError, "different or unspecified candidate"):
            self.validate(candidate="0" * 64)
        for key, invalid in (
            ("execution", "recording"), ("observed_model", "other-model"),
            ("paid_fallback_disabled", False), ("usage", {"basis": "estimated", "tokens": 12}),
            ("account_route", "api_key"), ("private_transcript", "fixture secret"),
        ):
            with self.subTest(field=key):
                original = self.runs[0]
                self.runs[0] = {**original, key: invalid}
                try:
                    with self.assertRaises(ValueError):
                        self.validate()
                finally:
                    self.runs[0] = original
        (self.folder / "result-0.json").write_text("substituted", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Verified artifact bytes changed"):
            self.validate()


@unittest.skipUnless(os.environ.get("PROJECT_OS_RELEASE_LIVE_EVIDENCE")
                     or os.environ.get("PROJECT_OS_REQUIRE_LIVE_EVIDENCE") == "1",
                     "supply independently collected exact-candidate live evidence")
class ReleaseLiveReceiptTests(unittest.TestCase):
    def test_both_live_subscription_receipts_match_exact_archive(self):
        self.assertTrue(os.environ.get("PROJECT_OS_RELEASE_LIVE_EVIDENCE"),
                        "Both independently collected exact-candidate provider receipts are required")
        try:
            verify_evidence(Path(os.environ["PROJECT_OS_RELEASE_LIVE_EVIDENCE"]),
                            Path(os.environ["PROJECT_OS_CANDIDATE_ZIP"]),
                            os.environ["PROJECT_OS_CANDIDATE_SHA256"])
        except (ValueError, KeyError, OSError) as error:
            self.fail(str(error) if isinstance(error, ValueError) else "Missing archive or evidence inputs")
