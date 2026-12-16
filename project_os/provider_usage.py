"""Opt-in, read-only subscription metadata from installed native providers."""

from datetime import datetime, timezone
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic

from .model import utc_now
from .providers import CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION


_SOURCES = {CODEX_SUBSCRIPTION: "codex_app_server", CLAUDE_SUBSCRIPTION: "claude_code_usage"}
_CHATGPT_PLANS = frozenset({"free", "go", "plus", "pro", "prolite", "team", "business", "enterprise", "edu"})
_CLAUDE_WINDOWS = ("current_session", "current_week", "current_week_sonnet")


def _base(provider, status="unknown", reason="usage_unavailable"):
    return {"provider": provider, "source": _SOURCES[provider], "observed_at": None, "status": status,
            "reason": reason, "plan": None, "windows": [], "credits_available": None, "credits_unlimited": None,
            "paid_usage_enabled": None}


def _percent(value):
    return value if type(value) in (int, float) and 0 <= value <= 100 else None


def _utc_epoch(value):
    if type(value) is not int or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")
    except (OSError, ValueError, OverflowError):
        return None


def _window(identity, percent, duration=None, reset=None):
    return {"id": identity, "used_percent": _percent(percent),
            "duration_minutes": duration if type(duration) is int and 1 <= duration <= 90 * 1440 else None,
            "resets_at": _utc_epoch(reset)}


def _codex_record(account, response):
    record = _base(CODEX_SUBSCRIPTION)
    if not isinstance(account, dict) or account.get("type") != "chatgpt":
        return record | {"reason": "native_subscription_unverified"}
    observed = {"observed_at": utc_now(), "status": "partial", "reason": "quota_windows_unavailable"}
    plan = account.get("planType")
    if isinstance(plan, str) and plan in _CHATGPT_PLANS:
        observed["plan"] = plan
    if not isinstance(response, dict):
        return record | observed
    buckets = response.get("rateLimitsByLimitId")
    limits = buckets.get("codex") if isinstance(buckets, dict) else None
    if not isinstance(limits, dict):
        limits = response.get("rateLimits")
    if not isinstance(limits, dict) or limits.get("limitId", "codex") not in (None, "codex"):
        return record | observed
    windows = []
    for key in ("primary", "secondary"):
        row = limits.get(key)
        if isinstance(row, dict):
            windows.append(_window(key, row.get("usedPercent"), row.get("windowDurationMins"), row.get("resetsAt")))
    known = sum(window["used_percent"] is not None for window in windows)
    if known:
        observed.update(status="observed" if known == len(windows) else "partial",
                        reason="native_quota_observed" if known == len(windows) else "native_quota_partial")
    credits = limits.get("credits")
    if isinstance(credits, dict):
        has_credits, unlimited = credits.get("hasCredits"), credits.get("unlimited")
        if type(has_credits) is bool:
            observed["credits_available"] = has_credits
        if type(unlimited) is bool:
            observed["credits_unlimited"] = unlimited
    return record | observed | {"windows": windows}


def _claude_record(plan, result):
    record = _base(CLAUDE_SUBSCRIPTION)
    if plan not in ("pro", "max"):
        return record | {"reason": "native_subscription_unverified"}
    observed = {"observed_at": utc_now(), "status": "partial", "reason": "quota_windows_unavailable", "plan": plan}
    if not isinstance(result, dict):
        return record | observed
    seen = result.get("percentages")
    if isinstance(seen, dict):
        windows = [_window(key, seen[key]) for key in _CLAUDE_WINDOWS if key in seen and _percent(seen[key]) is not None]
        if windows:
            observed.update(status="observed", reason="native_quota_observed", windows=windows)
    if type(result.get("paid_usage_enabled")) is bool:
        observed["paid_usage_enabled"] = result["paid_usage_enabled"]
    return record | observed


def _codex_probe(timeout, directory):
    from workstreams.OS04.session_transport import NativeRejected, Pipe, _codex_command
    from workstreams.OS04.cli_adapter import _stop

    deadline = monotonic() + timeout
    command, env, work = _codex_command(directory, None)
    with subprocess.Popen(command, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, start_new_session=True) as process:
        pipe = Pipe(process)

        def rpc(identity, method, params=None):
            request = {"id": identity, "method": method}
            if params is not None:
                request["params"] = params
            if monotonic() >= deadline:
                raise TimeoutError
            pipe.send(request)
            while monotonic() < deadline:
                row = pipe.receive(deadline - monotonic())
                if row is None:
                    break
                if row.get("id") == identity:
                    if isinstance(row.get("result"), dict):
                        return row["result"]
                    raise NativeRejected(method, row.get("error"))
            raise TimeoutError

        try:
            rpc(1, "initialize", {"clientInfo": {"name": "project-os-usage", "version": "1"}})
            pipe.send({"method": "initialized"})
            account = rpc(2, "account/read", {"refreshToken": False}).get("account")
            if not isinstance(account, dict) or account.get("type") != "chatgpt":
                return _codex_record(account, None)
            try:
                limits = rpc(3, "account/rateLimits/read")
            except (OSError, ValueError):
                limits = None
            return _codex_record(account, limits)
        finally:
            pipe.selector.close()
            _stop(process)


def _claude_probe(timeout, directory):
    from workstreams.OS04 import claude_adapter

    deadline = monotonic() + timeout
    binary = claude_adapter._binary("claude")
    report = claude_adapter._auth_status(binary, CLAUDE_SUBSCRIPTION, scratch=directory, timeout=min(7, timeout))
    plan = report["plan"]
    if not report["authenticated"]:
        return _claude_record(None, None)
    remaining = deadline - monotonic()
    if remaining <= 1:
        return _claude_record(plan, None)
    # pty.fork is isolated from browser/service threads in this helper process.
    install = Path(__file__).resolve().parents[1]
    code = ("import sys; sys.path.insert(0, sys.argv.pop(1)); "
            "from workstreams.OS04.claude_usage_probe import main; main(*sys.argv[1:])")
    env = {key: value for key, value in claude_adapter._child_env(Path.home().resolve(), directory).items()
           if key in ("PATH", "HOME", "USER", "LANG", "TMPDIR")}
    with subprocess.Popen([sys.executable, "-I", "-B", "-c", code, str(install), binary, str(directory),
                           str(remaining)], cwd=directory, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True) as process:
        try:
            stdout, _ = process.communicate(timeout=remaining)
        except subprocess.TimeoutExpired:
            process.terminate()
            try:
                process.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
            return _claude_record(plan, None)
        try:
            result = json.loads(stdout) if process.returncode == 0 and len(stdout) <= 4096 else None
        except (ValueError, UnicodeError):
            result = None
        return _claude_record(plan, result)


def probe_subscriptions(provider, *, enabled=False, timeout_seconds=35):
    """Collect a small sanitized record only after explicit native telemetry opt-in."""
    if not isinstance(provider, str) or provider not in _SOURCES:
        raise ValueError("Unsupported subscription provider")
    if type(enabled) is not bool or type(timeout_seconds) is not int or not 1 <= timeout_seconds <= 45:
        raise ValueError("Invalid subscription probe options")
    if not enabled:
        return _base(provider, "disabled", "native_usage_opt_in_required")
    if sys.platform != "darwin":
        return _base(provider, "unknown", "native_isolation_unavailable")
    method = _codex_probe if provider == CODEX_SUBSCRIPTION else _claude_probe
    try:
        with TemporaryDirectory(prefix="project-os-usage-", dir="/private/tmp") as directory:
            return method(timeout_seconds, Path(directory).resolve())
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return _base(provider, "unknown", "native_usage_probe_unavailable")
