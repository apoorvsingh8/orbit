import hashlib
import multiprocessing
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from project_os.service_store import ServiceJournal
from project_os.store import Store, encode
from workstreams.OS04.cli_adapter import _configuration
from workstreams.OS07.ledger import (
    ZERO, LedgerRejected, Resources, admit, budget_totals, check_capacity,
    committed_totals, ledger_from_queue, new_ledger, reserve, settle, settle_run,
    spec_digest,
)


NOW = "2026-12-15T18:00:00Z"
FUTURE = "2099-12-15T18:00:00Z"
LIMIT = Resources(0, 200, 120, 1)
ESTIMATE = {"cost_microusd": 0, "tokens": 100, "wall_seconds": 45, "slots": 1}
HERE = Path(__file__).resolve().parent


def queue_spec(key="item"):
    return {
        "schema_version": 1, "id": key, "task": f"task-{key}", "claim": f"claim-{key}",
        "instruction": "Réviser les fichiers", "provider": "ollama", "model": "local",
        "timeout_seconds": 45, "estimate": dict(ESTIMATE),
    }


def local_admission(ledger, spec, **overrides):
    kwargs = {
        "mode": "execute", "spec": spec, "approved_digest": spec_digest(spec),
        "approval_expires": FUTURE, "now": NOW,
        "task": {
            "id": spec["task"], "status": "assigned", "scopes": [],
            "assignment": {"claim": spec["claim"]},
        },
        "verified_backend": ("ollama", "local"), "run_id": f"run-{spec['id']}",
    }
    return admit(ledger, LIMIT, **(kwargs | overrides))


def attempt(journal, key):
    def choose(items):
        row = items[key]
        proposal = local_admission(
            ledger_from_queue(items), row["spec"],
            approved_digest=row["digest"], approval_expires=row["expires"],
        )
        return "dispatching", {
            "id": key, "run_id": proposal[key]["run_id"], "reservation": proposal[key],
        }

    return journal.update(choose)


def race_worker(root, key, barrier, results):
    try:
        barrier.wait(timeout=10)
        attempt(ServiceJournal(root), key)
        results.put((key, "committed", ()))
    except LedgerRejected as exc:
        results.put((key, exc.reason, exc.dimensions))
    except Exception as exc:
        results.put((key, type(exc).__name__, (str(exc),)))


def commit_then_exit(root, key):
    attempt(ServiceJournal(root), key)
    os._exit(17)


