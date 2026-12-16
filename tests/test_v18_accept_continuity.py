"""Exercise the installed controller with real journals and recorded native turns."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import unittest
from unittest.mock import patch

from test_candidate import CandidateFixture, ROOT


CODEX = "codex-subscription"
CLAUDE = "claude-subscription"
SOURCE_NOTE = "A verified predecessor counted seven synthetic entries."
PRIVATE_NOTE = "private-workspace-sentinel-never-sent"
GOAL = "Create a synthetic count note and a separate delivery summary from the verified count."
ESTIMATE = {"cost_microusd": 0, "tokens": 80, "wall_seconds": 20, "slots": 1}


def instant(seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def exercise_installed(root, scenario):
    from project_os import provider_usage, sessions, subscriptions
    from project_os.commands import dispatch

    serial = 0
    events = []
    metadata_probes = []

    def command(label, *, accepted=True, **payload):
        nonlocal serial
        serial += 1
        status, reply = dispatch(root, {"action": label, "request_id": f"continuity-accept-{serial}",
                                        "payload": payload})
        if accepted:
            assert status == 200 and reply["ok"], (label, reply.get("error"))
            return reply["result"]
        assert status in (400, 403, 409, 422) and not reply["ok"], (label, reply)
        return reply

    if scenario == "adapter":
        return exercise_normalized_metadata(root, command, provider_usage, subscriptions)

    primary, alternate = (CLAUDE, CODEX) if scenario == "reverse" else (CODEX, CLAUDE)
    models = {CODEX: "gpt-6.2-sol", CLAUDE: "claude-haiku-5-5"}

    def trust(provider, account, remaining, *, observed=None):
        subscriptions.record_provider_snapshot(root, provider=provider, account=account,
            observed_at=observed or instant(), included_only=True,
            windows=[{"id": "primary", "remaining_percent": remaining, "reset_at": reset}])

    reset = instant(3600)
    command("subscriptions.policy", freshness_seconds=300, reserved_percent=10, unknown="hold",
            auto_refresh=scenario in {"refresh", "near-refresh"})
    trust(primary, "primary-plan", 80)
    trust(alternate, "alternate-plan", 80, observed=instant(-7200) if scenario in {"wait", "refresh", "near-opt-in", "near-refresh"} else None)
    command("governance.policy", mode="approved", tools=["session-turn", "quality"], max_dispatches=10,
            limits={"cost_microusd": 0, "tokens": 2000, "wall_seconds": 300, "slots": 2})
    repo = command("repository.inspect")
    assert repo["clean"]
    main = {"worker": "primary-fixture", "provider": primary, "model": models[primary], "estimate": ESTIMATE}
    other = {"worker": "alternate-fixture", "provider": alternate, "model": models[alternate], "estimate": ESTIMATE}
    rule = {"from": main["worker"], "from_account": "primary-plan", "account": "alternate-plan",
            "route": {**other, "roles": ["implementation"]}, "complexity": "low"}
    if scenario in {"near-opt-in", "tight-opt-in", "near-refresh", "uncertain"}:
        rule["switch_before_exhaustion"] = True
    if scenario == "tight-opt-in":
        rule["from_estimated_percent"] = 18
        rule["estimated_percent"] = 5
    scope = ["v18_seed.py", "v18_summary.py"]
    policy = {"base": repo["base"], "scope": scope, "planner": main, "profile": "python-build", "max_repairs": 0,
              "workers": [{**main, "roles": ["implementation"]}],
              "continuity": {"share": "workflow-checkpoint-v1", "fallbacks": [rule]}}
    command("orchestrator.plan", accepted=False, id="invalid-continuity", goal=GOAL, repository_id="root",
            policy={**policy, "continuity": {**policy["continuity"], "share": "all-conversation"}})
    drafted = command("orchestrator.plan", id="v18-recorded-continuity", goal=GOAL, repository_id="root", policy=policy)
    identity = drafted["id"]
    command("orchestrator.start", accepted=False, id=identity, digest="0" * 64, expires=instant(300))
    command("orchestrator.start", id=identity, digest=drafted["approval_digest"], expires=instant(300))
    assert command("sessions.list")["items"] == []

    class NativeRecording:
        def __init__(self, row):
            self.provider = row["provider"]
            self.model = row["model"]
            self.identity = "recorded-offline-native-identity"

        def prepare(self):
            return None

        def turn(self, prompt, **_controls):
            assert PRIVATE_NOTE not in prompt, "Unreviewed private workspace material crossed a provider boundary"
            index = len(events)
            events.append((self.provider, self.model, prompt))
            if index == 0:
                assert self.provider == primary and GOAL in prompt
                answer = {"requirements": ["Report the verified synthetic count."], "tasks": [
                    {"id": "seed", "role": "implementation", "scope": [scope[0]], "dependencies": [],
                     "instruction": "Generate the approved first scoped count source."},
                    {"id": "summary", "role": "implementation", "scope": [scope[1]], "dependencies": ["seed"],
                     "instruction": "Generate the approved summary from the verified count."},
                ]}
            elif index == 1 and scenario == "uncertain":
                raise OSError("Synthetic lost completion after native dispatch")
            elif index == 1:
                assert self.provider == primary and scope[0] in prompt
                answer = {"edits": {scope[0]: "count = 7\n"}, "note": SOURCE_NOTE}
            else:
                assert index == 2 and self.provider == alternate and self.model == models[alternate]
                assert prompt.startswith("Portable workflow checkpoint\n"), "No portable checkpoint reached native input"
                checkpoint = json.loads(prompt.splitlines()[1])
                assert checkpoint["task"] == "summary" and checkpoint["scope"] == [scope[1]]
                assert SOURCE_NOTE in prompt, "Verified predecessor note was lost during the handoff"
                answer = {"edits": {scope[1]: "summary = 'Seven synthetic entries'\n"}}
            return {"status": "completed", "tokens": 17, "message": json.dumps(answer),
                    "observed_model": self.model if self.provider == CLAUDE else None}

    @contextmanager
    def native_factory(_root, _path, row):
        yield NativeRecording(row)

    def launch(root, name):
        sessions.supervise(root, name, native_factory=native_factory, idle_seconds=0)

    def tick():
        return command("orchestrator.tick", id=identity, steps=1)

    def until(predicate, count=18):
        view = command("orchestrator.show", id=identity)
        for _ in range(count):
            if predicate(view):
                return view
            view = tick()
        raise AssertionError(f"Workflow did not reach the expected checkpoint: {view['status']}, {view['phase']}")

    def metadata(provider, *, enabled=False, timeout_seconds=20):
        assert scenario in {"refresh", "near-refresh"} and provider == CLAUDE and enabled and 1 <= timeout_seconds <= 35
        metadata_probes.append(provider)
        return {"provider": provider, "source": "claude_code_usage", "observed_at": instant(),
                "status": "observed", "reason": "verified", "plan": "pro", "credits_available": None,
                "paid_usage_enabled": False, "windows": [{"id": "current_session", "used_percent": 20,
                                                         "duration_minutes": 300, "resets_at": reset}]}

    with patch.object(sessions, "_launch", launch), patch.object(provider_usage, "probe_subscriptions", metadata):
        if scenario == "uncertain":
            stopped = until(lambda view: view["status"] == "uncertain")
            trust(primary, "primary-plan", 7)
            for _ in range(3):
                view = tick()
                assert view["status"] == "uncertain" and view["receipts"] == stopped["receipts"]
            assert [provider for provider, _, _ in events] == [primary, primary]
            assert all(item.get("provider") != alternate for item in stopped["receipts"])
            return {"scenario": scenario, "dispatches": len(events), "status": "uncertain"}

        until(lambda view: any(item["id"] == "seed" and item["status"] == "completed" for item in view["tasks"]))
        assert len(events) == 2
        remaining = 7 if scenario.startswith("near-") else 20 if scenario == "tight-opt-in" else 0
        trust(primary, "primary-plan", remaining)
        if scenario in {"wait", "near-default", "refresh", "near-opt-in", "near-refresh"}:
            waiting = until(lambda view: view.get("continuity", {}).get("status") == "waiting")
            assert waiting["continuity"]["waiting"]["task"] == "summary"
            if remaining == 0:
                expected_reset = datetime.fromisoformat(reset[:-1] + "+00:00")
                observed_reset = waiting["continuity"]["waiting"]["reset_at"]
                assert datetime.fromisoformat(observed_reset[:-1] + "+00:00") == expected_reset
            assert len(events) == 2, "An unapproved or stale alternate triggered a native dispatch"
        if scenario == "near-default":
            for _ in range(2):
                assert tick()["continuity"]["status"] == "waiting"
            assert len(events) == 2, "Reserved headroom triggered a fallback without separate approval"
            return {"scenario": scenario, "dispatches": len(events), "status": "waiting"}
        if scenario in {"wait", "near-opt-in"}:
            command("subscriptions.observe", provider=CLAUDE, account="alternate-plan", observed_at=instant(),
                    windows=[{"id": "primary", "remaining_percent": 100, "reset_at": reset}])
            still_waiting = tick()
            assert still_waiting["continuity"]["status"] == "waiting" and len(events) == 2, "Manual quota gained automatic authority"
            trust(alternate, "alternate-plan", 80)
        if scenario in {"refresh", "near-refresh"}:
            command("subscriptions.list")
            command("workspace.list")
            command("orchestrator.show", id=identity)
            assert not metadata_probes, "A console read called provider metadata"
        released = until(lambda view: view["status"] == "awaiting_review")
        assert len(events) == 3 and [provider for provider, _, _ in events] == [primary, primary, alternate]
        session, = [item for item in released["receipts"] if item.get("provider") == alternate]
        assert session["task"] == "summary" and session["worker"] == other["worker"]
        assert session["model"] == other["model"]
        assert session["continuity"]["checkpoint"] == sha256(events[-1][2].encode()).hexdigest()
        decision = {"near-opt-in": "reserved_headroom", "near-refresh": "reserved_headroom",
                    "tight-opt-in": "insufficient_capacity"}.get(scenario, "quota_exhausted")
        assert session["continuity"]["reason"] == decision, session["continuity"]
        verified = [item for item in released["receipts"] if item["type"] == "quality"]
        assert [item["outcome"] for item in verified] == ["passed"]
        assert all(not (root / member).exists() for member in scope), "An unreviewed candidate changed the repository"
        for _ in range(3):
            tick()
        assert len(events) == 3, "Review wait replayed a spent session"
        assert metadata_probes == ([CLAUDE] if scenario in {"refresh", "near-refresh"} else []), metadata_probes
        return {"scenario": scenario, "dispatches": len(events), "status": released["status"]}


def exercise_normalized_metadata(root, command, provider_usage, subscriptions):
    cases = (
        ("eligible-personal", CODEX, "pro", {"hasCredits": False, "unlimited": False}, True),
        ("available-credits", CODEX, "pro", {"hasCredits": True, "unlimited": False}, False),
        ("unlimited-credits", CODEX, "pro", {"hasCredits": False, "unlimited": True}, False),
        ("undisclosed-credits", CODEX, "pro", {"hasCredits": False}, False),
        ("nonpersonal-plan", CODEX, "team", {"hasCredits": False, "unlimited": False}, False),
        ("native-without-account", CODEX, None, {"hasCredits": False, "unlimited": False}, False),
        ("claude-off", CLAUDE, "pro", False, True),
        ("claude-on", CLAUDE, "pro", True, False),
        ("claude-unverified", CLAUDE, "pro", None, False),
    )
    for account, provider, plan, flags, available in cases:
        if provider == CODEX:
            metadata = provider_usage._codex_record({"type": "chatgpt" if plan else "apiKey", "planType": plan},
                {"rateLimits": {"limitId": "codex", "credits": flags,
                                "primary": {"usedPercent": 37, "windowDurationMins": 300}}})
            assert metadata["paid_usage_enabled"] is None, "Codex billing state was fabricated"
        else:
            metadata = provider_usage._claude_record(plan, {"percentages": {"current_session": 37, "current_week": 20},
                                                             "paid_usage_enabled": flags})
        with patch.object(provider_usage, "probe_subscriptions", return_value=metadata) as probe:
            command("subscriptions.refresh", provider=provider, account=account, enabled=True)
            probe.assert_called_once()
        model = "gpt-6.2-sol" if provider == CODEX else "claude-haiku-5-5"
        decision = subscriptions.route_status(root, provider, model, account=account, purpose="worker")
        assert (decision["status"] == "available") is available, (account, decision)
        assert decision["automatic_eligible"] is available, (account, decision)
        row = next(item for item in command("subscriptions.list")["items"] if item["account"] == account)
        details = row["provider_evidence"]["details"]
        assert details["paid_usage_enabled"] == metadata["paid_usage_enabled"]
        if available:
            assert decision["remaining_percent"] == 63, (account, decision)
        if provider == CLAUDE:
            assert all(window["reset_at"] is None for window in row["windows"]), "Guessed Claude reset"
    return {"scenario": "adapter", "status": "verified", "dispatches": 0}


@unittest.skipUnless(os.environ.get("PROJECT_OS_V18_ACCEPT") == "1" and os.name == "posix",
                     "opt in to installed recorded-provider continuity on POSIX")
class V18RecordedContinuity(CandidateFixture):
    def prepare(self, *, reverse=False):
        git = shutil.which("git")
        self.assertTrue(git, "Continuity acceptance requires a local Git executable")
        self.bin.joinpath("git").symlink_to(git)
        self.env.update(GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT="0")
        # The clone is local and disposable. It creates no commit or remote ref.
        process = subprocess.run([git, "clone", "--local", "--no-hardlinks", "--no-tags", "--", str(ROOT), str(self.workspace)],
                                 env=self.env, capture_output=True, text=True, timeout=25)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.workspace.joinpath(".git/info/exclude").write_text("*\n", encoding="utf-8")
        self.setup_project("--no-launch")
        marker = self.workspace / ".project-os" / "unreviewed.txt"
        marker.write_text(PRIVATE_NOTE, encoding="utf-8")
        primary, alternate = ("claude", "codex") if reverse else ("codex", "claude")
        for identity, provider in (("primary-fixture", primary), ("alternate-fixture", alternate)):
            self.cli("agent", "register", identity, "--provider", provider, "--scope", "sessions",
                     "--capability", "session-worker")
        runtime = self.workspace / ".project-os/service"
        runtime.mkdir(parents=True, exist_ok=True)
        (runtime / "config.json").write_text(json.dumps({"schema_version": 1, "allow_subscription": True,
                    "isolate_subscription_home": True, "claude_usage_credits_disabled": True}), encoding="utf-8")
        packages = list(self.install.glob("releases/*"))
        self.assertEqual(len(packages), 1)
        return packages[0]

    def run_recorded(self, scenario, status, dispatches):
        payload = self.prepare(reverse=scenario == "reverse")
        bootstrap = ("import runpy, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                     "sys.path.append(str(Path(sys.argv[2]).parent)); suite=runpy.run_path(sys.argv[2]); "
                     "print(__import__('json').dumps(suite['exercise_installed'](Path(sys.argv[3]), sys.argv[4])))")
        # Candidate's packages take precedence; test-only code injects a fake only at the native adapter boundary.
        process = subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap, str(payload), str(Path(__file__).resolve()), str(self.workspace), scenario],
                                 env=self.env, cwd=self.base, capture_output=True, text=True, timeout=40)
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertEqual(json.loads(process.stdout), {"scenario": scenario, "dispatches": dispatches, "status": status})
        self.assert_no_worker()

    def test_wait_then_cross_provider_dispatch_with_verified_portable_checkpoint(self):
        self.run_recorded("wait", "awaiting_review", 3)

    def test_approved_claude_to_codex_checkpoint_reaches_the_alternate(self):
        self.run_recorded("reverse", "awaiting_review", 3)

    def test_uncertain_native_turn_is_never_replayed_on_an_alternate(self):
        self.run_recorded("uncertain", "uncertain", 2)

    def test_refresh_due_metadata_resumes_waiting_checkpoint_once(self):
        self.run_recorded("refresh", "awaiting_review", 3)

    def test_near_limit_keeps_default_wait_and_only_switches_with_exact_opt_in(self):
        self.run_recorded("near-default", "waiting", 2)

    def test_approved_reserved_headroom_continuity_switches_at_safe_boundary(self):
        self.run_recorded("near-opt-in", "awaiting_review", 3)

    def test_approved_insufficient_capacity_continuity_switches_at_safe_boundary(self):
        self.run_recorded("tight-opt-in", "awaiting_review", 3)

    def test_native_payload_shapes_allow_guarded_subscription_and_refuse_paid_or_unverified_routes(self):
        self.run_recorded("adapter", "verified", 0)

    def test_approved_near_limit_wait_refreshes_only_the_due_trusted_alternate(self):
        self.run_recorded("near-refresh", "awaiting_review", 3)
