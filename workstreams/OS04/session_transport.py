"""Private stdio transport for native Codex and Claude worker sessions."""

from contextlib import contextmanager, nullcontext
import json
import os
from pathlib import Path
import selectors
import subprocess
import tempfile
from time import monotonic

from project_os.model import require
from project_os.service_store import ServiceJournal
from . import claude_adapter, cli_adapter


MAX_LINE = 2 * 1024 * 1024
CANDIDATE_PROMPT = "Return only the requested candidate bytes. Use no tools, commands, or external services."


class NativeRejected(ValueError):
    """The native server returned an explicit request rejection."""

    def __init__(self, method, error):
        super().__init__("Native request was rejected")
        self.reason = {
            -32600: "native_request_invalid",
            -32601: "native_method_unavailable",
            -32602: "native_parameters_rejected",
        }.get(error.get("code"), "native_request_rejected") if isinstance(error, dict) else "native_request_rejected"
        self.method = method


class Pipe:
    def __init__(self, process):
        self.process = process
        self.selector = selectors.DefaultSelector()
        self.selector.register(process.stdout, selectors.EVENT_READ)
        self.buffer = b""

    def receive(self, timeout):
        expires = monotonic() + max(timeout, 0)
        while True:
            line, found, tail = self.buffer.partition(b"\n")
            if found:
                self.buffer = tail
                require(len(line) <= MAX_LINE, "Native event exceeds its bound")
                event = json.loads(line)
                require(isinstance(event, dict), "Invalid native event")
                return event
            require(len(self.buffer) <= MAX_LINE, "Native event exceeds its bound")
            if not self.selector.select(max(expires - monotonic(), 0)):
                return None
            chunk = os.read(self.process.stdout.fileno(), 65536)
            if not chunk:
                raise OSError("Native session disconnected")
            self.buffer += chunk

    def send(self, event):
        encoded = json.dumps(event, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
        fd = self.process.stdin.fileno()
        os.set_blocking(fd, False)
        data = memoryview(encoded)
        deadline = monotonic() + 5
        with selectors.DefaultSelector() as writable:
            writable.register(fd, selectors.EVENT_WRITE)
            while data:
                if not writable.select(max(0, deadline - monotonic())):
                    raise TimeoutError("Native command write timed out")
                try:
                    data = data[os.write(fd, data):]
                except BlockingIOError:
                    pass


def _numeric_usage(values, names):
    if not isinstance(values, dict):
        return None
    tokens = [values.get(name) for name in names]
    return sum(tokens) if all(type(count) is int and count >= 0 for count in tokens) else None


class Codex:
    fenced_input = True

    def __init__(self, pipe, model, directory):
        self.pipe, self.model, self.directory = pipe, model, directory
        self.serial = 0
        self.identity = None
        self.pending = []
        self._rpc("initialize", {"clientInfo": {"name": "project-os-sessions", "version": "1"}})
        self.pipe.send({"method": "initialized"})

    def _rpc(self, method, params=None, *, keep=False, timeout=8, outbound=None):
        self.serial += 1
        request = self.serial
        message = {"id": request, "method": method}
        if params is not None:
            message["params"] = params
        if outbound is None:
            self.pipe.send(message)
        else:
            with (nullcontext(outbound) if isinstance(outbound, str) else outbound) as text:
                message["params"]["input"] = [{"type": "text", "text": text}]
                self.pipe.send(message)
        end = monotonic() + timeout
        while monotonic() < end:
            response = self.pipe.receive(end - monotonic())
            if response is None:
                break
            if response.get("id") == request and "method" not in response:
                if not isinstance(response.get("result"), dict):
                    raise NativeRejected(method, response.get("error"))
                return response["result"]
            require(not ("id" in response and "method" in response), "Unexpected native tool or approval request")
            if keep:
                require(len(self.pending) < 1000, "Too many native events awaiting acknowledgement")
                self.pending.append(response)
        raise TimeoutError("Native acknowledgement timed out")

    def prepare(self):
        account = self._rpc("account/read", {"refreshToken": False}).get("account")
        require(isinstance(account, dict) and account.get("type") == "chatgpt"
                and account.get("planType") in {"plus", "pro", "prolite"}, "Personal ChatGPT subscription unavailable")
        limits = self._rpc("account/rateLimits/read").get("rateLimits")
        require(isinstance(limits, dict), "Missing included Codex usage metadata")
        credits = limits.get("credits")
        require(isinstance(credits, dict) and credits.get("hasCredits") is False
                and credits.get("unlimited") is False, "Codex reports available credits or unverified credit status")
        windows = [limits[key] for key in ("primary", "secondary") if isinstance(limits.get(key), dict)]
        require(windows and all(type(w.get("usedPercent")) in (int, float) and 0 <= w["usedPercent"] < 100 for w in windows),
                "Codex included usage is not available")
        if self.identity is None:
            cursor = None
            for _ in range(4):
                params = {"limit": 50}
                if cursor is not None:
                    params["cursor"] = cursor
                listing = self._rpc("model/list", params)
                if any(isinstance(entry, dict) and entry.get("model") == self.model for entry in listing.get("data", [])):
                    break
                cursor = listing.get("nextCursor")
                if not cursor:
                    raise ValueError("Requested Codex model is unavailable")
            else:
                raise ValueError("Requested Codex model was not verified")
            response = self._rpc("thread/start", {
                "model": self.model, "modelProvider": "openai", "cwd": str(self.directory), "ephemeral": True,
                "approvalPolicy": "never", "sandbox": "read-only", "developerInstructions": CANDIDATE_PROMPT,
            })
            thread = response.get("thread", {})
            sandbox = response.get("sandbox")
            require(response.get("model") == self.model and response.get("modelProvider") == "openai"
                    and isinstance(sandbox, dict) and sandbox.get("type") == "readOnly"
                    and sandbox.get("networkAccess") is not True and response.get("approvalPolicy") == "never"
                    and isinstance(thread.get("id"), str) and 1 <= len(thread["id"]) <= 128,
                    "Codex session route was not verified")
            self.identity = thread["id"]

    def turn(self, prompt, *, timeout, cancelled, steer=None):
        pending = self.pending
        pending.clear()
        expires = monotonic() + timeout
        result = self._rpc("turn/start", {"threadId": self.identity}, keep=True,
                           timeout=min(timeout, 8), outbound=prompt)
        turn = result.get("turn", {}).get("id")
        require(isinstance(turn, str) and turn, "Codex did not return a native turn")
        message = None
        tokens = None
        interrupt = False

        def send_steering(text):
            response = self._rpc("turn/steer", {"threadId": self.identity, "expectedTurnId": turn,
                                  "input": [{"type": "text", "text": text}]}, keep=True,
                                 timeout=max(.1, min(3, expires - monotonic())))
            require(response.get("turnId") == turn, "Native steering acknowledgement differs")

        while monotonic() < expires:
            if not interrupt and cancelled():
                self._rpc("turn/interrupt", {"threadId": self.identity, "turnId": turn}, keep=True,
                          timeout=max(.1, min(3, expires - monotonic())))
                interrupt = True
            if steer is not None and not interrupt and not pending:
                steer(send_steering)
            event = pending.pop(0) if pending else self.pipe.receive(min(.2, max(0, expires - monotonic())))
            if event is None:
                continue
            method, params = event.get("method"), event.get("params", {})
            require(not ("id" in event and method), "Unexpected native tool or approval request")
            if not isinstance(params, dict) or params.get("threadId") != self.identity:
                continue
            nested = params.get("turn")
            observed_turn = params.get("turnId") or (nested.get("id") if isinstance(nested, dict) else None)
            if observed_turn != turn:
                continue
            require(method not in {"model/rerouted", "model/verification"}, "Codex model route changed")
            if method == "thread/tokenUsage/updated":
                tokens = _numeric_usage(params["tokenUsage"].get("last"), ("inputTokens", "outputTokens"))
            elif method in {"item/started", "item/completed"}:
                item = params.get("item", {})
                require(item.get("type") in {"userMessage", "agentMessage", "reasoning", "contextCompaction"},
                        "Unexpected native tool event")
                if method == "item/completed" and item.get("type") == "agentMessage" and item.get("phase") != "commentary":
                    message = item.get("text")
            elif method == "turn/completed":
                state = params["turn"].get("status")
                require(state == "completed" or (state == "interrupted" and interrupt), "Codex turn did not complete")
                return {"status": state, "message": message, "tokens": tokens, "observed_model": None}
        raise TimeoutError("Codex turn expired")


class Claude:
    fenced_input = True

    def __init__(self, pipe, model):
        self.pipe, self.model = pipe, model
        self.identity = None
        self.serial = 0

    def prepare(self):
        return None

    def turn(self, prompt, *, timeout, cancelled):
        with (nullcontext(prompt) if isinstance(prompt, str) else prompt) as text:
            self.pipe.send({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]},
                            "session_id": self.identity or "", "parent_tool_use_id": None})
        expires = monotonic() + timeout
        interrupt = None
        acknowledged = False
        while monotonic() < expires:
            if interrupt is None and cancelled():
                self.serial += 1
                interrupt = f"stop-{self.serial}"
                self.pipe.send({"type": "control_request", "request_id": interrupt, "request": {"subtype": "interrupt"}})
            event = self.pipe.receive(min(.2, max(0, expires - monotonic())))
            if event is None:
                continue
            kind = event.get("type")
            require(kind != "control_request", "Unexpected Claude tool or approval request")
            identity = event.get("session_id")
            if isinstance(identity, str) and identity:
                require(len(identity) <= 128 and (self.identity is None or self.identity == identity),
                        "Claude session identity changed")
                self.identity = identity
            if kind == "control_response":
                response = event.get("response", {})
                if response.get("request_id") == interrupt:
                    acknowledged = response.get("subtype") == "success"
            elif kind == "assistant":
                chunks = event.get("message", {}).get("content", [])
                require(not any(c.get("type") in {"tool_use", "server_tool_use"} for c in chunks if isinstance(c, dict)),
                        "Unexpected Claude tool event")
            elif kind == "result":
                require(self.identity is not None and identity == self.identity, "Claude native session unverified")
                models = event.get("modelUsage", {})
                if interrupt is not None and acknowledged and event.get("is_error") is True:
                    count = claude_adapter._usage(event)
                    return {"status": "interrupted", "tokens": count["tokens"] if count else None}
                require(event.get("is_error") is False and event.get("subtype") == "success"
                        and isinstance(models, dict) and set(models) == {self.model}
                        and isinstance(models[self.model], dict), "Claude exact model or terminal receipt unverified")
                counts = claude_adapter._usage(event)
                return {"status": "completed", "message": event.get("result"),
                        "tokens": counts["tokens"] if counts else None, "observed_model": self.model}
        raise TimeoutError("Claude turn expired")


