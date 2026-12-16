"""Run the built-in Claude /usage panel in a guarded, disposable terminal."""

import json
import os
from pathlib import Path
import re
import signal
from time import monotonic, sleep

from . import claude_adapter


_SCREEN_LIMIT = 256 * 1024
_CSI = re.compile(rb"\x1b\[[0-?]*[ -/]*[@-~]")
_OSC = re.compile(rb"\x1b\].*?(?:\x07|\x1b\\)", re.DOTALL)
_TRUST = re.compile(r"trust this (?:folder|workspace)", re.I)
_SELECTED_YES = re.compile(r"❯(?:(?!exit|no,).){0,40}?yes.{0,25}trust this folder", re.I)
_SELECTED_NO = re.compile(r"❯.{0,14}no.{0,16}exit", re.I)
_PROMPT = re.compile(r"for shortcuts|shift\+tab to (?:cycle|change mode)", re.I)
_USAGE_MENU = re.compile(
    r"/\s*u\s*s\s*a\s*g\s*e\s+(?:"
    r"(?:show|view|check|display)\s+(?:(?:your|current|plan|subscription)\s+){0,4}usage\b"
    r"|show\s+session\s+cost(?:\s*,\s*|\s+)plan\s+usage\b)",
    re.I,
)
_WINDOW_LABEL = r"current\s+(?:session|week(?:\s*\([^)]{1,48}\))?)"
_WINDOW = re.compile(
    rf"(?P<label>{_WINDOW_LABEL})(?:(?!{_WINDOW_LABEL}|usage credits|extra usage).){{0,240}}?"
    r"(?<![\d.])(?P<percent>\d{1,3}(?:\.\d{1,2})?)\s*%\s*used\b",
    re.I,
)
_CREDIT = re.compile(
    r"\b(?:usage credits|extra usage)\s*:?\s*(?:are\s+|is\s+)?"
    r"(not enabled|disabled|turned off|off|enabled|turned on|on)\b",
    re.I,
)


def visible(screen):
    """Fold terminal decorations in memory for projection from a known English UI."""
    return " ".join(_CSI.sub(b" ", _OSC.sub(b" ", screen)).decode("utf-8", errors="replace").split())


def parse_usage(screen):
    """Extract just known quota windows and an explicit credits switch."""
    text = visible(screen)
    values = {}
    for match in _WINDOW.finditer(text):
        label = match.group("label").casefold()
        value = float(match.group("percent"))
        if not 0 <= value <= 100:
            continue
        identity = None
        if label.startswith("current session"):
            identity = "current_session"
        elif label.startswith("current week"):
            qualifier = label.removeprefix("current week").strip()
            identity = {"": "current_week", "(all models)": "current_week",
                        "(sonnet only)": "current_week_sonnet", "(sonnet)": "current_week_sonnet"}.get(qualifier)
        if identity is not None:
            values.setdefault(identity, set()).add(value)
    states = {match.group(1).casefold() in ("on", "enabled", "turned on") for match in _CREDIT.finditer(text)}
    return {"percentages": {key: next(iter(found)) for key, found in values.items() if len(found) == 1},
            "paid_usage_enabled": next(iter(states)) if len(states) == 1 else None}


def _collect(fd, deadline, *, wait):
    import select

    end = min(deadline, monotonic() + wait)
    data = bytearray()
    while monotonic() < end and len(data) < _SCREEN_LIMIT:
        if not select.select([fd], [], [], max(0, end - monotonic()))[0]:
            break
        try:
            chunk = os.read(fd, min(8192, _SCREEN_LIMIT - len(data)))
        except OSError:
            break
        if not chunk:
            break
        if b"\x1b[6n" in chunk:
            os.write(fd, b"\x1b[1;1R")
        data.extend(chunk)
    return bytes(data)


def _is_fixture_prompt(screen, work):
    """Trust exactly the freshly created folder displayed in the native dialog."""
    aliases = (str(work), str(work).removeprefix("/private"))
    return bool(_TRUST.search(screen) and any(re.search(
        r"(?:^|\s)" + re.escape(alias) + r"(?=\s|$)", screen) for alias in aliases))


def _interact(fd, deadline, work):
    initial = visible(_collect(fd, deadline, wait=4))
    if not _is_fixture_prompt(initial, work):
        return {}
    selected = _SELECTED_YES.search(initial)
    if selected is None and _SELECTED_NO.search(initial):
        os.write(fd, b"\x1b[A")
        selected = _SELECTED_YES.search(visible(_collect(fd, deadline, wait=1.5)))
    if selected is None or monotonic() >= deadline:
        return {}
    os.write(fd, b"\r")
    ready = visible(_collect(fd, deadline, wait=6))
    if _TRUST.search(ready) or not _PROMPT.search(ready) or monotonic() >= deadline:
        return {}
    os.write(fd, b"/usage")
    menu = visible(_collect(fd, deadline, wait=1.5))
    if not _USAGE_MENU.search(menu) or monotonic() >= deadline:
        return {}
    os.write(fd, b"\r")
    return parse_usage(_collect(fd, deadline, wait=10))


def _terminate(pid, fd):
    os.close(fd)
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGKILL):
        try:
            waited, _ = os.waitpid(pid, os.WNOHANG)
        except ChildProcessError:
            return
        if waited:
            return
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass
        sleep(.08)
    os.waitpid(pid, 0)


def main(binary, folder, timeout):
    import fcntl
    import pty
    import struct
    import termios

    root = Path(folder).resolve(strict=True)
    work = root / "workspace"
    work.mkdir(mode=0o700)
    wrapper = claude_adapter._isolated_runtime(root)
    if wrapper is None or claude_adapter._managed_configuration_present(Path.home().resolve()):
        print("{}")
        return
    env = claude_adapter._child_env(Path.home().resolve(), root)
    env.pop("CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC")
    env.update(TERM="xterm-256color", DISABLE_TELEMETRY="1", DISABLE_AUTOUPDATER="1",
               DISABLE_ERROR_REPORTING="1")
    command = [*wrapper, binary, *claude_adapter._SAFE_FLAGS, "--strict-mcp-config", "--mcp-config",
               '{"mcpServers":{}}', "--tools", "", "--no-chrome", "--permission-mode", "dontAsk"]
    deadline = monotonic() + max(0, float(timeout) - .5)

    def terminate(*_):
        raise SystemExit(1)

    signal.signal(signal.SIGTERM, terminate)
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(work)
        os.execve(command[0], command, env)
    try:
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 44, 132, 0, 0))
        print(json.dumps(_interact(fd, deadline, work)))
    finally:
        _terminate(pid, fd)
