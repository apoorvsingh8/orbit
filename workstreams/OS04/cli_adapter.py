"""Opt-in runtime adapter for bounded, read-only Codex CLI tasks."""

from datetime import datetime, timezone
from hashlib import sha256
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time


_LOCAL_PORTS = {"ollama": 11434, "lmstudio": 1234}
_SUBSCRIPTION = "codex-subscription"
_MISSION_ROOT_MARKER = ".project-os-mission-root"
_MODEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:/-]{0,149}\Z")
_RUN_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_VERSION = re.compile(r"codex-cli \d+\.\d+\.\d+(?:[-+][A-Za-z0-9.-]+)?")


def _configuration(provider, model):
    return (
        isinstance(provider, str) and provider in {*_LOCAL_PORTS, _SUBSCRIPTION}
        and isinstance(model, str) and _MODEL.fullmatch(model)
        and ".." not in model and not (provider == "ollama" and "cloud" in model.lower())
    )


def _env(home, provider):
    env = {"PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8", "HOME": str(home)}
    if provider != _SUBSCRIPTION:
        env["CODEX_HOME"] = str(home / ".codex")
    return env


def _binary(executable):
    resolved = shutil.which(executable)
    return str(Path(resolved).resolve(strict=True)) if resolved else None


def _metadata(argv, *, env, cwd, timeout):
    return subprocess.run(
        argv, cwd=cwd, env=env, timeout=timeout, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )


