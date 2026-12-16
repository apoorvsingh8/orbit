"""Synthetic subscription observations and provider quota boundary regressions."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from project_os import provider_usage, subscriptions
from project_os.providers import CLAUDE_SUBSCRIPTION as CLAUDE, CODEX_SUBSCRIPTION as CODEX
from project_os.service_store import ServiceJournal, replace
from project_os.store import Store


BASE = datetime(2026, 10, 1, 12, tzinfo=timezone.utc)


def time_at(seconds=0):
    return (BASE + timedelta(seconds=seconds)).isoformat().replace("+00:00", "Z")


def window(remaining, *, key="primary", reset=300):
    return {"id": key, "remaining_percent": remaining, "reset_at": time_at(reset) if reset is not None else None}


def probe(provider, *, seconds=0, used=5, paid=False, reset=900):
    return {"provider": provider, "source": subscriptions.SOURCES[provider],
            "observed_at": time_at(seconds), "status": "observed", "reason": "native_quota_observed",
            "plan": "max" if provider == CLAUDE else "plus",
            "windows": [{"id": "current_session" if provider == CLAUDE else "primary", "used_percent": used,
                         "duration_minutes": 300, "resets_at": time_at(reset)}],
            "paid_usage_enabled": paid, "credits_available": None if provider == CLAUDE else False,
            "credits_unlimited": None if provider == CLAUDE else False}


def codex_observation(credits, *, used=5, plan="plus"):
    with patch.object(provider_usage, "utc_now", return_value=time_at()):
        return provider_usage._codex_record({"type": "chatgpt", "planType": plan}, {"rateLimits": {
            "primary": {"usedPercent": used, "windowDurationMins": 300,
                        "resetsAt": int((BASE + timedelta(seconds=900)).timestamp())},
            "credits": credits,
        }})


class SubscriptionTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        Store(self.root).transact(lambda _: ("project.created", {"id": "quota-fixture"}), creating=True)
        self.journal = ServiceJournal(self.root)
        self.journal.prepare()
        self.set_settings()
        clock = patch.object(subscriptions, "utc_now", return_value=time_at())
        self.clock = clock.start()
        self.addCleanup(clock.stop)

    def set_settings(self, *, enabled=True, claude=True):
        replace(self.journal.path / "config.json", {"schema_version": 1, "allow_subscription": enabled,
                                                    "claude_usage_credits_disabled": claude})

    def call(self, action, **payload):
        return subscriptions.handle(self.root, "subscriptions." + action, payload)

    def observe(self, provider, account, windows, *, at=0, host=None, trusted=False, included=None):
        payload = {"provider": provider, "account": account, "observed_at": time_at(at),
                   "windows": windows, "host": host}
        if trusted:
            return subscriptions.record_provider_snapshot(self.root, **payload, included_only=included)
        return self.call("observe", **payload)

    def route(self, provider=CODEX, model="fixture-model", **options):
        return subscriptions.route_status(self.root, provider, model, **options)

    def test_reads_are_pure_and_manual_observations_cannot_trigger_fallback(self):
        with patch("project_os.provider_usage.probe_subscriptions") as native:
            self.assertEqual(self.call("list")["items"], [])
            self.assertEqual(self.call("history", provider=CODEX, account="primary")["items"], [])
            self.assertEqual(self.route()["status"], "unknown")
            self.assertEqual(subscriptions.refresh_if_due(self.root, CODEX)["status"], "disabled")
            native.assert_not_called()
        self.assertFalse((self.root / ".project-os" / "subscriptions.json").exists())
        self.observe(CODEX, "primary", [window(0)])
        self.assertEqual(self.route()["status"], "unknown")
        self.call("policy", auto_refresh=True)
        with patch("project_os.provider_usage.probe_subscriptions") as native:
            self.assertEqual(subscriptions.refresh_if_due(self.root, CODEX)["status"], "account_unknown")
            native.assert_not_called()
        row, = self.call("list")["items"]
        self.assertEqual((row["source"], row["windows"][0]["used_percent"]), ("manual", 100.0))
        with self.assertRaisesRegex(ValueError, "fields"):
            self.call("observe", provider=CODEX, account="primary", observed_at=time_at(),
                      windows=[], included_only=True)

    def test_account_alias_merges_same_evidence_across_hosts_and_never_sums_quotas(self):
        keys = [("account-one", "mac-one"), ("account-two", "mac-two")]
        for account, host in keys:
            self.observe(CODEX, account, [window(40)], host=host, trusted=True, included=True)
        self.observe(CLAUDE, "account-two", [window(80)], trusted=True, included=True)
        self.assertEqual(self.route()["status"], "unknown")
        self.call("alias", provider=CODEX, account="account-one", alias="account-two")
        duplicate = self.observe(CODEX, "account-two", [window(40)], host="mac-three", trusted=True, included=True)
        self.assertTrue(duplicate["duplicate"])
        history = self.call("history", provider=CODEX, account="account-two")
        self.assertEqual(history["account"], "account-one")
        observation, = history["items"]
        self.assertEqual(observation["hosts"], ["mac-one", "mac-three", "mac-two"])
        self.assertEqual(self.route()["remaining_percent"], 40)
        self.assertEqual(len(self.call("list")["items"]), 2)
        with self.assertRaises(ValueError):
            self.call("alias", provider=CODEX, account="separate-account", alias="account-two")

    def test_reset_and_staleness_never_invent_capacity(self):
        self.observe(CODEX, "account", [window(0, reset=200), window(0, key="secondary", reset=300)],
                     trusted=True, included=True)
        row = self.route()
        self.assertEqual(row["status"], "quota_exhausted")
        self.assertEqual(row["reset_at"], subscriptions._utc(time_at(300)))
        self.clock.return_value = time_at(300)
        self.assertEqual(self.route()["status"], "unknown")
        self.assertEqual(self.call("list")["items"][0]["status"], "stale")
        self.clock.return_value = time_at(450)
        self.observe(CODEX, "account", [window(30, reset=None)], at=450, trusted=True, included=True)
        self.call("policy", freshness_seconds=60)
        self.clock.return_value = time_at(510)
        self.assertEqual(self.route()["status"], "unknown")

    def test_headroom_complexity_and_authoritative_capacity(self):
        self.observe(CODEX, "account", [window(21), window(11, key="secondary")], trusted=True, included=True)
        self.assertEqual(self.route(estimated_percent=2)["status"], "insufficient_capacity")
        available = self.route(purpose="orchestrator", estimated_percent=2)
        self.assertEqual((available["status"], available["capacity"], available["headroom_percent"]),
                         ("available", 5, 11.0))
        self.call("policy", reserved_percent=11)
        self.assertEqual(self.route()["status"], "reserved_headroom")
        candidates = [{"provider": CODEX, "model": model, "account": "account", "complexity": level,
                       "estimated_percent": 2} for model, level in [("lite", "low"), ("full", "high")]]
        result = subscriptions.advise(self.root, candidates, complexity="high", purpose="orchestrator")
        self.assertEqual(result["selected"]["model"], "full")
        self.assertTrue(result["selected"]["automatic_eligible"])
        self.assertEqual(result["items"][0]["status"], "ineligible")
        self.set_settings(enabled=False)
        self.assertEqual(self.route()["status"], "ineligible")

    def test_partial_conflicting_and_model_specific_windows(self):
        self.observe(CLAUDE, "account", [window(70, key="current_session"), window(0, key="current_week_sonnet")],
                     trusted=True, included=True)
        self.assertEqual(self.route(CLAUDE, "claude-sonnet-4-6")["status"], "quota_exhausted")
        self.assertEqual(self.route(CLAUDE, "claude-haiku-4-5")["status"], "available")
        observed = {"trusted": True, "included": True}
        self.observe(CODEX, "account", [window(38), window(None, key="secondary")], **observed)
        self.assertEqual(self.route()["status"], "unknown")
        self.observe(CODEX, "account", [window(30)], **observed)
        self.assertEqual(self.route()["status"], "unknown")
        self.assertEqual(self.call("list")["items"][1]["provider_evidence"]["details"]["reason"],
                         "conflicting_observations")

    def test_refresh_only_explicit_and_keeps_unknown_paid_switch(self):
        native = codex_observation({"hasCredits": False, "unlimited": False}, used=72)
        with patch("project_os.provider_usage.probe_subscriptions", return_value=native) as adapter:
            with self.assertRaises(ValueError):
                self.call("refresh", provider=CODEX, account="account", enabled=False)
            adapter.assert_not_called()
            self.call("refresh", provider=CODEX, account="account", enabled=True)
            adapter.assert_called_once_with(CODEX, enabled=True, timeout_seconds=35)
        snapshot, = self.call("list")["items"]
        self.assertEqual(snapshot["windows"][0]["remaining_percent"], 28)
        self.assertEqual(self.route()["status"], "available")
        facts = snapshot["provider_evidence"]["details"]
        self.assertEqual((facts["credits_available"], facts["credits_unlimited"], facts["paid_usage_enabled"]),
                         (False, False, None))

    def test_codex_rejects_missing_or_paid_credit_facts_and_ineligible_plan(self):
        unavailable = {"hasCredits": False, "unlimited": False}
        rejected = [codex_observation(flags) for flags in (
            {"hasCredits": False}, {"unlimited": False}, {"hasCredits": True, "unlimited": False},
            {"hasCredits": False, "unlimited": True},
        )]
        rejected.append(codex_observation(unavailable, plan="business"))
        rejected.append(codex_observation(unavailable) | {"paid_usage_enabled": True})
        for index, native in enumerate(rejected):
            with self.subTest(case=index):
                account = f"fixture-{index}"
                with patch("project_os.provider_usage.probe_subscriptions", return_value=native):
                    self.call("refresh", provider=CODEX, account=account, enabled=True)
                self.assertEqual(self.route(account=account)["status"], "paid_or_unverified")
        with patch("project_os.provider_usage.probe_subscriptions", return_value=codex_observation(unavailable, used=100)):
            self.call("refresh", provider=CODEX, account="fixture-exhausted", enabled=True)
        self.assertEqual(self.route(account="fixture-exhausted")["status"], "quota_exhausted")

    def test_opt_in_automatic_refresh_after_reset_releases_quota_wait(self):
        self.observe(CLAUDE, "account", [window(0, key="current_session", reset=120)], trusted=True, included=True)
        self.assertEqual(self.route(CLAUDE)["status"], "quota_exhausted")
        self.call("policy", auto_refresh=True, refresh_interval_seconds=60)
        with patch("project_os.provider_usage.probe_subscriptions",
                   return_value=probe(CLAUDE, seconds=120, used=3)) as adapter:
            reply = subscriptions.refresh_if_due(self.root, CLAUDE)
            self.assertEqual(reply["status"], "not_due")
            self.assertEqual(reply["next_refresh_at"], subscriptions._utc(time_at(120)))
            adapter.assert_not_called()
            self.clock.return_value = time_at(120)
            self.assertEqual(self.route(CLAUDE)["status"], "unknown")
            self.assertEqual(subscriptions.refresh_if_due(self.root, CLAUDE)["status"], "refreshed")
            self.assertEqual(self.route(CLAUDE)["status"], "available")
            adapter.assert_called_once_with(CLAUDE, enabled=True, timeout_seconds=20)
            self.assertEqual(subscriptions.refresh_if_due(self.root, CLAUDE)["status"], "not_due")

    def test_automatic_refresh_is_durably_throttled_and_probes_outside_lock(self):
        self.observe(CLAUDE, "account", [], trusted=True)
        self.call("policy", auto_refresh=True, refresh_interval_seconds=60)
        entered, released = Event(), Event()

        def collecting(*args, **kwargs):
            entered.set()
            if not released.wait(5):
                raise TimeoutError("Quota fixture was not released")
            return probe(CLAUDE)

        with patch("project_os.provider_usage.probe_subscriptions", side_effect=collecting) as adapter:
            with ThreadPoolExecutor(max_workers=2) as executor:
                owner = executor.submit(subscriptions.refresh_if_due, self.root, CLAUDE)
                try:
                    self.assertTrue(entered.wait(5))
                    peer = executor.submit(subscriptions.refresh_if_due, self.root, CLAUDE).result(timeout=5)
                    self.assertEqual(peer["status"], "throttled")
                    self.assertEqual(self.route(CLAUDE)["status"], "unknown")
                finally:
                    released.set()
                self.assertEqual(owner.result(timeout=5)["status"], "refreshed")
            adapter.assert_called_once()

    def test_bad_input_preserves_state(self):
        for wrong in ([window(float("inf"))], [window(110)], [{"id": "x", "token": "synthetic"}]):
            with self.assertRaises(ValueError):
                self.observe(CODEX, "primary", wrong)
        with self.assertRaises(ValueError):
            self.observe(CODEX, "primary", [window(50)], at=1)
        self.assertEqual(self.call("list")["items"], [])
        self.assertEqual(self.call("policy", unknown="allow_pinned")["policy"]["unknown"], "allow_pinned")
        candidate = {"provider": CODEX, "account": "local", "model": "large", "complexity": "high", "pinned": True}
        result = subscriptions.advise(self.root, [candidate], complexity="high")
        self.assertEqual(result["status"], "pinned_unknown")
        self.assertFalse(result["selected"]["automatic_eligible"])


if __name__ == "__main__":
    unittest.main()
