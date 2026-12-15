"""Offline tests through the actual v4 worker subprocess and result path."""

from hashlib import sha256
import json
from pathlib import Path
import stat
import sys
import tempfile
import unittest

from workstreams.OS04.mission_worker import execute, plan_assignments


_WORKER = r"""
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
if "--version" in args:
    print("codex-cli 0.173.0")
elif args[-2:] == ["login", "status"]:
    print("Logged in using ChatGPT")
else:
    root = Path.cwd()
    assert root == Path(args[args.index("--cd") + 1])
    assert root.parent == Path(os.environ["TMPDIR"])
    assert [path.name for path in root.iterdir()] == [".project-os-mission-root"]
    assert args[args.index("--sandbox") + 1] == "read-only"
    assert args[args.index("--model") + 1] == "fixture-model"
    assert "project_doc_max_bytes=0" in args
    assert 'project_root_markers=[".project-os-mission-root"]' in args
    instruction = sys.stdin.read()
    assert instruction == "Return the approved fixture candidate."
    (root / "local-side-effect.txt").write_text("temporary fake worker side effect")
    print(json.dumps({"type": "turn.started"}))
    print(json.dumps({"type": "item.completed", "item": {
        "type": "agent_message", "text": '{"summary": "Private candidate – exact bytes"}\n',
    }}))
    print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 35, "output_tokens": 9}}))
"""


def _task(*, status="pending", dependencies=(), capabilities=(), scopes=(), agent=None):
    return {
        "status": status, "dependencies": list(dependencies), "capabilities": list(capabilities),
        "scopes": list(scopes), "assignment": {"agent": agent} if agent is not None else None,
    }


def _job(job, artifact, **options):
    return {"id": job, "task": job, "artifact": artifact, "provider": "codex-subscription", **options}


class AssignmentTests(unittest.TestCase):
    def setUp(self):
        self.state = {
            "tasks": {"a": _task(), "b": _task(capabilities=["review"]), "c": _task()},
            "agents": {
                "general": {"id": "general", "provider": "codex", "capabilities": [], "scopes": ["docs"]},
                "review": {"id": "review", "provider": "codex", "capabilities": ["review"],
                           "scopes": ["docs"]},
                "outside": {"id": "outside", "provider": "codex", "capabilities": ["review"],
                            "scopes": ["elsewhere"]},
                "disabled": {"id": "disabled", "provider": "codex", "capabilities": ["review"],
                             "scopes": ["docs"], "enabled": False},
                "alternate": {"id": "alternate", "provider": "other", "capabilities": ["review"],
                              "scopes": ["docs"]},
            },
        }

    def test_parallel_batch_reserves_the_scarce_worker_and_is_input_order_independent(self):
        jobs = [_job("a", "docs/a.md"), _job("b", "docs/b.md"), _job("c", "docs/c.md")]
        result = plan_assignments(self.state, jobs, authorize=lambda job, agent: True)
        self.assertEqual([(row["job"], row["agent"]) for row in result["assignments"]],
                         [("b", "review"), ("a", "general")])
        self.assertEqual(result["deferred"], {"c": "no_available_authorized_agent"})
        self.assertEqual(plan_assignments(self.state, reversed(jobs), authorize=lambda *args: True),
                         result)

    def test_dependencies_and_active_claims_survive_parallel_planning(self):
        self.state["tasks"]["parent"] = _task(status="assigned", agent="review", scopes=["docs/active"])
        self.state["tasks"]["a"] = _task(dependencies=["parent"])
        jobs = [_job("a", "docs/a.md"), _job("b", "docs/b.md"), _job("c", "docs/ACTIVE/result.md")]
        result = plan_assignments(self.state, jobs, authorize=lambda *args: True)
        self.assertEqual(result["assignments"], [])
        self.assertEqual(result["deferred"], {
            "a": "dependencies_incomplete", "b": "no_available_authorized_agent",
            "c": "artifact_conflict",
        })
        self.state["tasks"]["parent"]["status"] = "completed"
        self.assertEqual(len(plan_assignments(self.state, jobs, authorize=lambda *args: True)
                             ["assignments"]), 2)

    def test_approved_pool_exact_agent_and_publication_reservations_are_enforced(self):
        jobs = [
            _job("a", "docs/a.md", agent="review", eligible_agents=["general"]),
            _job("b", "docs/b.md", eligible_agents=["review"]),
            _job("c", "docs/archive"),
        ]
        result = plan_assignments(
            self.state, jobs, authorize=lambda job, agent: job["id"] != "b",
            reserved_paths=["docs/archive/child.txt"],
        )
        self.assertEqual(result["assignments"], [])
        self.assertEqual(result["deferred"], {
            "a": "no_available_authorized_agent", "b": "no_available_authorized_agent",
            "c": "artifact_conflict",
        })

    def test_only_one_assignment_is_proposed_for_the_same_task(self):
        jobs = [_job("a", "docs/a.md"), {**_job("c", "docs/c.md"), "task": "a"}]
        result = plan_assignments(self.state, jobs, authorize=lambda *args: True)
        self.assertEqual([row["job"] for row in result["assignments"]], ["a"])
        self.assertEqual(result["deferred"], {"c": "task_already_selected"})


class ExecutionTests(unittest.TestCase):
    def setUp(self):
        fixture = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(fixture.cleanup)
        self.workspace = Path(fixture.name).resolve()
        self.runtime = self.workspace / ".project-os" / "service"
        self.runtime.mkdir(parents=True)
        self.worker = self.workspace / "codex-fixture"
        self.worker.write_text(f"#!{sys.executable}\n{_WORKER}", encoding="utf-8")
        self.worker.chmod(0o700)
        self.spec = {"id": "attempt-1", "task": "produce", "claim": "1",
                     "provider": "codex-subscription", "model": "fixture-model",
                     "timeout_seconds": 5, "instruction": "Return the approved fixture candidate."}

    def invoke(self, artifact="docs/result.json", *, authorized=True):
        return execute(self.workspace, self.spec, run_id="run-1", artifact=artifact,
                       authorized=authorized, executable=self.worker)

    def test_artifact_is_private_exact_and_replay_fences_worker(self):
        result = self.invoke()
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["usage"]["tokens"], 44)
        review = self.runtime / result["result"]["path"]
        expected = '{"summary": "Private candidate – exact bytes"}\n'.encode("utf-8")
        self.assertEqual(review.read_bytes(), expected)
        self.assertEqual(stat.S_IMODE(review.stat().st_mode), 0o600)
        self.assertEqual(result["result"]["sha256"], sha256(expected).hexdigest())
        self.assertNotIn("Private candidate", json.dumps(result))
        self.assertFalse((self.workspace / "docs").exists())
        self.assertFalse(list(self.runtime.glob("codex-run-*")))
        self.assertFalse((self.workspace / "local-side-effect.txt").exists())
        self.assertEqual(self.invoke()["reason"], "dispatch_intent_already_exists")

    def test_opt_in_and_scope_path_validation_precede_dispatch(self):
        self.assertEqual(self.invoke(authorized=False)["reason"], "execution_not_authorized")
        for path in ("../escape", "/tmp/escape", "docs/.project-os/output", "docs//result"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.invoke(artifact=path)
        self.assertEqual(list(self.runtime.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
