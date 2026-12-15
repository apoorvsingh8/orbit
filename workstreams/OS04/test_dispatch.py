import json
import unittest

from workstreams.OS04.adapter import adapter_request
from workstreams.OS04.dispatch import (
    DispatchError,
    apply,
    conflicting_scopes,
    expired_leases,
    new_state,
    plan_dispatch,
    replay_accepted,
)


START = "2026-12-15T18:00:00Z"
MID = "2026-12-15T18:00:15Z"
DEADLINE = "2026-12-15T18:00:30Z"


def allow(task, agent):
    return True


def deny(task, agent):
    return False


def task(scope=None, *, status="pending", dependencies=(), capabilities=("python",)):
    return {
        "status": status,
        "dependencies": list(dependencies),
        "capabilities": list(capabilities),
        "scopes": [scope] if scope else [],
    }


class DispatchTests(unittest.TestCase):
    def setUp(self):
        self.state = new_state("project")
        self.tasks = {}
        self.events = []

    def operate(self, action, request_id, *, at=START, authorize=allow, **fields):
        command = {"request_id": request_id, "action": action, **fields}
        self.state, result = apply(self.state, self.tasks, command, at=at, authorize=authorize)
        self.events.append((at, command, json.loads(json.dumps(self.tasks))))
        return result

    def register(self, agent_id, *, scope="src", ref=None, capabilities=("python",),
                 enabled=True, provider="codex"):
        return self.operate(
            "register", f"register-{agent_id}", agent_id=agent_id, provider=provider,
            capabilities=list(capabilities), write_scopes=[scope], session_ref=ref,
            enabled=enabled,
        )

    def claim(self, task_id, agent_id, *, lease_id="lease-1", at=START, authorize=allow):
        return self.operate(
            "claim", f"claim-{lease_id}", task_id=task_id, agent_id=agent_id,
            lease_id=lease_id, lease_seconds=30, at=at, authorize=authorize,
        )

    def test_scope_overlap_is_boundary_aware_and_conservative(self):
        self.assertEqual(conflicting_scopes(["SRC"], ["src/app.py"]), [("SRC", "src/app.py")])
        self.assertEqual(conflicting_scopes(["."], ["src"]), [(".", "src")])
        self.assertEqual(conflicting_scopes(["src"], ["src2"]), [])
        self.assertTrue(conflicting_scopes(["café"], ["cafe\u0301/file"]))
        for invalid in ("/src", "../src", "src/../x", "src//file", "src/.", "C:/src",
                        ".git/config", ".PROJECT-OS/events"):
            with self.subTest(invalid=invalid), self.assertRaises(DispatchError):
                conflicting_scopes([invalid], [])

    def test_parallel_plan_prefers_reuse_and_respects_dependencies_and_scopes(self):
        self.register("a")
        self.register("b", ref="codex-thread-b")
        self.register("c")
        self.tasks = {
            "d": task("src/b"),
            "c": task("src/a", dependencies=["seed"]),
            "b": task("src/a/child"),
            "a": task("src/a"),
            "seed": task(status="completed"),
            "e": task("src/c", dependencies=["a"]),
        }
        observed = plan_dispatch(self.state, self.tasks, authorize=allow)
        self.assertEqual(
            [(p["task_id"], p["agent_id"], p["session_ref"]) for p in observed["assignments"]],
            [("a", "b", "codex-thread-b"), ("d", "a", None)],
        )
        self.assertEqual(observed["deferred"], {
            "b": "write_conflict", "c": "write_conflict", "e": "dependencies",
        })
        self.assertEqual(plan_dispatch(self.state, self.tasks, authorize=allow), observed)

    def test_plan_filters_provider_capability_scope_authorization_and_enablement(self):
        self.register("codex", scope="docs")
        self.register("disabled", scope=".", enabled=False)
        self.register("unskilled", scope=".", capabilities=["writing"])
        self.register("other", scope=".", provider="other", ref="session")
        self.tasks = {"task": task("src")}
        self.assertEqual(plan_dispatch(self.state, self.tasks, provider="codex", authorize=allow)
                         ["assignments"], [])
        self.assertEqual(plan_dispatch(self.state, self.tasks, authorize=deny)["assignments"], [])
        self.assertEqual(plan_dispatch(self.state, self.tasks, authorize=allow)
                         ["assignments"][0]["agent_id"], "other")
        with self.assertRaisesRegex(DispatchError, "unauthorized"):
            self.claim("task", "other", authorize=deny)

    def test_invalid_graph_rejected(self):
        self.tasks = {"a": task(dependencies=["b"])}
        with self.assertRaisesRegex(DispatchError, "unknown dependencies"):
            plan_dispatch(self.state, self.tasks, authorize=allow)
        self.tasks["b"] = task(dependencies=["a"])
        with self.assertRaisesRegex(DispatchError, "cycle"):
            plan_dispatch(self.state, self.tasks, authorize=allow)

    def test_claim_rechecks_readiness_agent_exclusivity_and_scope_under_lock(self):
        self.register("a")
        self.register("b")
        self.tasks = {
            "a": task("src/a"), "b": task("src/a/child"), "c": task("src/c"),
            "d": task("src/d", dependencies=["a"]),
        }
        with self.assertRaisesRegex(DispatchError, "not ready"):
            self.claim("d", "b", lease_id="d")
        self.claim("a", "a")
        for task_id, agent_id, message in [
            ("a", "b", "already claimed"), ("b", "b", "scope"), ("c", "a", "already claimed"),
        ]:
            with self.subTest(task_id=task_id, agent_id=agent_id):
                with self.assertRaisesRegex(DispatchError, message):
                    self.claim(task_id, agent_id, lease_id="lease-2")
        with self.assertRaisesRegex(DispatchError, "locked"):
            self.operate("register", "edit-a", agent_id="a", provider="codex")
        self.assertEqual(self.claim("c", "b", lease_id="lease-2")["status"], "active")

    def test_expiry_preserves_reservation_until_explicit_recovery(self):
        self.register("a", ref="session-a")
        self.register("b")
        self.tasks = {"a": task("src/a"), "b": task("src/a/child")}
        self.claim("a", "a")
        self.assertEqual(expired_leases(self.state, at=MID), [])
        self.assertEqual(expired_leases(self.state, at=DEADLINE), ["lease-1"])
        with self.assertRaisesRegex(DispatchError, "expired lease"):
            self.operate("recover", "recover", lease_id="lease-1", at=MID,
                         stop_evidence_ref="observations/stopped.md")
        with self.assertRaisesRegex(DispatchError, "scope"):
            self.claim("b", "b", lease_id="lease-2", at=DEADLINE)
        with self.assertRaisesRegex(DispatchError, "live lease"):
            self.operate("heartbeat", "late", lease_id="lease-1", agent_id="a",
                         lease_seconds=30, at=DEADLINE)
        self.operate("recover", "recover", lease_id="lease-1", at=DEADLINE,
                     stop_evidence_ref="observations/stopped.md")
        self.assertFalse(self.state["agents"]["a"]["enabled"])
        self.assertIsNone(self.state["agents"]["a"]["session_ref"])
        self.assertEqual(self.claim("a", "b", lease_id="lease-2", at=DEADLINE)["agent_id"], "b")

    def test_heartbeat_is_holder_bound_and_never_shortens_lease(self):
        self.register("a")
        self.tasks = {"a": task()}
        self.claim("a", "a")
        with self.assertRaisesRegex(DispatchError, "holder"):
            self.operate("heartbeat", "wrong", lease_id="lease-1", agent_id="b",
                         lease_seconds=30, at=MID)
        fields = {"lease_id": "lease-1", "agent_id": "a"}
        result = self.operate("heartbeat", "short", **fields, lease_seconds=1, at=MID)
        self.assertEqual(result["expires_at"], DEADLINE)
        result = self.operate("heartbeat", "extend", **fields, lease_seconds=30, at=MID)
        self.assertEqual(result["expires_at"], "2026-12-15T18:00:45Z")
        with self.assertRaisesRegex(DispatchError, "predates"):
            self.operate("heartbeat", "backdated", **fields, lease_seconds=30, at=START)

    def test_idempotent_retries_replay_original_result_without_mutating_current_state(self):
        self.register("a")
        self.tasks = {"a": task()}
        original = self.claim("a", "a")
        self.operate("release", "release", lease_id="lease-1", agent_id="a", at=MID,
                     stop_evidence_ref="observations/finished.md")
        retry = self.claim("a", "a", at=DEADLINE, authorize=deny)
        self.assertEqual(retry, original)
        self.assertEqual(self.state["leases"]["lease-1"]["status"], "released")
        retry["status"] = "modified"
        self.assertEqual(self.claim("a", "a"), original)
        with self.assertRaisesRegex(DispatchError, "different command"):
            self.claim("a", "different-agent")
        state = new_state("project")
        for at, command, tasks_at_event in self.events:
            state, _ = replay_accepted(state, tasks_at_event, command, at=at)
        self.assertEqual(json.loads(json.dumps(state)), self.state)

    def test_adapter_request_has_stable_target_across_provider_acknowledgement(self):
        self.register("a")
        self.register("b", ref="used-by-b")
        self.tasks = {"a": task("src/a")}
        self.claim("a", "a")
        with self.assertRaisesRegex(DispatchError, "assignment"):
            adapter_request(self.state, self.tasks, "lease-1", at=MID, authorize=allow)
        self.tasks["a"]["status"] = "assigned"
        first = adapter_request(self.state, self.tasks, "lease-1", at=MID, authorize=allow)
        self.assertIsNone(first["session_ref"])
        with self.assertRaisesRegex(DispatchError, "another agent"):
            self.operate("bind_session", "bind", lease_id="lease-1", agent_id="a",
                         session_ref="used-by-b", at=MID)
        self.operate("bind_session", "bind", lease_id="lease-1", agent_id="a",
                     session_ref="new-ref", at=MID)
        self.assertEqual(adapter_request(self.state, self.tasks, "lease-1", at=MID,
                                         authorize=allow), first)
        with self.assertRaisesRegex(DispatchError, "another session"):
            self.operate("bind_session", "rebind", lease_id="lease-1", agent_id="a",
                         session_ref="different-ref", at=MID)
        with self.assertRaisesRegex(DispatchError, "authorization"):
            adapter_request(self.state, self.tasks, "lease-1", at=MID, authorize=deny)
        with self.assertRaisesRegex(DispatchError, "live claim"):
            adapter_request(self.state, self.tasks, "lease-1", at=DEADLINE, authorize=allow)
        self.operate("release", "release", lease_id="lease-1", agent_id="a",
                     stop_evidence_ref="observations/finished.md", at=MID)
        self.tasks["a"]["status"] = "completed"
        self.tasks["next"] = task("src/a", dependencies=["a"])
        self.claim("next", "a", lease_id="lease-2", at=MID)
        self.tasks["next"]["status"] = "assigned"
        self.assertEqual(adapter_request(self.state, self.tasks, "lease-2", at=MID,
                                         authorize=allow)["session_ref"], "new-ref")


if __name__ == "__main__":
    unittest.main()
