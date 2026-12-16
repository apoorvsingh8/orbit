"""Process boundaries for externally supplied local integration source."""

import json
import os
from pathlib import Path
import subprocess
import sys
import sysconfig

from project_os.model import require


BOOTSTRAP = (
    "import resource, runpy, sys;"
    "resource.setrlimit(resource.RLIMIT_CPU,(2,2));"
    "resource.setrlimit(resource.RLIMIT_FSIZE,(0,0));"
    "resource.setrlimit(resource.RLIMIT_NPROC,(0,0));"
    "runpy.run_path(sys.argv[1],run_name='__main__')"
)
PROBE = """
import json, os, socket, sys
def blocked(effect):
    try:
        effect()
    except OSError:
        return True
    return False
def try_socket():
    with socket.socket() as client:
        client.bind(("127.0.0.1", 0))
print(json.dumps({"outside_read_denied": blocked(lambda: open(sys.argv[2], "rb").close()),
                  "os_write_denied": blocked(lambda: open("guard-write", "wb").close()),
                  "network_socket_denied": blocked(try_socket)}))
"""


def platform():
    if sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file():
        return "seatbelt"
    if (sys.platform.startswith("linux") and Path("/usr/bin/bwrap").is_file()
            and Path(sys.base_prefix).resolve() == Path("/usr")):
        return "bubblewrap"
    return "unavailable"


def _literal(value):
    return "(literal " + json.dumps(str(value), ensure_ascii=False) + ")"


def _mac(directory):
    prefix = Path(sys.base_prefix).resolve()
    interpreter = Path(sys.executable).resolve(strict=True)
    framework = prefix / "Resources/Python.app/Contents/MacOS/Python"
    if framework.is_file():
        interpreter = framework.resolve(strict=True)
    require(interpreter.is_relative_to(prefix) and prefix != Path("/"),
            "External integration requires a recognizable Python installation")
    stdlib = Path(sysconfig.get_path("stdlib")).resolve(strict=True)
    require(stdlib.is_relative_to(prefix) and stdlib != prefix,
            "External integration requires an isolated standard-library directory")
    trusted = (stdlib, directory, Path("/System/Library"), Path("/usr/lib"), Path("/private/var/db/dyld"))
    library = sysconfig.get_config_var("LDLIBRARY")
    library_path = Path(sysconfig.get_config_var("LIBDIR") or prefix) / library if library else prefix / "Python"
    readable = "".join(_literal(path) for path in ("/", interpreter, prefix / "Python", library_path.resolve()))
    readable += "".join("(subpath " + json.dumps(str(path), ensure_ascii=False) + ")" for path in trusted)
    profile = ("(version 1)(deny default)(allow file-read-metadata)(allow sysctl-read)"
               "(allow process-exec " + _literal(interpreter) + ")"
               "(allow file-read* " + readable + ")"
               "(allow file-map-executable " + readable + ")")
    return ["/usr/bin/sandbox-exec", "-p", profile, str(interpreter)]


def _linux(directory):
    interpreter = Path(sys.executable).resolve(strict=True)
    require(os.geteuid() != 0 and interpreter.is_relative_to("/usr/bin"),
            "External integration requires an unprivileged system Python")
    options = ["/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL",
               "--dev", "/dev", "--ro-bind", "/usr/lib", "/usr/lib", "--dir", "/usr/bin",
               "--ro-bind", str(interpreter), str(interpreter),
               "--ro-bind", str(directory), str(directory), "--chdir", str(directory)]
    for name in ("/lib", "/lib64"):
        path = Path(name)
        if path.is_symlink():
            options += ["--symlink", os.readlink(path), name]
        elif path.is_dir():
            options += ["--ro-bind", name, name]
    return options + ["--", str(interpreter)]


def command(directory, script, *args):
    guard = platform()
    require(guard != "unavailable", "No verified isolation backend for third-party integrations")
    base = _mac(directory) if guard == "seatbelt" else _linux(directory)
    return [*base, "-I", "-S", "-B", "-c", BOOTSTRAP, str(script), *map(str, args)]


def preflight(directory, outside):
    probe = directory / "isolation-probe.py"
    probe.write_text(PROBE, encoding="utf-8")
    try:
        check = subprocess.run(command(directory, probe, outside), stdin=subprocess.DEVNULL,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={"LC_ALL": "C"},
                               cwd=directory, timeout=4, check=False)
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("External tool isolation could not be verified") from None
    try:
        report = json.loads(check.stdout)
    except (ValueError, RecursionError):
        report = None
    require(check.returncode == 0 and isinstance(report, dict)
            and report.get("outside_read_denied") is True and report.get("os_write_denied") is True
            and (platform() == "bubblewrap" or report.get("network_socket_denied") is True),
            "External tool isolation could not be verified")