def _codex_command(scratch, model):
    adapter = cli_adapter
    binary = adapter._binary("codex")
    require(binary is not None, "Codex CLI is unavailable")
    env = adapter._env(Path.home().resolve(), "codex-subscription")
    env["TMPDIR"] = str(scratch)
    wrapper = adapter._isolated_subscription(scratch, env)
    require(wrapper is not None, "Codex isolated subscription is unavailable")
    work = scratch / "empty"
    work.mkdir(mode=0o700)
    (work / adapter._MISSION_ROOT_MARKER).touch()
    command = [*wrapper, binary, "app-server", "--listen", "stdio://"]
    for feature in ("apps", "plugins", "remote_plugin", "hooks", "multi_agent", "multi_agent_v2", "memories",
                    "shell_tool", "unified_exec", "shell_snapshot"):
        command.extend(("--disable", feature))
    values = ['forced_login_method="chatgpt"', 'model_provider="openai"', 'web_search="disabled"',
              'analytics.enabled=false', 'project_doc_max_bytes=0', 'allow_login_shell=false',
              'mcp_servers={}', f'project_root_markers={json.dumps([adapter._MISSION_ROOT_MARKER])}',
              f'projects.{json.dumps(str(work))}.trust_level="untrusted"']
    if model is not None:
        values.append(f'model={json.dumps(model)}')
    for value in values:
        command.extend(("-c", value))
    return command, env, work


