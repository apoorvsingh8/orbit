import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from workstreams.OS07.policy import (
    CredentialRef, Grant, Model, Principal, Request, Resources, Runtime,
    load_model_catalog, preflight, resource_shortfalls,
)


NOW = "2026-12-15T18:00:00Z"
ZERO = Resources(0, 0, 0, 0)
COST = Resources(10, 100, 10, 1)
ROOT = Path(__file__).resolve().parent


class PolicyTests(unittest.TestCase):
    def setUp(self):
        self.principal = Principal("p", "worker", "worker", ("workstreams/OS07",))
        self.runtime = Runtime({"shell"}, set(), set())
        self.request = Request(
            "request", "p", "worker", "workspace_write",
            write_paths=("workstreams/OS07/HANDOFF.md",),
        )

    def check(self, request=None, **overrides):
        kwargs = dict(
            principal=self.principal, runtime=self.runtime, limits=COST,
            committed=ZERO, estimate=ZERO, now=NOW,
        )
        kwargs.update(overrides)
        return preflight(request or self.request, **kwargs)

    def test_default_denial_and_principal_binding(self):
        for action in ("publish", "credential_value", "unknown", "assign"):
            with self.subTest(action=action):
                self.assertEqual(
                    self.check(replace(self.request, action=action)).reason,
                    "action_not_permitted",
                )
        self.assertEqual(
            self.check(replace(self.request, project_id="other")).reason,
            "principal_mismatch",
        )

    def test_write_scope_and_permission(self):
        self.assertEqual(self.check().status, "allowed")
        for path in ("workstreams/OS070/a", "workstreams/OS08/a"):
            with self.subTest(path=path):
                result = self.check(replace(self.request, write_paths=(path,)))
                self.assertEqual(result.reason, "write_scope_exceeded")
        observer = replace(self.principal, role="observer")
        self.assertEqual(self.check(principal=observer).status, "denied")
        self.assertEqual(self.check(replace(self.request, write_paths=())).reason, "write_paths_required")

    def test_path_validation_and_protected_metadata(self):
        for path in ("/outside", "a/../b", "a//b", "a/./b", "../b", ".", "a\\b", "a/"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                replace(self.request, write_paths=(path,))
        principal = replace(self.principal, write_scopes=(".",))
        for path in (".git/config", ".project-os/events/new.json", "nested/.git/config"):
            result = self.check(replace(self.request, write_paths=(path,)), principal=principal)
            self.assertEqual(result.reason, "protected_write_path")

    def test_capabilities_and_missing_estimate(self):
        request = replace(self.request, capabilities={"shell"})
        self.assertEqual(self.check(request).status, "allowed")
        self.assertEqual(self.check(replace(request, capabilities={"network"})).reason, "capability_unavailable")
        self.assertEqual(self.check(estimate=None).reason, "resource_estimate_required")
        self.assertEqual(self.check(replace(request, action="execute")).reason, "execution_slot_required")
        invalid = replace(request, action="observe")
        self.assertEqual(self.check(invalid).reason, "action_cannot_write_paths")

    def test_resource_counters_and_exact_boundary(self):
        self.assertEqual(resource_shortfalls(COST, ZERO, COST), ())
        self.assertEqual(
            resource_shortfalls(COST, Resources(1, 1, 1, 1), COST),
            ("cost_microusd", "tokens", "wall_seconds", "slots"),
        )
        self.assertEqual(self.check(estimate=COST, committed=COST).reason, "resource_limit_exceeded")
        self.assertEqual(self.check(estimate=COST).status, "allowed")
        for bad in (-1, True, 1.0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Resources(bad, 0, 0, 0)

    def test_routing_filters_capability_cost_availability_and_credential(self):
        ref = CredentialRef("env", "PROJECT_OS_MODEL_ALIAS")
        cheap = Model("cheap", "codex", "standard", {"reason"}, Resources(1, 100, 10, 1))
        advanced = Model("advanced", "portable-adapter", "advanced", {"reason"}, COST, ref)
        runtime = replace(self.runtime, available_model_ids={"cheap", "advanced"})
        request = replace(
            self.request, action="execute", minimum_model_class="advanced",
            capabilities={"shell"}, model_capabilities={"reason"},
        )
        kwargs = dict(estimate=None, models=(cheap, advanced))
        self.assertEqual(self.check(request, runtime=runtime, **kwargs).reason, "no_ready_model")
        ready = replace(runtime, ready_credentials={ref})
        decision = self.check(request, runtime=ready, **kwargs)
        self.assertEqual((decision.status, decision.model_id), ("allowed", "advanced"))
        self.assertNotIn(ref.ref, json.dumps(decision.as_record()))
        self.assertEqual(
            self.check(request, runtime=ready, committed=Resources(1, 0, 0, 0), **kwargs).reason,
            "resource_limit_exceeded",
        )
        self.assertEqual(
            self.check(request, runtime=replace(ready, capabilities=set()), **kwargs).reason,
            "capability_unavailable",
        )
        standard = replace(request, minimum_model_class="standard")
        self.assertEqual(self.check(standard, runtime=ready, **kwargs).model_id, "cheap")

    def test_routing_is_deterministic_and_favors_unescalated_model(self):
        model = Model("b", "codex", "standard", {"reason"}, COST)
        a_model = replace(model, id="a")
        escalation = replace(
            model, id="c", requires_approval=True, estimate=Resources(0, 1, 1, 1),
        )
        request = replace(self.request, action="execute", minimum_model_class="standard")
        runtime = replace(self.runtime, available_model_ids={"a", "b", "c"})
        for models in ((model, a_model, escalation), (escalation, model, a_model)):
            self.assertEqual(self.check(request, runtime=runtime, estimate=None, models=models).model_id, "a")
        result = self.check(request, runtime=runtime, estimate=None, models=(model, model))
        self.assertEqual(result.reason, "duplicate_model_id")

    def test_approval_requires_exact_operation_authority_and_freshness(self):
        principal = replace(self.principal, role="operator")
        request = replace(self.request, action="destructive_write", operation_digest="a" * 64)
        kwargs = dict(principal=principal, authorized_approvers={"owner", "worker"})
        pending = self.check(request, **kwargs)
        self.assertEqual(pending.status, "approval_required")
        grant = Grant(pending.fingerprint, "owner", "2026-12-15T17:30:00Z", "2026-12-15T18:30:00Z")
        self.assertEqual(self.check(request, grant=grant, **kwargs).reason, "approval_verified")
        for changed in (
            replace(request, id="other"),
            replace(request, task_id="other"),
            replace(request, operation_digest="b" * 64),
            replace(request, write_paths=("workstreams/OS07/other",)),
        ):
            self.assertEqual(self.check(changed, grant=grant, **kwargs).status, "approval_required")
        self.assertEqual(self.check(request, grant=grant, estimate=COST, **kwargs).status, "approval_required")
        for invalid in (replace(grant, approver_id="worker"), replace(grant, approver_id="unknown")):
            self.assertEqual(self.check(request, grant=invalid, **kwargs).status, "approval_required")
        for now in ("2026-12-15T18:30:00Z", "2026-12-15T17:00:00Z"):
            self.assertEqual(self.check(request, grant=grant, now=now, **kwargs).status, "approval_required")
        self.assertEqual(
            self.check(request, grant=grant, committed=Resources(11, 0, 0, 0), **kwargs).status, "blocked"
        )
        self.assertEqual(self.check(request, grant=grant).status, "denied")

    def test_external_target_and_operation_digest_required(self):
        request = Request("remote", "p", "worker", "network_read")
        self.assertEqual(self.check(request).reason, "target_required")
        target = replace(request, target_id="catalog")
        self.assertEqual(self.check(target).reason, "operation_digest_required")
        self.assertEqual(self.check(replace(target, operation_digest="d" * 64)).status, "approval_required")

    def test_adapter_change_invalidates_model_approval(self):
        model = Model("remote", "adapter-a", "standard", set(), COST, requires_approval=True)
        request = replace(
            self.request, action="execute", minimum_model_class="standard",
            operation_digest="a" * 64,
        )
        kwargs = dict(
            runtime=replace(self.runtime, available_model_ids={"remote"}),
            estimate=None, authorized_approvers={"owner"},
        )
        pending = self.check(request, models=(model,), **kwargs)
        grant = Grant(pending.fingerprint, "owner", NOW, "2026-12-15T18:15:00Z")
        self.assertEqual(self.check(request, models=(model,), grant=grant, **kwargs).status, "allowed")
        changed = replace(model, adapter_id="adapter-b")
        self.assertEqual(self.check(request, models=(changed,), grant=grant, **kwargs).status, "approval_required")

    def test_catalog_rejects_inline_credential_fields_and_duplicate_keys(self):
        path = ROOT / "models.example.yaml"
        models = load_model_catalog(path)
        self.assertEqual(models[0].id, "codex-session")
        example = json.loads(path.read_text(encoding="utf-8"))
        example["models"][0]["credential"] = {
            "provider": "env", "ref": "EXAMPLE_ALIAS", "value": "invalid fixture",
        }
        with tempfile.TemporaryDirectory(dir=ROOT) as directory:
            fixture = Path(directory) / "catalog.yaml"
            fixture.write_text(json.dumps(example), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "^invalid model catalog$"):
                load_model_catalog(fixture)
            fixture.write_text('{"schema_version":1,"schema_version":1,"models":[]}', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_model_catalog(fixture)

    def test_rejects_invalid_timestamps_and_credential_references(self):
        with self.assertRaises(ValueError):
            self.check(now="2026-12-15T18:00:00+00:00")
        with self.assertRaises(ValueError):
            Grant("a" * 64, "owner", NOW, "2026-12-15T19:00:01Z")
        with self.assertRaises(ValueError):
            CredentialRef("env", "alias=value")


if __name__ == "__main__":
    unittest.main()