class LedgerTests(unittest.TestCase):
    def test_all_dimensions_exact_boundary_and_unmodified_input(self):
        full = Resources(1, 10, 10, 1)
        initial = new_ledger()
        result = reserve(initial, full, "item", full)
        self.assertEqual(initial, {})
        self.assertEqual(budget_totals(result), (ZERO, full))
        with self.assertRaises(LedgerRejected) as error:
            check_capacity(full, full, full)
        self.assertEqual(error.exception.dimensions, ("cost_microusd", "tokens", "wall_seconds", "slots"))

    def test_actual_overage_releases_slot_and_retains_charge(self):
        estimate = Resources(**ESTIMATE)
        initial = reserve(new_ledger(), LIMIT, "run", estimate)
        actual = Resources(0, 201, 18, 1)
        result = settle(initial, "run", actual)
        self.assertEqual(committed_totals(result), Resources(0, 201, 18, 0))
        self.assertIs(settle(result, "run", actual), result)
        self.assertIsNone(initial["run"]["actual"])
        with self.assertRaisesRegex(LedgerRejected, "settlement_conflict"):
            settle(result, "run", ZERO)
        with self.assertRaisesRegex(LedgerRejected, "reservation_replayed"):
            reserve(result, LIMIT, "run", estimate)
        with self.assertRaisesRegex(LedgerRejected, r"resource_limit_exceeded \(tokens\)"):
            reserve(result, LIMIT, "another", estimate)

    def test_exact_approval_matches_root_digest_and_rejects_altered_effects(self):
        original = queue_spec()
        approval = spec_digest(original)
        self.assertEqual(approval, hashlib.sha256(encode(original).encode("utf-8")).hexdigest())
        for spec in (
            original | {"instruction": "different instruction"},
            original | {"estimate": ESTIMATE | {"tokens": 101}},
            original | {"timeout_seconds": 20},
        ):
            with self.subTest(spec=spec):
                with self.assertRaisesRegex(LedgerRejected, "approval_digest_mismatch"):
                    local_admission({}, spec, approved_digest=approval)

    def test_fail_closed_gates(self):
        spec = queue_spec()
        for changes, expected in (
            ({"mode": "monitor"}, "execution_mode_required"),
            ({"mode": None}, "execution_mode_required"),
            ({"approval_expires": NOW}, "approval_expired"),
            ({"approval_expires": None}, "invalid_approval_or_spec"),
            ({"verified_backend": None}, "backend_unverified"),
            ({"verified_backend": ("ollama", "other")}, "backend_unverified"),
            ({"task": {"id": spec["task"], "status": "pending"}}, "active_claim_mismatch"),
            ({"task": {"id": spec["task"], "status": "assigned", "scopes": ["."],
                       "assignment": {"claim": spec["claim"]}}}, "read_only_claim_required"),
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(LedgerRejected, expected):
                    local_admission({}, spec, **changes)
        for changes, expected in (
            ({"provider": "cloud"}, "zero_cost_provider_required"),
            ({"estimate": ESTIMATE | {"cost_microusd": 1}}, "zero_cost_provider_required"),
            ({"estimate": ESTIMATE | {"tokens": 0}}, "positive_tokens_and_one_slot_required"),
            ({"estimate": ESTIMATE | {"slots": 0}}, "positive_tokens_and_one_slot_required"),
            ({"timeout_seconds": 46}, "runtime_estimate_below_timeout"),
        ):
            with self.subTest(changes=changes):
                with self.assertRaisesRegex(LedgerRejected, expected):
                    local_admission({}, spec | changes)

    def test_adapter_model_names_and_strict_execution_ids(self):
        accepted = (
            ("ollama", "gemma3:4b"),
            ("lmstudio", "namespace/model"),
            ("ollama", "namespace/model:tag"),
            ("lmstudio", "a" * 150),
        )
        rejected = (
            ("ollama", "model:cloud"),
            ("lmstudio", "namespace/../model"),
            ("lmstudio", "/model"),
            ("lmstudio", "model name"),
            ("lmstudio", "a" * 151),
        )
        for provider, model in accepted:
            with self.subTest(provider=provider, model=model):
                self.assertTrue(_configuration(provider, model))
                spec = queue_spec() | {"provider": provider, "model": model}
                self.assertIn(spec["id"], local_admission({}, spec, verified_backend=(provider, model)))
        for provider, model in rejected:
            with self.subTest(provider=provider, model=model):
                self.assertFalse(_configuration(provider, model))
                spec = queue_spec() | {"provider": provider, "model": model}
                with self.assertRaisesRegex(LedgerRejected, "invalid_queue_spec"):
                    local_admission({}, spec, verified_backend=(provider, model))
        for field in ("id", "task", "claim"):
            with self.subTest(field=field):
                with self.assertRaisesRegex(LedgerRejected, "invalid_queue_spec"):
                    local_admission({}, queue_spec() | {field: "namespace/model:tag"})
        with self.assertRaisesRegex(LedgerRejected, "invalid_run_id"):
            local_admission({}, queue_spec(), run_id="namespace/model:tag")

    def test_subscription_requires_opt_in_and_verified_non_metered_route(self):
        for provider, model in (("codex-subscription", "fixture"), ("claude-subscription", "claude-fixture-v1")):
            with self.subTest(provider=provider):
                spec = queue_spec() | {"provider": provider, "model": model}
                backend = (provider, model)
                for permission in (False, 1, "true"):
                    with self.assertRaisesRegex(LedgerRejected, "subscription_disabled"):
                        local_admission({}, spec, allow_subscription=permission, verified_backend=backend)
                for mismatch in (("ollama", model), (provider, "other-model"), None):
                    with self.assertRaisesRegex(LedgerRejected, "backend_unverified"):
                        local_admission({}, spec, allow_subscription=True, verified_backend=mismatch)
                with self.assertRaisesRegex(LedgerRejected, "zero_cost_provider_required"):
                    paid = spec | {"estimate": spec["estimate"] | {"cost_microusd": 1}}
                    local_admission({}, paid, allow_subscription=True, verified_backend=backend)
                with self.assertRaisesRegex(LedgerRejected, "approval_digest_mismatch"):
                    changed = spec | {"model": "changed-model"}
                    local_admission({}, changed, allow_subscription=True,
                                    approved_digest=spec_digest(spec), verified_backend=(provider, "changed-model"))
                ledger = local_admission({}, spec, allow_subscription=True, verified_backend=backend)
                self.assertEqual(list(ledger), [spec["id"]])

    def test_repeated_approval_run_id_and_unsettled_claim(self):
        spec = queue_spec()
        ledger = local_admission({}, spec)
        with self.assertRaisesRegex(LedgerRejected, "dispatch_replayed"):
            local_admission(ledger, spec, run_id="another-run")
        with self.assertRaisesRegex(LedgerRejected, "dispatch_replayed"):
            local_admission(ledger, queue_spec("other"), run_id="run-item")
        with self.assertRaisesRegex(LedgerRejected, "claim_run_unresolved"):
            local_admission(ledger, spec | {"id": "alternate"})
        with self.assertRaisesRegex(LedgerRejected, "run_identity_mismatch"):
            settle_run(ledger, spec["id"], "wrong-run", ZERO)
        result = settle_run(ledger, spec["id"], "run-item", ZERO)
        with self.assertRaisesRegex(LedgerRejected, "dispatch_replayed"):
            local_admission(result, spec, run_id="another-run")

    def test_replay_rejects_terminal_run_with_missing_actual(self):
        spec = queue_spec()
        row = {
            "status": "stopped", "spec": spec, "digest": spec_digest(spec), "run_id": "run-item",
            "reservation": local_admission({}, spec)["item"],
        }
        with self.assertRaisesRegex(LedgerRejected, "verified_usage_required"):
            ledger_from_queue({"item": row})


class JournalTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory(dir=HERE)
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        Store(self.root).transact(lambda _: ("project.created", {"id": "project"}), creating=True)
        self.journal = ServiceJournal(self.root)
        self.process_context = multiprocessing.get_context("spawn")

    def queue(self, key):
        spec = queue_spec(key)
        sha = spec_digest(spec)
        self.journal.update(lambda _: ("queued", {"id": key, "spec": spec, "digest": sha}))
        self.journal.update(lambda _: ("approved", {"id": key, "digest": sha, "expires": FUTURE}))

    def concurrent_dispatch(self, *keys):
        barrier = self.process_context.Barrier(len(keys))
        results = self.process_context.Queue()
        children = [
            self.process_context.Process(target=race_worker, args=(self.root, key, barrier, results))
            for key in keys
        ]
        self.addCleanup(results.close)
        for child in children:
            child.start()
            self.addCleanup(child.close)
            self.addCleanup(self.stop, child)
        rows = [results.get(timeout=15) for _ in children]
        for child in children:
            child.join(10)
            self.assertEqual(child.exitcode, 0)
        return rows

    @staticmethod
    def stop(child):
        if child.is_alive():
            child.kill()
            child.join(5)

    def test_cross_process_race_for_one_slot(self):
        self.queue("first")
        self.queue("second")
        results = self.concurrent_dispatch("first", "second")
        self.assertCountEqual([entry[1:] for entry in results], [
            ("committed", ()), ("resource_limit_exceeded", ("slots",)),
        ])
        sequence, queue = self.journal.replay()
        self.assertEqual(sequence, 5)
        ledger = ledger_from_queue(queue)
        self.assertEqual(len(ledger), 1)
        self.assertEqual(budget_totals(ledger), (ZERO, Resources(**ESTIMATE)))

    def test_cross_process_race_for_one_approval(self):
        self.queue("item")
        results = self.concurrent_dispatch("item", "item")
        self.assertCountEqual([entry[1:] for entry in results], [
            ("committed", ()), ("dispatch_replayed", ()),
        ])
        self.assertEqual(self.journal.replay()[0], 3)

    def test_abrupt_process_exit_restart_and_verified_settlement(self):
        self.queue("first")
        self.queue("second")
        child = self.process_context.Process(target=commit_then_exit, args=(self.root, "first"))
        child.start()
        self.addCleanup(child.close)
        self.addCleanup(self.stop, child)
        child.join(15)
        self.assertEqual(child.exitcode, 17)
        fresh = ServiceJournal(self.root)
        fresh.update(lambda _: ("uncertain", {"id": "first", "run_id": "run-first"}))
        with self.assertRaisesRegex(LedgerRejected, r"resource_limit_exceeded \(slots\)"):
            attempt(fresh, "second")
        with self.assertRaisesRegex(LedgerRejected, "dispatch_replayed"):
            attempt(fresh, "first")
        actual = Resources(0, 40, 12, 1)

        def verify_and_settle(items):
            proposal = settle_run(ledger_from_queue(items), "first", "run-first", actual)
            return "stopped", {
                "id": "first", "run_id": "run-first", "reservation": proposal["first"],
            }

        fresh.update(verify_and_settle)
        attempt(ServiceJournal(self.root), "second")
        _, queue = ServiceJournal(self.root).replay()
        self.assertEqual(budget_totals(ledger_from_queue(queue)), (
            Resources(0, 40, 12, 0), Resources(**ESTIMATE),
        ))


if __name__ == "__main__":
    unittest.main()
