"""Run a bounded candidate-only Claude Code turn using native Pro or Max sign-in."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time

from .cli_adapter import _RUN_ID, _binary, _metadata, _reserve, _stop, _write_review


PROVIDER = "claude-subscription"
_VERSION = re.compile(r"(\d+\.\d+\.\d+) \(Claude Code\)")
_MODEL = re.compile(r"claude-[a-z]+-(?:[a-z]+-)*[0-9]+(?:-[0-9]+)*\Z")
_SAFE_FLAGS = ("--safe-mode", "--setting-sources", "")
_COMMAND_FLAGS = (
    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
    "--tools", "", "--no-chrome", "--disable-slash-commands",
    "--no-session-persistence", "--permission-mode", "dontAsk",
    "--max-turns", "1", "--prompt-suggestions", "false",
    "--input-format", "text", "--output-format", "json", "-p",
)
_SETTINGS = {
    "disableAllHooks": True,
    "disableClaudeAiConnectors": True,
    "autoMemoryEnabled": False,
    "fallbackModel": [],
}


def _valid_route(provider, model):
    return provider == PROVIDER and isinstance(model, str) and len(model) <= 150 and _MODEL.fullmatch(model)


def _child_env(home, scratch):
    import pwd

    return {
        "PATH": "/usr/bin:/bin",
        "HOME": str(home),
        "USER": pwd.getpwuid(os.geteuid()).pw_name,
        "TMPDIR": str(scratch),
        "LANG": "en_US.UTF-8",
        "DISABLE_AUTOUPDATER": "1",
        "DISABLE_ERROR_REPORTING": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
        "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
        "CLAUDE_CODE_SKIP_PROMPT_HISTORY": "1",
        "CLAUDE_CODE_DISABLE_ATTACHMENTS": "1",
        "CLAUDE_CODE_DISABLE_FAST_MODE": "1",
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
        "DISABLE_AUTO_COMPACT": "1",
    }


def _isolated_runtime(scratch):
    guard = Path("/usr/bin/sandbox-exec")
    if sys.platform != "darwin" or not guard.is_file():
        return None
    writable = json.dumps(str(scratch), ensure_ascii=False)
    profile = "(version 1)(allow default)(deny file-write*)" \
              f'(allow file-write* (subpath {writable}) (literal "/dev/null"))'
    return [str(guard), "-p", profile]


def _managed_configuration_present(home):
    # Safe mode still respects administrator configuration. Decline local policy
    # that could reintroduce managed MCP, hooks, credential helpers or routing.
    policy = Path("/Library/Application Support/ClaudeCode")
    candidates = [policy / item for item in ("managed-settings.json", "managed-mcp.json", "managed-settings.d")]
    preferences = Path("/Library/Managed Preferences")
    candidates.extend((preferences / "com.anthropic.claudecode.plist",
                       preferences / home.name / "com.anthropic.claudecode.plist"))
    return any(os.path.lexists(path) for path in candidates)


def _probe(binary, provider, model, *, scratch, timeout, usage_credits_disabled):
    if not _valid_route(provider, model):
        return _auth_report(provider, "invalid_provider_or_model")
    # Authentication does not prove the account's extra-usage policy.
    if usage_credits_disabled is not True:
        return _auth_report(provider, "claude_usage_credits_unverified")
    return _auth_status(binary, provider, scratch=scratch, timeout=timeout)


def _auth_report(provider, reason, *, version=None, authenticated=False, plan=None):
    return {
        "available": authenticated, "provider": provider, "reason": reason,
        "authenticated": authenticated, "plan": plan, **({"cli_version": version} if version is not None else {}),
    }


def _auth_status(binary, provider, *, scratch, timeout):
    """Read native login metadata without attesting any dispatch or billing setting."""
    def report(reason, **fields):
        return _auth_report(provider, reason, **fields)

    if binary is None:
        return report("claude_executable_missing")
    wrapper = _isolated_runtime(scratch)
    if wrapper is None:
        return report("claude_isolation_unavailable")
    home = Path.home().resolve()
    if _managed_configuration_present(home):
        return report("claude_managed_configuration_present")
    env = _child_env(home, scratch)
    deadline = time.monotonic() + timeout
    version = None
    try:
        response = _metadata([*wrapper, binary, "--version"], env=env, cwd=scratch, timeout=timeout)
        version_match = _VERSION.fullmatch(response.stdout.decode("utf-8", errors="replace").strip())
        if response.returncode or not version_match:
            return report("claude_version_unrecognized")
        version = version_match.group(1)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return report("capability_probe_failed", version=version)
        response = _metadata(
            [*wrapper, binary, *_SAFE_FLAGS, "auth", "status", "--json"],
            env=env, cwd=scratch, timeout=remaining,
        )
        auth = json.loads(response.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return report("capability_probe_failed", version=version)
    if (
        response.returncode or not isinstance(auth, dict) or auth.get("loggedIn") is not True
        or auth.get("authMethod") != "claude.ai" or auth.get("apiProvider") != "firstParty"
        or auth.get("subscriptionType") not in ("pro", "max") or auth.get("apiKeySource") not in (None, "none")
    ):
        return report("claude_max_login_unverified", version=version)
    plan = auth["subscriptionType"]
    return report(f"claude_{plan}_verified", version=version, authenticated=True, plan=plan)


def probe(provider, model, *, executable="claude", timeout_seconds=5, usage_credits_disabled=False):
    """Check the host without invoking inference or changing account settings."""
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 30:
        raise ValueError("probe timeout must be an integer from 1 to 30 seconds")
    with tempfile.TemporaryDirectory(prefix="project-os-claude-probe-") as path:
        return _probe(_binary(executable), provider, model, scratch=Path(path).resolve(),
                      timeout=timeout_seconds, usage_credits_disabled=usage_credits_disabled)


def _result(stdout):
    try:
        result = json.loads(stdout)
    except (ValueError, UnicodeError):
        return None
    return result if isinstance(result, dict) and result.get("type") == "result" else None


def _usage(result):
    usage = result.get("usage")
    if not isinstance(usage, dict):
        return None
    input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
    cached = usage.get("cache_read_input_tokens", 0), usage.get("cache_creation_input_tokens", 0)
    if any(type(count) is not int or count < 0 for count in (input_tokens, output_tokens, *cached)):
        return None
    return {"tokens": input_tokens + output_tokens + sum(cached)}


def _diagnostic(data):
    patterns = {
        "subscription_rate_limited": rb"rate limit|usage limit|hit your limit|\b429\b",
        "subscription_auth_error": rb"unauthorized|not logged in|authentication|\b401\b",
        "model_unavailable": rb"model.{0,64}(?:not found|not available|unsupported|not supported)",
        "invalid_cli_arguments": rb"unknown option|invalid option|unknown argument",
        "runtime_write_denied": rb"operation not permitted|permission denied|read.only file system",
        "provider_transport_error": rb"unable to connect|connection refused|network error",
    }
    return next((label for label, pattern in patterns.items()
                 if re.search(pattern, data, re.IGNORECASE)), None)


def run(workspace, spec, *, run_id, authorized=False, executable="claude",
        runtime_dir=None, usage_credits_disabled=False):
    """Execute an approved request and return a sanitized queue-worker receipt."""
    started = time.monotonic()
    provider, model = spec.get("provider"), spec.get("model")
    timeout, instruction = spec.get("timeout_seconds"), spec.get("instruction")

    def receipt(status, reason, **fields):
        return {
            "run_id": run_id, "status": status, "reason": reason, "provider": PROVIDER,
            "duration_seconds": 0 if status == "blocked" else max(1, int(time.monotonic() - started + 0.999)),
            "usage": None, **fields,
        }

    if authorized is not True:
        return receipt("blocked", "execution_not_authorized")
    if not (
        _valid_route(provider, model) and isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)
        and type(timeout) is int and 1 <= timeout <= 600 and isinstance(instruction, str)
        and instruction.strip() and "\x00" not in instruction
        and len(instruction.encode("utf-8", errors="replace")) <= 32768
    ):
        return receipt("blocked", "invalid_request")
    try:
        workspace = Path(workspace).resolve(strict=True)
        directory = Path(runtime_dir) if runtime_dir is not None else workspace / ".project-os/service"
        directory = directory.resolve(strict=True)
        if not directory.is_dir() or not directory.is_relative_to(workspace):
            return receipt("blocked", "invalid_runtime_directory")
        marker = directory / ("claude-dispatch-" + run_id + ".json")
        if os.path.lexists(marker):
            return receipt("uncertain", "dispatch_intent_already_exists")
        with tempfile.TemporaryDirectory(prefix="claude-run-", dir=directory) as path:
            scratch = Path(path).resolve()
            binary = _binary(executable)
            capability = _probe(binary, provider, model, scratch=scratch, timeout=min(5, timeout),
                                usage_credits_disabled=usage_credits_disabled)
            if not capability["available"]:
                return receipt("blocked", capability["reason"])
            if time.monotonic() >= started + timeout:
                return receipt("blocked", "dispatch_deadline_before_spawn")
            wrapper = _isolated_runtime(scratch)
            if wrapper is None:
                return receipt("blocked", "claude_isolation_unavailable")
            try:
                _reserve(directory, run_id, workspace, spec, prefix="claude")
            except FileExistsError:
                return receipt("uncertain", "dispatch_intent_already_exists")
            settings = json.dumps({**_SETTINGS, "availableModels": [model]}, separators=(",", ":"))
            environment = {**_child_env(Path.home().resolve(), scratch),
                           "ANTHROPIC_DEFAULT_HAIKU_MODEL": model}
            argv = [*wrapper, binary, *_SAFE_FLAGS, *_COMMAND_FLAGS, "--settings", settings,
                    "--system-prompt", "Return only the requested candidate. Use no tools.",
                    "--model", model]
            with subprocess.Popen(
                argv, cwd=scratch, env=environment,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=True,
            ) as process:
                try:
                    stdout, stderr = process.communicate(
                        input=instruction.encode("utf-8"),
                        timeout=max(0, timeout - (time.monotonic() - started)),
                    )
                except subprocess.TimeoutExpired:
                    _stop(process)
                    return receipt("uncertain", "worker_timeout", execution_stage="process_started")
                except BaseException:
                    _stop(process)
                    raise
                exit_code = process.returncode
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return receipt("uncertain", "worker_or_persistence_error")

    result = _result(stdout)
    if exit_code or result is None or result.get("is_error") is not False or result.get("subtype") != "success":
        diagnostic = _diagnostic(stderr)
        if diagnostic is None and result is not None:
            diagnostic = _diagnostic(stdout)
        details = {"execution_stage": "process_started"}
        if diagnostic is not None:
            details["diagnostic"] = diagnostic
        if exit_code:
            return receipt("uncertain", "worker_nonzero_exit", exit_code=exit_code, **details)
        return receipt("uncertain", "completion_event_unverified", **details)
    used_models = result.get("modelUsage")
    if not isinstance(used_models, dict) or not used_models:
        return receipt("uncertain", "claude_model_unverified", usage=_usage(result))
    if set(used_models) != {model}:
        return receipt("uncertain", "claude_model_mismatch", usage=_usage(result))
    if not isinstance(used_models[model], dict):
        return receipt("uncertain", "claude_model_unverified", usage=_usage(result))
    message = result.get("result")
    if not isinstance(message, str) or not message.strip():
        return receipt("uncertain", "final_review_missing", usage=_usage(result))
    try:
        reference = _write_review(directory, run_id, message, prefix="claude")
    except (OSError, ValueError):
        return receipt("uncertain", "review_artifact_unverified", usage=_usage(result))
    return receipt("completed", "turn_completed", result=reference, usage=_usage(result),
                   execution_stage="review_verified", observed_model=model)
