"""Manage this user's Project OS monitor LaunchAgent on macOS."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import NamedTuple
from xml.parsers.expat import ExpatError

if sys.platform == "darwin":
    import fcntl
    import pwd


LAUNCHCTL = "/bin/launchctl"
INTERVAL = 15
STARTUP_TIMEOUT = 90
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


class ServiceError(ValueError):
    """An unsafe or unsuccessful LaunchAgent operation."""


class HostRequirement(NamedTuple):
    source: str
    activity: bool = False
    continuous: bool = False
    advance: bool = False


class HostReadiness:
    def __init__(self, definition: dict, requirement: HostRequirement, baseline: dict):
        self.definition = definition
        self.requirement = requirement
        self.started_at = datetime.now().astimezone()
        activity = baseline.get("activity", {})
        self.activity_baseline = _activity_times(activity, requirement.source)

    def check(self, status: dict) -> dict | None:
        requirement = self.requirement
        if requirement.activity:
            activity = status.get("activity")
            if not _fresh_activity(activity, requirement.source, self.started_at):
                return None
            observed = _activity_times(activity, requirement.source)
            advanced = 0
            for thread_id, updated_at in observed.items():
                prior = self.activity_baseline.setdefault(thread_id, updated_at)
                advanced += updated_at > prior
            if requirement.advance and (not advanced or activity.get("continuous") is not True):
                return None
            return {
                "signal": "persisted_activity", "source": requirement.source,
                "last_poll_at": activity["last_poll_at"],
                "last_observed_at": max(row["observed_at"] for row in activity["threads"]),
                "last_updated_at": max(observed.values()).astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "registered": activity["registered"], "advanced_count": advanced,
            }
        if not _fresh_host(status, requirement.source, self.started_at):
            return None
        if requirement.continuous and (
            status.get("continuous") is not True
            or status.get("continuous_source") != requirement.source
            or not _after(status.get("last_poll_at"), self.started_at)
        ):
            return None
        return {
            "signal": "runtime_status", "source": requirement.source,
            "last_observed_at": max(row["observed_at"] for row in status["threads"]),
            "continuity_verified": requirement.continuous,
            "registered": len(status["threads"]),
        }


class MonitorAgent:
    def __init__(self, root: Path, user: str | None, agents_dir: Path | None):
        if sys.platform != "darwin":
            raise ServiceError("macOS launchd is required")
        account = pwd.getpwnam(user) if user else pwd.getpwuid(os.getuid())
        if account.pw_uid == 0 or account.pw_uid != os.getuid() or os.getuid() != os.geteuid():
            raise ServiceError("run as the selected logged-in user without sudo")
        self.root = root.expanduser().resolve(strict=True)
        if not self.root.is_dir() or self.root.stat().st_uid != account.pw_uid:
            raise ServiceError("workspace must be a directory owned by the selected user")
        home = Path(account.pw_dir)
        self.directory = (agents_dir or home / "Library" / "LaunchAgents").expanduser().absolute()
        self.uid = account.pw_uid
        self.domain = f"gui/{self.uid}"
        suffix = hashlib.sha256(os.fsencode(self.root)).hexdigest()[:24]
        self.label = f"com.project-os.monitor.{suffix}"
        self.target = f"{self.domain}/{self.label}"
        self.plist = self.directory / f"{self.label}.plist"
        self.parked = self.directory / f"{self.label}.plist.stopped"
        self.previous = self.directory / f"{self.label}.plist.previous"

    @staticmethod
    def launchctl(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            [LAUNCHCTL, *args], capture_output=True, text=True, timeout=30,
            env={"PATH": SYSTEM_PATH, "LC_ALL": "C"},
        )

    def require_domain(self) -> None:
        result = self.launchctl("print", self.domain)
        if result.returncode:
            raise ServiceError(f"login domain {self.domain} is unavailable: {result.stderr.strip()}")

    def spec(self, command: Path, python_dir: str, *, fleet: bool = False) -> dict:
        return {
            "Label": self.label,
            "ProgramArguments": [
                str(command), "--root", str(self.root), "service", "run",
                "--mode", "monitor", "--interval", str(INTERVAL),
                *(["--fleet"] if fleet else []),
            ],
            "WorkingDirectory": str(self.root),
            "EnvironmentVariables": {
                "PATH": f"{python_dir}:{SYSTEM_PATH}",
                "PYTHONDONTWRITEBYTECODE": "1",
            },
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": INTERVAL,
        }

    @contextmanager
    def management_lock(self, *, create: bool):
        if create:
            self.directory.mkdir(mode=0o700, exist_ok=True)
        try:
            descriptor = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            yield
            return
        try:
            info = os.fstat(descriptor)
            if info.st_uid != self.uid or info.st_mode & 0o022:
                raise ServiceError("LaunchAgents directory must be user-owned and protected from other writers")
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            yield
        finally:
            os.close(descriptor)

    def installed_file(self) -> tuple[Path | None, dict | None]:
        paths = [path for path in (self.plist, self.parked) if os.path.lexists(path)]
        if len(paths) > 1:
            raise ServiceError("both active and stopped definitions exist for this label")
        if not paths:
            return None, None
        path = paths[0]
        return path, self.read_definition(path)

    def read_definition(self, path: Path) -> dict:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != self.uid or info.st_mode & 0o077:
            raise ServiceError(f"unsafe LaunchAgent definition: {path}")
        try:
            document = plistlib.loads(path.read_bytes())
            command = Path(document["ProgramArguments"][0])
            python_dir = document["EnvironmentVariables"]["PATH"].split(":", 1)[0]
            if not command.is_absolute() or not Path(python_dir).is_absolute():
                raise ValueError("relative command")
            if document != self.spec(command, python_dir, fleet=document["ProgramArguments"][-1] == "--fleet"):
                raise ValueError("unexpected definition")
        except (ExpatError, IndexError, KeyError, TypeError, ValueError, plistlib.InvalidFileException) as exc:
            raise ServiceError(f"unrecognized LaunchAgent definition at {path}") from exc
        return document

    def loaded(self, installed: Path | None) -> dict:
        result = self.launchctl("print", self.target)
        if result.returncode:
            if result.returncode == 113 and "Could not find service" in result.stderr:
                self.require_domain()
                return {"loaded": False}
            raise ServiceError(f"cannot inspect {self.target}: {result.stderr.strip()}")
        fields = dict(re.findall(r"^\t([\w ]+) = ([^\n]+)$", result.stdout, re.MULTILINE))
        if installed != self.plist or fields.get("path") != str(self.plist):
            raise ServiceError(f"loaded label {self.target} does not belong to this definition")
        state = fields.get("state", "unknown")
        pid, exit_code = fields.get("pid"), fields.get("last exit code")
        return {
            "loaded": True,
            "state": state,
            "pid": int(pid) if pid and pid.isdecimal() else None,
            "last_exit_code": int(exit_code) if exit_code and re.fullmatch(r"-?[0-9]+", exit_code) else None,
        }

    def status(self) -> dict:
        installed, definition = self.installed_file()
        return {
            "project": str(self.root),
            "mode": "monitor",
            "interval_seconds": INTERVAL,
            "fleet": bool(definition and definition["ProgramArguments"][-1] == "--fleet"),
            "label": self.label,
            "domain": self.domain,
            "definition": str(installed) if installed else None,
            "stopped": installed == self.parked,
            "rollback_available": os.path.lexists(self.previous),
            **self.loaded(installed),
        }

    def requested_spec(self, binary: Path, *, fleet: bool = False) -> dict:
        command = binary.expanduser().absolute()
        if not command.is_file() or not os.access(command, os.X_OK):
            raise ServiceError("binary must be an executable file")
        python3 = shutil.which("python3")
        if not python3 or not Path(python3).is_absolute():
            raise ServiceError("use an absolute Python 3.10+ installation on PATH")
        python_dir = str(Path(python3).parent)
        if ":" in python_dir:
            raise ServiceError("Python executable directory cannot contain a colon")
        return self.spec(command, python_dir, fleet=fleet)

    def write_definition(self, destination: Path, document: dict, *, replace: bool) -> None:
        with tempfile.NamedTemporaryFile(dir=self.directory, prefix=".project-os-", delete=False) as staged:
            staged_path = Path(staged.name)
            try:
                plistlib.dump(document, staged)
                staged.flush()
                os.fsync(staged.fileno())
                if replace:
                    os.replace(staged_path, destination)
                else:
                    os.link(staged_path, destination)
            finally:
                staged_path.unlink(missing_ok=True)

    def bootstrap(self) -> None:
        result = self.launchctl("bootstrap", self.domain, str(self.plist))
        if result.returncode:
            raise ServiceError(f"bootstrap failed: {result.stderr.strip()}")
        if not self.loaded(self.plist)["loaded"]:
            raise ServiceError("bootstrap returned success but the LaunchAgent is not loaded")

    def unload(self, installed: Path | None) -> None:
        if not self.loaded(installed)["loaded"]:
            return
        result = self.launchctl("bootout", self.target)
        deadline = time.monotonic() + 25
        while self.loaded(installed)["loaded"]:
            if result.returncode or time.monotonic() >= deadline:
                detail = result.stderr.strip() or "timed out waiting for launchd to remove the service"
                raise ServiceError(f"failed to unload {self.target}: {detail}")
            time.sleep(0.1)

    def install(self, binary: Path, *, fleet: bool = False, host: HostRequirement | None = None, timeout: int = STARTUP_TIMEOUT) -> dict:
        requested = self.requested_spec(binary, fleet=fleet)
        self.require_domain()
        with self.management_lock(create=True):
            installed, current = self.installed_file()
            loaded = self.loaded(installed)
            if current is not None and current != requested:
                raise ServiceError("the existing definition differs. Use upgrade to change the definition")
            if loaded["loaded"]:
                proof = self.verify_existing(requested, host, timeout) if host else None
                return _with_proof(self.status(), proof)

            previous_tick = self.service_snapshot().get("last_tick_at") if host else None
            readiness = self.host_readiness(requested, host) if host else None
            if installed == self.parked:
                self.parked.rename(self.plist)
            elif installed is None:
                self.write_definition(self.plist, requested, replace=False)

            proof = None
            try:
                self.bootstrap()
                if readiness:
                    proof = self.wait_for_tick(previous_tick, timeout, readiness=readiness)
            except (OSError, ServiceError, subprocess.SubprocessError):
                if readiness:
                    self.unload(self.plist)
                if not self.loaded(self.plist)["loaded"]:
                    if installed == self.parked:
                        self.plist.rename(self.parked)
                    elif installed is None:
                        self.plist.unlink()
                raise
            return _with_proof(self.status(), proof)

    def service_snapshot(self) -> dict:
        directory = self.root
        for component in (".project-os", "service", "status.json"):
            directory /= component
            if directory.is_symlink():
                raise ServiceError(f"service status path contains a symlink at {component}")
        try:
            document = json.loads(directory.read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return {}
        if not isinstance(document, dict) or not isinstance(document.get("service"), dict):
            return {}
        return document["service"]

    def wait_for_tick(self, previous_tick: str | None, timeout: int, *,
                      readiness: HostReadiness | None = None) -> dict | None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            launch = self.loaded(self.plist)
            snapshot = self.service_snapshot()
            tick = snapshot.get("last_tick_at")
            if (launch.get("state") == "running" and launch.get("pid")
                    and isinstance(tick, str) and tick and tick != previous_tick
                    and snapshot.get("mode") == "monitor" and snapshot.get("status") == "current"
                    and snapshot.get("interval_seconds") == INTERVAL):
                if readiness is None:
                    return None
                proof = readiness.check(self.host_status(readiness.definition))
                if proof:
                    return {**proof, "monitor_tick_at": tick}
            time.sleep(0.25)
        if readiness:
            requirement = readiness.requirement
            detail = "persisted activity advance" if requirement.advance else (
                "continuous runtime observations" if requirement.continuous else "fresh observations"
            )
            raise ServiceError(f"no new monitor tick with {detail} from {requirement.source}")
        raise ServiceError("no fresh monitor tick from the replacement LaunchAgent")

    def activate_definition(self, installed: Path, requested: dict, timeout: int, *,
                            host: HostRequirement | None = None) -> dict | None:
        previous_tick = None
        if installed == self.plist:
            self.service_snapshot()
            self.unload(installed)
            previous_tick = self.service_snapshot().get("last_tick_at")
        self.write_definition(installed, requested, replace=True)
        if installed == self.plist:
            readiness = self.host_readiness(requested, host) if host else None
            self.bootstrap()
            return self.wait_for_tick(previous_tick, timeout, readiness=readiness)
        return None

    def host_status(self, definition: dict) -> dict:
        try:
            result = subprocess.run(
                [definition["ProgramArguments"][0], "--root", str(self.root), "host-sync", "status"],
                cwd=self.root, capture_output=True, text=True, timeout=5,
                env={**os.environ, **definition["EnvironmentVariables"]},
            )
            report = json.loads(result.stdout) if result.returncode == 0 else {}
        except (OSError, subprocess.TimeoutExpired, ValueError):
            return {}
        return report if isinstance(report, dict) else {}

    def host_readiness(self, definition: dict, host: HostRequirement) -> HostReadiness:
        baseline = self.host_status(definition) if host.advance else {}
        return HostReadiness(definition, host, baseline)

    def verify_existing(self, definition: dict, host: HostRequirement, timeout: int) -> dict:
        previous_tick = self.service_snapshot().get("last_tick_at")
        return self.wait_for_tick(previous_tick, timeout, readiness=self.host_readiness(definition, host))

    def verify_host(self, host: HostRequirement, timeout: int) -> dict:
        installed, definition = self.installed_file()
        if installed != self.plist or not self.loaded(installed)["loaded"]:
            raise ServiceError("host verification requires a loaded monitor")
        proof = self.verify_existing(definition, host, timeout)
        if self.installed_file() != (installed, definition):
            raise ServiceError("monitor definition changed during host verification")
        return _with_proof(self.status(), proof)

    def restart(self, timeout: int, *, host: HostRequirement | None = None) -> dict:
        with self.management_lock(create=False):
            installed, definition = self.installed_file()
            if installed != self.plist:
                raise ServiceError("restart requires an active definition. Use install to resume a parked monitor")
            proof = self.activate_definition(installed, definition, timeout, host=host)
            return _with_proof({**self.status(), "verified_tick": True}, proof)

    def upgrade(self, binary: Path, timeout: int, *, fleet: bool | None = None, host: HostRequirement | None = None) -> dict:
        with self.management_lock(create=False):
            installed, current = self.installed_file()
            if installed is None:
                raise ServiceError("install this project's LaunchAgent before upgrading")
            if host and installed == self.parked:
                raise ServiceError("resume the parked monitor before requiring a live source")
            if fleet is None:
                fleet = current["ProgramArguments"][-1] == "--fleet"
            requested = self.requested_spec(binary, fleet=fleet)
            if current == requested:
                proof = self.verify_existing(requested, host, timeout) if host else None
                return _with_proof({**self.status(), "changed": False}, proof)
            old_command = Path(current["ProgramArguments"][0])
            new_command = Path(requested["ProgramArguments"][0])
            if not old_command.is_file() or not os.access(old_command, os.X_OK):
                raise ServiceError("retain the running version's executable before upgrading")
            if old_command != new_command and old_command.samefile(new_command):
                raise ServiceError("use a distinct executable or keep the same executable when changing service settings")
            saved = self.read_definition(self.previous) if os.path.lexists(self.previous) else None
            self.write_definition(self.previous, current, replace=True)
            try:
                proof = self.activate_definition(installed, requested, timeout, host=host)
            except (OSError, ServiceError, subprocess.SubprocessError) as error:
                # The old definition is durable even if the manager is interrupted.
                if self.read_definition(installed) == current and (
                    installed == self.parked or self.loaded(installed)["loaded"]
                ):
                    if saved:
                        self.write_definition(self.previous, saved, replace=True)
                    raise ServiceError(f"upgrade stopped before replacing the previous definition: {error}") from error
                try:
                    self.activate_definition(installed, current, timeout)
                except (OSError, ServiceError, subprocess.SubprocessError) as recovery:
                    raise ServiceError(f"upgrade failed: {error}. Restore failed: {recovery}. Previous definition retained") from error
                if saved:
                    self.write_definition(self.previous, saved, replace=True)
                raise ServiceError(f"upgrade failed and the previous definition was restored: {error}") from error
            return _with_proof({**self.status(), "changed": True, "verified_tick": installed == self.plist}, proof)

    def rollback(self, timeout: int) -> dict:
        with self.management_lock(create=False):
            installed, current = self.installed_file()
            if installed is None or not os.path.lexists(self.previous):
                raise ServiceError("no previous definition is available for this installed LaunchAgent")
            previous = self.read_definition(self.previous)
            binary = Path(previous["ProgramArguments"][0])
            if not binary.is_file() or not os.access(binary, os.X_OK):
                raise ServiceError("the previous executable is unavailable")
            if current != previous or (installed == self.plist and not self.loaded(installed)["loaded"]):
                self.activate_definition(installed, previous, timeout)
                return {**self.status(), "changed": True, "verified_tick": installed == self.plist}
            return {**self.status(), "changed": False}

    def remove(self, *, uninstall: bool) -> dict:
        with self.management_lock(create=False):
            installed, _ = self.installed_file()
            if uninstall and os.path.lexists(self.previous):
                self.read_definition(self.previous)
            self.unload(installed)
            if uninstall:
                if installed:
                    installed.unlink()
                self.previous.unlink(missing_ok=True)
            elif installed == self.plist:
                self.plist.rename(self.parked)
            return self.status()


def _iso_time(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.utcoffset() is not None else None


def _after(value: object, boundary: datetime) -> bool:
    moment = _iso_time(value)
    return moment is not None and moment > boundary


def _activity_times(activity: object, source: str) -> dict[str, datetime]:
    if not isinstance(activity, dict) or activity.get("source") != source:
        return {}
    rows = activity.get("threads")
    if not isinstance(rows, list):
        return {}
    times = {}
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("thread_id"), str):
            timestamp = _iso_time(row.get("updated_at"))
            if timestamp:
                times[row["thread_id"]] = timestamp
    return times


def _fresh_activity(activity: object, source: str, boundary: datetime) -> bool:
    if (not isinstance(activity, dict) or activity.get("state") != "current"
            or activity.get("sample_mode") != "scheduled"):
        return False
    if activity.get("poll_outcome") != "current" or not _after(activity.get("last_poll_at"), boundary):
        return False
    times = _activity_times(activity, source)
    rows = activity.get("threads", [])
    registered = activity.get("registered")
    return bool(
        times and type(registered) is int and len(times) == len(rows) == registered
        and all(row.get("state") == "current" and _after(row.get("observed_at"), boundary) for row in rows)
    )


def _with_proof(status: dict, proof: dict | None) -> dict:
    return {**status, "host_verification": proof} if proof else status


def _fresh_host(status: dict, source: str, boundary: datetime) -> bool:
    rows = status.get("threads")
    if status.get("state") != "current" or not isinstance(rows, list) or not rows:
        return False
    for row in rows:
        if not isinstance(row, dict) or row.get("source") != source or row.get("state") != "current":
            return False
        if not _after(row.get("observed_at"), boundary):
            return False
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--user", help="logged-in short account name, defaulting to the caller")
    parser.add_argument("--agents-dir", type=Path, help="alternate definition directory for isolated tests")
    subcommands = parser.add_subparsers(dest="action", required=True)
    install = subcommands.add_parser("install")
    install.add_argument("--binary", type=Path, required=True, help="trusted Project OS executable")
    upgrade = subcommands.add_parser("upgrade")
    upgrade.add_argument("--binary", type=Path, required=True, help="trusted candidate executable at a distinct path")
    install.add_argument("--fleet", action="store_true")
    upgrade.add_argument("--fleet", action=argparse.BooleanOptionalAction, default=None)
    restart = subcommands.add_parser("restart")
    rollback = subcommands.add_parser("rollback")
    verify = subcommands.add_parser("verify-host")
    for action in (install, upgrade, restart, verify):
        requirements = action.add_mutually_exclusive_group(required=action is verify)
        requirements.add_argument("--expect-host-source", choices=("codex_desktop", "codex_app_server"))
        requirements.add_argument("--expect-activity-source", choices=("codex_app_server_stdio",))
        action.add_argument("--require-host-continuity", action="store_true")
        action.add_argument("--require-activity-advance", action="store_true")
    for action in (install, upgrade, restart, rollback, verify):
        action.add_argument("--wait-seconds", type=int, choices=range(1, 601), metavar="1..600", default=STARTUP_TIMEOUT)
    for name in ("status", "stop", "uninstall"):
        subcommands.add_parser(name)
    args = parser.parse_args()
    host = None
    if args.action in ("install", "upgrade", "restart", "verify-host"):
        if args.require_host_continuity and not args.expect_host_source:
            parser.error("--require-host-continuity needs --expect-host-source")
        if args.require_activity_advance and not args.expect_activity_source:
            parser.error("--require-activity-advance needs --expect-activity-source")
        if args.expect_host_source:
            host = HostRequirement(args.expect_host_source, continuous=args.require_host_continuity)
        elif args.expect_activity_source:
            host = HostRequirement(args.expect_activity_source, activity=True, advance=args.require_activity_advance)

    try:
        agent = MonitorAgent(args.root, args.user, args.agents_dir)
        if args.action == "install":
            result = agent.install(args.binary, fleet=args.fleet, host=host, timeout=args.wait_seconds)
        elif args.action == "upgrade":
            result = agent.upgrade(args.binary, args.wait_seconds, fleet=args.fleet, host=host)
        elif args.action == "restart":
            result = agent.restart(args.wait_seconds, host=host)
        elif args.action == "verify-host":
            result = agent.verify_host(host, args.wait_seconds)
        elif args.action == "rollback":
            result = agent.rollback(args.wait_seconds)
        elif args.action == "status":
            result = agent.status()
        else:
            result = agent.remove(uninstall=args.action == "uninstall")
    except (KeyError, OSError, subprocess.SubprocessError, ServiceError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 1
    print(json.dumps({"ok": True, **result}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
