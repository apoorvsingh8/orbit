"""Translate service requests and restrict provider diagnostics to safe fields."""

from workstreams.OS04 import cli_adapter

from .providers import CLAUDE_SUBSCRIPTION
from .service_store import ServiceJournal

REASONS = frozenset({
    "execution_not_authorized", "invalid_request", "invalid_runtime_directory",
    "dispatch_intent_already_exists", "dispatch_deadline_before_spawn", "worker_timeout",
    "worker_nonzero_exit", "worker_or_persistence_error", "completion_event_unverified",
    "final_review_missing", "review_artifact_unverified", "turn_completed",
    "invalid_provider_or_model", "codex_executable_missing", "codex_version_unrecognized",
    "chatgpt_login_unverified", "local_model_unverified", "capability_probe_failed",
    "isolated_subscription_unavailable",
    "claude_executable_missing", "claude_isolation_unavailable", "claude_managed_configuration_present",
    "claude_version_unrecognized", "claude_max_login_unverified", "claude_usage_credits_unverified",
    "claude_model_mismatch", "claude_model_unverified", "codex_model_rerouted",
})


STAGES = frozenset({"process_started", "cli_thread_started", "cli_turn_started", "review_verified"})
DIAGNOSTICS = frozenset({
    "invalid_cli_arguments", "cli_configuration_error", "model_unavailable", "subscription_auth_error",
    "subscription_rate_limited", "runtime_write_denied", "sandbox_initialization_error",
    "provider_transport_error", "cli_app_server_start_failed", "cli_thread_start_failed",
    "cli_turn_start_failed", "cli_prompt_unreadable",
})


def backend_for(provider):
    if provider == CLAUDE_SUBSCRIPTION:
        from workstreams.OS04 import claude_adapter

        return claude_adapter
    if provider in {"ollama", "lmstudio"}:
        from workstreams.OS04 import local_adapter

        return local_adapter
    return cli_adapter


class ProviderBridge:
    def probe(self, workspace, spec):
        options = {}
        if spec["provider"] == CLAUDE_SUBSCRIPTION:
            options["usage_credits_disabled"] = ServiceJournal(workspace).config()["claude_usage_credits_disabled"]
        report = backend_for(spec["provider"]).probe(spec["provider"], spec["model"], **options)
        return (spec["provider"], spec["model"]) if report["available"] is True else None

    def execute(self, workspace, spec, run_id):
        options = {}
        config = ServiceJournal(workspace).config()
        if spec["provider"] == CLAUDE_SUBSCRIPTION:
            options["usage_credits_disabled"] = config["claude_usage_credits_disabled"]
        elif spec["provider"] == "codex-subscription" and config["isolate_subscription_home"]:
            options["isolate_subscription_home"] = True
        if "_mission_artifact" in spec:
            from workstreams.OS04.mission_worker import execute

            artifact = spec["_mission_artifact"]
            request = {key: value for key, value in spec.items() if key != "_mission_artifact"}
            report = execute(workspace, request, run_id=run_id, artifact=artifact, authorized=True, **options)
        else:
            report = backend_for(spec["provider"]).run(workspace, spec, run_id=run_id, authorized=True, **options)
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


CodexBridge = ProviderBridge
adapter = ProviderBridge()