def _claude_command(scratch, model, config):
    adapter = claude_adapter
    binary = adapter._binary("claude")
    available = adapter._probe(binary, "claude-subscription", model, scratch=scratch, timeout=7,
                               usage_credits_disabled=config["claude_usage_credits_disabled"])
    require(available["available"], "Guarded Claude Pro or Max authentication is unavailable")
    settings = json.dumps({**adapter._SETTINGS, "availableModels": [model]}, separators=(",", ":"))
    environment = {**adapter._child_env(Path.home().resolve(), scratch), "ANTHROPIC_DEFAULT_HAIKU_MODEL": model}
    command = [*adapter._isolated_runtime(scratch), binary, *adapter._SAFE_FLAGS,
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--tools", "", "--no-chrome",
               "--disable-slash-commands", "--no-session-persistence", "--permission-mode", "dontAsk",
               "--max-turns", "1", "--prompt-suggestions", "false", "--input-format", "stream-json",
               "--output-format", "stream-json", "--verbose", "-p", "--settings", settings,
               "--system-prompt", CANDIDATE_PROMPT, "--model", model]
    return command, environment, scratch


@contextmanager
def open_native(root, path, state):
    config = ServiceJournal(root).config()
    require(config["allow_subscription"] is True, "Subscription execution is disabled")
    claude = state["provider"] == "claude-subscription"
    with tempfile.TemporaryDirectory(prefix="native-", dir=path) as name:
        scratch = Path(name).resolve()
        model = state["model"]
        command, env, work = _claude_command(scratch, model, config) if claude else _codex_command(scratch, model)
        with subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, start_new_session=True) as process:
            pipe = Pipe(process)
            try:
                yield Claude(pipe, model) if claude else Codex(pipe, model, work)
            finally:
                pipe.selector.close()
                cli_adapter._stop(process)
