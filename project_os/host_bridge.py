"""Translate service requests to the Codex CLI workstream adapter."""

from workstreams.OS04 import cli_adapter

from .service_store import ServiceJournal

REASONS = frozenset({
    "execution_not_authorized", "invalid_request", "invalid_runtime_directory",
    "dispatch_intent_already_exists", "dispatch_deadline_before_spawn", "worker_timeout",
    "worker_nonzero_exit", "worker_or_persistence_error", "completion_event_unverified",
    "final_review_missing", "review_artifact_unverified", "turn_completed",
    "invalid_provider_or_model", "codex_executable_missing", "codex_version_unrecognized",
    "chatgpt_login_unverified", "local_model_unverified", "capability_probe_failed",
    "isolated_subscription_unavailable",
})


STAGES = frozenset({"process_started", "cli_thread_started", "cli_turn_started", "review_verified"})
DIAGNOSTICS = frozenset({
    "invalid_cli_arguments", "cli_configuration_error", "model_unavailable", "subscription_auth_error",
    "subscription_rate_limited", "runtime_write_denied", "sandbox_initialization_error",
    "provider_transport_error",
})


class CodexBridge:
    def probe(self, workspace, spec):
        report = cli_adapter.probe(spec["provider"], spec["model"])
        return (spec["provider"], spec["model"]) if report["available"] is True else None

    def execute(self, workspace, spec, run_id):
        options = {}
        if ServiceJournal(workspace).config()["isolate_subscription_home"]:
            options["isolate_subscription_home"] = True
        if "_mission_artifact" in spec:
            from workstreams.OS04.mission_worker import execute

            artifact = spec["_mission_artifact"]
            request = {key: value for key, value in spec.items() if key != "_mission_artifact"}
            report = execute(workspace, request, run_id=run_id, artifact=artifact, authorized=True, **options)
        else:
            report = cli_adapter.run(workspace, spec, run_id=run_id, authorized=True, **options)
        outcome = {"completed": "completed", "blocked": "stopped"}.get(report["status"], "uncertain")
        reason = report.get("reason")
        result = {"run_id": report["run_id"], "outcome": outcome,
                  "reason": reason if isinstance(reason, str) and reason in REASONS
                  else "adapter_diagnostic_unavailable", "duration_seconds": report["duration_seconds"]}
        exit_code = report.get("exit_code")
        if reason == "worker_nonzero_exit" and type(exit_code) is int and -255 <= exit_code <= 255:
            result["exit_code"] = exit_code
        for key, allowed in (("execution_stage", STAGES), ("diagnostic", DIAGNOSTICS)):
            value = report.get(key)
            if isinstance(value, str) and value in allowed:
                result[key] = value
        if "result" in report:
            result["result"] = report["result"]
        if outcome == "stopped":
            result["actual"] = {"cost_microusd": 0, "wall_seconds": 0, "tokens": 0, "slots": 0}
        elif outcome == "completed" and report["usage"] is not None:
            result["tokens"] = report["usage"]["tokens"]
            result["actual"] = {"cost_microusd": 0, "wall_seconds": report["duration_seconds"],
                                "tokens": result["tokens"], "slots": 0}
        return result


adapter = CodexBridge()