def _local_json(port, method, path, timeout, body=None):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    try:
        connection.request(method, path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            return None
        data = response.read(1024 * 1024 + 1)
        if len(data) <= 1024 * 1024:
            return json.loads(data)
    finally:
        connection.close()


def _local_model(provider, model, timeout):
    port = _LOCAL_PORTS[provider]
    if provider == "ollama":
        document = _local_json(port, "POST", "/api/show", timeout, json.dumps({"model": model}))
        if not isinstance(document, dict):
            return False
        # Require a locally stored model and reject cloud stubs even under aliases.
        modelfile = document.get("modelfile")
        return (
            isinstance(modelfile, str)
            and re.search(r"(?m)^FROM [^\r\n]*[/\\]blobs[/\\]sha256-[0-9a-f]{64}\s*$", modelfile)
            is not None
            and not document.get("remote_model") and not document.get("remote_host")
        )
    document = _local_json(port, "GET", "/api/v1/models", timeout)
    if not isinstance(document, dict) or not isinstance(document.get("models"), list):
        return False
    for item in document["models"]:
        if not isinstance(item, dict) or item.get("type") != "llm":
            continue
        instances = item.get("loaded_instances")
        if not isinstance(instances, list):
            continue
        if any(isinstance(instance, dict) and instance.get("id") == model for instance in instances):
            return True
    return False


def _probe(executable, provider, model, env, cwd, timeout):
    report = {"available": False, "provider": provider, "reason": "invalid_provider_or_model"}
    if not _configuration(provider, model):
        return report
    if not executable:
        return {**report, "reason": "codex_executable_missing"}
    deadline = time.monotonic() + timeout

    def remaining():
        budget = deadline - time.monotonic()
        if budget <= 0:
            raise TimeoutError
        return budget

    try:
        version = _metadata([executable, "--version"], env=env, cwd=cwd, timeout=remaining())
        version_line = version.stdout.decode("utf-8", errors="replace").strip()
        if version.returncode or not _VERSION.fullmatch(version_line):
            return {**report, "reason": "codex_version_unrecognized"}
        report["cli_version"] = version_line
        if provider == _SUBSCRIPTION:
            login = _metadata(
                [executable, "-c", 'forced_login_method="chatgpt"', "login", "status"],
                env=env, cwd=cwd, timeout=remaining(),
            )
            lines = (login.stdout + b"\n" + login.stderr).splitlines()
            available = login.returncode == 0 and b"Logged in using ChatGPT" in lines
            return {**report, "available": available,
                    "reason": "chatgpt_login_verified" if available else "chatgpt_login_unverified"}
        available = _local_model(provider, model, remaining())
        return {**report, "available": available,
                "reason": "local_model_verified" if available else "local_model_unverified"}
    except (OSError, ValueError, http.client.HTTPException, subprocess.TimeoutExpired):
        return {**report, "reason": "capability_probe_failed"}


def probe(provider, model, *, executable="codex", timeout_seconds=5):
    """Check installed binary and selected backend without starting a model turn."""
    if type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 30:
        raise ValueError("probe timeout must be an integer from 1 to 30 seconds")
    home = Path.home().resolve()
    return _probe(_binary(executable), provider, model, _env(home, provider), "/", timeout_seconds)


def _command(executable, provider, model, workspace, scratch, *, isolate_workspace=False):
    argv = [
        executable, "-a", "never", "exec", "--json", "--ephemeral",
        "--sandbox", "read-only", "--ignore-user-config", "--cd", str(workspace),
        "--skip-git-repo-check", "--disable", "hooks", "--disable", "plugins",
        "--disable", "multi_agent", "--disable", "multi_agent_v2",
        "--disable", "shell_snapshot", "--disable", "memories",
        "-c", 'web_search="disabled"', "-c", "analytics.enabled=false",
        "-c", f"sqlite_home={json.dumps(scratch)}",
        "-c", f"log_dir={json.dumps(scratch)}",
        "-c", f'projects.{json.dumps(str(workspace))}.trust_level="untrusted"',
        "--model", model,
    ]
    if isolate_workspace:
        root_markers = json.dumps([_MISSION_ROOT_MARKER])
        argv += ["-c", "project_doc_max_bytes=0", "-c", f"project_root_markers={root_markers}"]
    if provider == _SUBSCRIPTION:
        argv += ["-c", 'forced_login_method="chatgpt"', "-c", 'model_provider="openai"']
    else:
        prefix = "model_providers.project_os_local."
        argv += [
            "-c", 'model_provider="project_os_local"',
            "-c", prefix + 'name="Project OS Local"',
            "-c", prefix + f'base_url="http://127.0.0.1:{_LOCAL_PORTS[provider]}/v1"',
            "-c", prefix + 'wire_api="responses"',
            "-c", prefix + "requires_openai_auth=false",
        ]
    return argv + ["-"]


def _reserve(directory, run_id, workspace, request, *, prefix="codex"):
    """Durably record the run before spawning. Any existing marker fences replay."""
    marker = directory / (prefix + "-dispatch-" + run_id + ".json")
    digest = sha256(json.dumps(request, sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    with os.fdopen(os.open(marker, flags, 0o600), "w", encoding="utf-8") as stream:
        json.dump({"run_id": run_id, "workspace": str(workspace), "request_sha256": digest,
                   "at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")}, stream)
        stream.flush()
        os.fsync(stream.fileno())
    _sync_directory(directory)


def _sync_directory(directory):
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _write_review(directory, run_id, message, *, prefix="codex"):
    body = message.encode("utf-8")
    if len(body) > 1024 * 1024:
        raise ValueError("review exceeds artifact size limit")
    target = directory / (prefix + "-review-" + run_id + ".txt")
    with tempfile.NamedTemporaryFile(dir=directory, prefix="." + prefix + "-review-", delete=False) as stream:
        temporary = Path(stream.name)
        try:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(body)
            stream.flush()
            os.fsync(stream.fileno())
            os.link(temporary, target)
            _sync_directory(directory)
        finally:
            temporary.unlink(missing_ok=True)
    return {"path": target.name, "sha256": sha256(body).hexdigest()}


_DIAGNOSTIC_PATTERNS = {
    "invalid_cli_arguments": rb"unexpected argument|required arguments were not provided|invalid value .* for|unknown feature",
    "cli_configuration_error": rb"error loading config|failed to load config|failed to parse config|failed to parse override",
    "model_unavailable": rb"model.{0,160}(?:not supported|does not exist|not found|unavailable)",
    "subscription_auth_error": rb"unauthorized|(?:http|status code)\D{0,10}401|token refresh|not logged in",
    "subscription_rate_limited": rb"rate limit|usage limit|(?:http|status code)\D{0,10}429",
    "runtime_write_denied": rb"permission denied|operation not permitted|read.only file system|readonly database|unable to open database file",
    "cli_app_server_start_failed": rb"failed to initialize in.process app.server|app.server initialization failed",
    "cli_thread_start_failed": rb"thread/start|failed to start thread|failed to create thread",
    "cli_turn_start_failed": rb"turn/start|failed to start turn",
    "cli_prompt_unreadable": rb"failed to read prompt|no prompt provided",
    "sandbox_initialization_error": rb"sandbox_apply:|failed to (?:initialize|install|apply).{0,30}sandbox",
    "provider_transport_error": rb"error sending request|failed to connect|connection refused|stream disconnected",
}


def _observed_launch(stdout, stderr):
    stage = "process_started"
    failures = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except (ValueError, UnicodeError):
            continue
        if not isinstance(event, dict):
            continue
        kind = event.get("type")
        if kind == "turn.started":
            stage = "cli_turn_started"
        elif kind == "thread.started" and stage == "process_started":
            stage = "cli_thread_started"
        elif kind in {"error", "turn.failed"}:
            failures.append(line)

    result = {"execution_stage": stage}
    # The alias warning is a recoverable startup message, independent of the exit.
    errors = b"\n".join(line for line in stderr.splitlines()
                        if b"could not create PATH aliases" not in line)
    # CLI messages may contain paths, prompts or account information.
    for name, pattern in _DIAGNOSTIC_PATTERNS.items():
        if re.search(pattern, errors, re.IGNORECASE) or any(
            re.search(pattern, failure, re.IGNORECASE) for failure in failures
        ):
            result["diagnostic"] = name
            break
    return result


def _terminal_event(stdout):
    started = False
    completed = None
    message = None
    try:
        for line in stdout.splitlines():
            event = json.loads(line)
            if not isinstance(event, dict):
                return None, None, None
            kind = event.get("type")
            if kind in {"error", "turn.failed"}:
                return None, None, None
            if kind == "turn.started":
                if started:
                    return None, None, None
                started = True
            elif kind == "turn.completed":
                if not started or completed is not None:
                    return None, None, None
                completed = event
            elif kind == "item.completed":
                item = event.get("item")
                if isinstance(item, dict):
                    text = item.get("message")
                    if (item.get("type") == "error" and isinstance(text, str)
                            and text.startswith("model rerouted: ")):
                        return None, None, "codex_model_rerouted"
                    if started and completed is None and item.get("type") == "agent_message":
                        message = item.get("text")
    except (ValueError, UnicodeError):
        return None, None, None
    return completed, message, None


def _stop(process):
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    try:
        process.communicate(timeout=1)
    except subprocess.TimeoutExpired:
        process.stdout.close()
        process.wait(timeout=1)


def _isolated_subscription(scratch, environment):
    """Keep file-backed login read-only while the CLI owns new runtime state."""
    source = Path.home() / ".codex" / "auth.json"
    guard = Path("/usr/bin/sandbox-exec")
    if not guard.is_file() or not source.is_file():
        return None
    directory = Path(scratch)
    runtime = directory / "codex-home"
    runtime.mkdir(mode=0o700)
    (runtime / "auth.json").symlink_to(source)
    profile = directory / "codex-runtime.sb"
    profile.write_text(
        "(version 1)\n(allow default)\n(deny file-write*)\n"
        f"(allow file-write* (subpath {json.dumps(str(directory))}) (literal \"/dev/null\"))\n",
        encoding="utf-8",
    )
    # Codex discovers personal skills through HOME separately from CODEX_HOME.
    environment["HOME"] = str(directory)
    environment["CODEX_HOME"] = str(runtime)
    return [str(guard), "-f", str(profile)]


def run(workspace, request, *, run_id, authorized=False, executable="codex",
        runtime_dir=None, expected_message=None, isolate_subscription_home=False,
        isolate_workspace=False):
    """Run an already-authorized v2 request and return metadata without raw output."""
    started = time.monotonic()
    provider = request.get("provider")
    model = request.get("model")
    timeout = request.get("timeout_seconds")
    instruction = request.get("instruction")

    def receipt(status, reason, *, token_counts=None, elapsed=True, **extra):
        return {
            "run_id": run_id, "status": status, "reason": reason,
            "provider": provider if isinstance(provider, str) and provider in {
                *_LOCAL_PORTS, _SUBSCRIPTION,
            } else None,
            "duration_seconds": max(1, int(time.monotonic() - started + 0.999)) if elapsed else 0,
            "usage": token_counts, **extra,
        }

    if authorized is not True:
        return receipt("blocked", "execution_not_authorized", elapsed=False)
    if not (
        _configuration(provider, model) and isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)
        and type(timeout) is int and 1 <= timeout <= 600
        and isinstance(instruction, str) and instruction.strip()
        and len(instruction.encode("utf-8", errors="replace")) <= 32_768
        and "\x00" not in instruction
    ):
        return receipt("blocked", "invalid_request", elapsed=False)
    try:
        workspace = Path(workspace).resolve(strict=True)
        directory = Path(runtime_dir) if runtime_dir is not None else workspace / ".project-os/service"
        directory = directory.resolve(strict=True)
        if not workspace.is_dir() or not directory.is_dir() or not directory.is_relative_to(workspace):
            return receipt("blocked", "invalid_runtime_directory", elapsed=False)
        binary = _binary(executable)
        marker = directory / ("codex-dispatch-" + run_id + ".json")
        if os.path.lexists(marker):
            return receipt("uncertain", "dispatch_intent_already_exists", elapsed=False)
        with tempfile.TemporaryDirectory(prefix="codex-run-", dir=directory) as scratch:
            env = _env(Path.home().resolve() if provider == _SUBSCRIPTION else Path(scratch), provider)
            env["TMPDIR"] = scratch
            capability = _probe(binary, provider, model, env, scratch, min(5, timeout))
            if not capability["available"]:
                return receipt("blocked", capability["reason"], elapsed=False)
            if time.monotonic() >= started + timeout:
                return receipt("blocked", "dispatch_deadline_before_spawn", elapsed=False)
            wrapper = []
            if provider == _SUBSCRIPTION and isolate_subscription_home:
                wrapper = _isolated_subscription(scratch, env)
                if wrapper is None:
                    return receipt("blocked", "isolated_subscription_unavailable", elapsed=False)
            execution_root = workspace
            if isolate_workspace:
                execution_root = Path(scratch) / "workspace"
                execution_root.mkdir(mode=0o700)
                (execution_root / _MISSION_ROOT_MARKER).touch(exist_ok=False)
            try:
                _reserve(directory, run_id, workspace, request)
            except FileExistsError:
                return receipt("uncertain", "dispatch_intent_already_exists", elapsed=False)
            argv = _command(binary, provider, model, execution_root, scratch,
                            isolate_workspace=isolate_workspace)
            with subprocess.Popen(
                wrapper + argv, cwd=execution_root, env=env,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                start_new_session=True,
            ) as process:
                try:
                    stdout, stderr = process.communicate(
                        input=instruction.encode("utf-8"),
                        timeout=max(0, timeout - (time.monotonic() - started)),
                    )
                except subprocess.TimeoutExpired as error:
                    _stop(process)
                    return receipt("uncertain", "worker_timeout",
                                   **_observed_launch(error.output or b"", error.stderr or b""))
                except BaseException:
                    _stop(process)
                    raise
                if process.returncode != 0:
                    return receipt("uncertain", "worker_nonzero_exit", exit_code=process.returncode,
                                   **_observed_launch(stdout, stderr))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return receipt("uncertain", "worker_or_persistence_error")
    event, message, rejected = _terminal_event(stdout)
    if event is None:
        return receipt("uncertain", rejected or "completion_event_unverified", **_observed_launch(stdout, stderr))
    usage = event.get("usage")
    counts = None
    if isinstance(usage, dict):
        input_tokens, output_tokens = usage.get("input_tokens"), usage.get("output_tokens")
        if all(type(count) is int and count >= 0 for count in (input_tokens, output_tokens)):
            counts = {"input_tokens": input_tokens, "output_tokens": output_tokens,
                      "tokens": input_tokens + output_tokens}
    if not isinstance(message, str) or not message.strip():
        return receipt("uncertain", "final_review_missing", token_counts=counts,
                       **_observed_launch(stdout, stderr))
    try:
        artifact = _write_review(directory, run_id, message)
    except (OSError, ValueError):
        return receipt("uncertain", "review_artifact_unverified", token_counts=counts,
                       **_observed_launch(stdout, stderr))
    extra = {} if expected_message is None else {"output_matches": message == expected_message}
    return receipt("completed", "turn_completed", token_counts=counts, result=artifact, execution_stage="review_verified", **extra)
