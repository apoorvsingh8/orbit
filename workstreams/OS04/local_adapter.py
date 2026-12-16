"""Tool-free candidate generation on explicitly approved loopback runtimes."""

from pathlib import Path
import http.client
import json
import os
import time

from .cli_adapter import _LOCAL_PORTS, _RUN_ID, _configuration, _local_model, _reserve, _write_review


def probe(provider, model, *, timeout_seconds=4):
    available = False
    reason = "invalid_provider_or_model"
    if isinstance(provider, str) and provider in _LOCAL_PORTS and _configuration(provider, model):
        try:
            available = _local_model(provider, model, timeout_seconds)
            reason = "local_model_verified" if available else "local_model_unverified"
        except (OSError, ValueError, http.client.HTTPException):
            reason = "capability_probe_failed"
    return {"provider": provider, "available": available, "reason": reason}


def _chat(provider, body, deadline):
    path = "/api/chat" if provider == "ollama" else "/v1/chat/completions"
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    connection = http.client.HTTPConnection("127.0.0.1", _LOCAL_PORTS[provider], timeout=remaining)
    try:
        connection.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
        response = connection.getresponse()
        if response.status != 200:
            return None
        data = bytearray()
        while True:
            if time.monotonic() >= deadline:
                raise TimeoutError
            chunk = response.read1(65536)
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > 1024 * 1024:
                return None
        return json.loads(data)
    finally:
        connection.close()


def _output(provider, reply, model):
    if not isinstance(reply, dict) or reply.get("model") != model or "error" in reply:
        return None, None
    if provider == "ollama":
        if reply.get("done") is not True or reply.get("done_reason") != "stop":
            return None, None
        message = reply.get("message")
        counts = (reply.get("prompt_eval_count"), reply.get("eval_count"))
    else:
        choices = reply.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            return None, None
        if choices[0].get("finish_reason") != "stop":
            return None, None
        message = choices[0].get("message")
        usage = reply.get("usage")
        counts = (usage.get("total_tokens"),) if isinstance(usage, dict) else (None,)
    if not isinstance(message, dict) or message.get("role") != "assistant" or message.get("tool_calls"):
        return None, None
    content = message.get("content")
    usage = {"tokens": sum(counts)} if all(type(count) is int and count >= 0 for count in counts) else None
    return content, usage


def run(workspace, spec, *, run_id, authorized=False, runtime_dir=None):
    started = time.monotonic()
    provider, model = spec.get("provider"), spec.get("model")
    timeout, instruction = spec.get("timeout_seconds"), spec.get("instruction")

    def receipt(status, reason, **fields):
        return {"run_id": run_id, "status": status, "reason": reason, "provider": provider, "usage": None,
                "duration_seconds": 0 if status == "blocked" else max(1, int(time.monotonic() - started + 0.999)),
                **fields}

    if authorized is not True:
        return receipt("blocked", "execution_not_authorized")
    estimate = spec.get("estimate")
    tokens = estimate.get("tokens") if isinstance(estimate, dict) else None
    if not (
        isinstance(provider, str) and provider in _LOCAL_PORTS and _configuration(provider, model)
        and isinstance(run_id, str) and _RUN_ID.fullmatch(run_id)
        and type(timeout) is int and 1 <= timeout <= 600 and isinstance(instruction, str)
        and instruction.strip() and len(instruction.encode("utf-8", errors="replace")) <= 32768
        and "\x00" not in instruction and type(tokens) is int and tokens > 0
    ):
        return receipt("blocked", "invalid_request")
    try:
        workspace = Path(workspace).resolve(strict=True)
        directory = Path(runtime_dir) if runtime_dir is not None else workspace / ".project-os/service"
        directory = directory.resolve(strict=True)
        if not directory.is_dir() or not directory.is_relative_to(workspace):
            return receipt("blocked", "invalid_runtime_directory")
        marker = directory / ("local-dispatch-" + run_id + ".json")
        if os.path.lexists(marker):
            return receipt("uncertain", "dispatch_intent_already_exists")
        capability = probe(provider, model, timeout_seconds=min(4, timeout))
        if not capability["available"]:
            return receipt("blocked", capability["reason"])
        deadline = started + timeout
        if time.monotonic() >= deadline:
            return receipt("blocked", "dispatch_deadline_before_spawn")
        try:
            _reserve(directory, run_id, workspace, spec, prefix="local")
        except FileExistsError:
            return receipt("uncertain", "dispatch_intent_already_exists")
        body = {"model": model, "messages": [{"role": "user", "content": instruction}], "stream": False}
        limit = min(tokens, 4096)
        if provider == "ollama":
            body["options"] = {"num_predict": limit}
        else:
            body["max_tokens"] = limit
        output, usage = _output(provider, _chat(provider, body, deadline), model)
        if not isinstance(output, str) or not output.strip():
            return receipt("uncertain", "completion_event_unverified")
        reference = _write_review(directory, run_id, output, prefix="local")
    except TimeoutError:
        return receipt("uncertain", "worker_timeout")
    except (OSError, ValueError, http.client.HTTPException):
        return receipt("uncertain", "worker_or_persistence_error")
    return receipt("completed", "turn_completed", result=reference, usage=usage, execution_stage="review_verified")
