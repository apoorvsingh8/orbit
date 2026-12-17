"""Read subscription CLI catalogs on explicit request, without starting a worker turn."""
from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from workstreams.OS04 import claude_adapter, cli_adapter, session_transport
from . import governance, team_policy
from .model import require
from .service_store import read


@contextmanager
def _transport(command, env, work):
    with subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            pipe = session_transport.Pipe(process)
            try:
                yield pipe
            finally:
                pipe.selector.close()
        finally:
            cli_adapter._stop(process)


def _identifier(value):
    # Only model tokens, never arbitrary CLI labels, descriptions, errors, account fields or paths.
    return (isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,149}", value)
            and ".." not in value and not value.lower().startswith(("sk-", "sk_", "ghp_", "eyj")))


def _codex(scratch):
    with _transport(*session_transport._codex_command(scratch, None)) as pipe:
        # Constructing the client only initializes stdio. prepare() would create a thread.
        client = session_transport.Codex(pipe, None, scratch)
        deadline = monotonic() + 8
        params = {"limit": 50}
        models, aliases = set(), set()
        for _ in range(4):
            if monotonic() >= deadline:
                raise TimeoutError
            result = client._rpc("model/list", params.copy(), timeout=deadline - monotonic())
            data = result.get("data")
            require(isinstance(data, list) and len(data) <= 50, "Invalid model page")
            for item in data:
                model = item.get("model") if isinstance(item, dict) else None
                if _identifier(model):
                    alias = model.lower() in ("auto", "default", "latest") or model.lower().endswith("-latest")
                    (aliases if alias else models).add(model)
            cursor = result.get("nextCursor")
            if not cursor:
                return models, aliases, False
            require(isinstance(cursor, str) and len(cursor) <= 1024, "Invalid cursor")
            params["cursor"] = cursor
        return models, aliases, True


def _claude(scratch):
    adapter = claude_adapter
    home = Path.home().resolve()
    wrapper = adapter._isolated_runtime(scratch)
    require(wrapper and not adapter._managed_configuration_present(home), "Isolation unavailable")
    flags = adapter._COMMAND_FLAGS[:adapter._COMMAND_FLAGS.index("--input-format")]
    command = [*wrapper, adapter._binary("claude"), *adapter._SAFE_FLAGS, *flags, "--input-format", "stream-json",
               "--output-format", "stream-json", "--verbose", "-p", "--settings", json.dumps(adapter._SETTINGS)]
    with _transport(command, adapter._child_env(home, scratch), scratch) as pipe:
        deadline = monotonic() + 8
        pipe.send({"type": "control_request", "request_id": "catalog", "request": {"subtype": "initialize", "hooks": {}}})
        while monotonic() < deadline:
            event = pipe.receive(deadline - monotonic())
            if event is None:
                break
            if event.get("type") != "control_response":
                continue
            reply = event.get("response")
            if not isinstance(reply, dict) or reply.get("request_id") != "catalog":
                continue
            require(reply.get("subtype") == "success" and isinstance(reply.get("response"), dict), "Invalid response")
            data = reply["response"].get("models")
            require(isinstance(data, list) and len(data) <= 200, "Invalid model list")
            models, aliases = set(), set()
            for item in data:
                value = item.get("value") if isinstance(item, dict) else None
                if _identifier(value):
                    (models if adapter._valid_route(adapter.PROVIDER, value) else aliases).add(value)
            return models, aliases, False
        raise TimeoutError


def _catalog(provider):
    installed = False
    try:
        installed = bool(cli_adapter._binary(provider))
        if not installed:
            return False, "missing", set(), set()
        if sys.platform != "darwin":
            return True, "unsupported", set(), set()
        with TemporaryDirectory(prefix="orbit-models-", dir="/private/tmp") as name:
            probe = _codex if provider == "codex" else _claude
            models, aliases, partial = probe(Path(name).resolve())
        status = "partial" if partial else "observed" if models else "aliases_only" if aliases else "empty"
        return True, status, models, aliases
    except (TimeoutError, subprocess.TimeoutExpired):
        return installed, "timeout", set(), set()
    except (OSError, ValueError, TypeError, subprocess.SubprocessError, RecursionError):
        return installed, "unavailable", set(), set()


def inventory(root):
    """Keep stale configuration visible without implying execution permission."""
    auth = team_policy.status(root)
    if auth["enabled"]:
        routes = auth["routes"]
    else:
        saved = read(team_policy.receipt(governance._read(root)), None)
        routes = saved["routes"] if saved else {}
        if routes:
            team_policy.validate(routes)
    routes = {key: value for key, value in routes.items() if _identifier(value)}
    providers = {}
    for provider in ("codex", "claude"):
        installed, status, observed, aliases = _catalog(provider)
        configured = {value for key, value in routes.items() if key.rpartition("@")[2] == provider}
        providers[provider] = {
            "installed": installed, "status": status, "observed": sorted(observed), "aliases": sorted(aliases),
            "configured": sorted(configured), "configured_only": sorted(configured - observed),
            "authorized": sorted(configured) if auth["enabled"] else [],
        }
    return {"schema_version": 1, "authorized": auth["enabled"], "routes": routes, "providers": providers,
            "note": "CLI catalogs do not verify account access, quota or billing. Aliases are not exact IDs. "
                    "Configured-only IDs were not observed. Authorization applies only to the listed project routes."}
