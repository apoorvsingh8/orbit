"""External behavioral checks of the generated app, independent of project receipts."""

from contextlib import contextmanager
from hashlib import sha256
from http import HTTPStatus
import json
import re
import secrets
import subprocess
import sys
import time
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import ProxyHandler, Request, build_opener

from test_v17_accept_browser import run_browser


LOOPBACK = re.compile(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})(?:/|\s|$)")
HTTP = build_opener(ProxyHandler({}))
BOOT = r"""
import ctypes
import json
from pathlib import Path
import resource
import runpy
import sqlite3
import sys

source, writable, *args = sys.argv[1:]
source, writable = (str(Path(path).resolve(strict=True)) for path in (source, writable))
paths = [source, writable, str(Path(sys.base_prefix).resolve()), "/usr/lib", "/System/Library"]
roots = " ".join(f'(subpath {json.dumps(path)})' for path in paths)
ancestors = set(Path(source).parents) | set(Path(writable).parents)
metadata = " ".join(f'(literal {json.dumps(str(path))})' for path in ancestors)
profile = (
    f'(version 1)(deny default)(allow file-read* {roots} (literal "/dev/urandom"))'
    f"(allow file-read-metadata {metadata})"
    f"(allow file-write* (subpath {json.dumps(writable)}))"
    '(allow network-inbound (local ip "localhost:*"))'
    '(allow network-bind (local ip "localhost:*"))'
)
sandbox = ctypes.CDLL("/usr/lib/libsandbox.dylib")
if sandbox.sandbox_init(profile.encode(), 0, None) != 0:
    raise SystemExit("Unable to confine generated application")
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024**2, 8 * 1024**2))
resource.setrlimit(resource.RLIMIT_CPU, (20, 20))
sys.path.insert(0, source)
sys.argv = [str(Path(source) / "app.py"), *args]
runpy.run_path(sys.argv[0], run_name="__main__")
"""


@contextmanager
def running_application(tree, runtime, environment):
    launcher = tree / "app.py"
    assert launcher.is_file() and not launcher.is_symlink(), "The merged application has no regular app.py"
    assert sys.platform == "darwin", "The generated-app QA runner needs the supported macOS sandbox"
    output = runtime / "application.log"
    with output.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-c", BOOT, str(tree), str(runtime),
             "--host", "127.0.0.1", "--port", "0",
             "--db", str(runtime / "expenses.sqlite")],
            cwd=tree, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline and process.poll() is None:
                with output.open("rb") as stream:
                    capture = stream.read(16 * 1024).decode("utf-8", errors="replace")
                match = LOOPBACK.search(capture)
                if match and int(match[1]) <= 65535:
                    yield f"http://127.0.0.1:{match[1]}"
                    return
                time.sleep(0.05)
            raise AssertionError("Generated app did not start on a loopback URL")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=4)


def request(origin, method, path, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    message = Request(origin + path, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        response = HTTP.open(message, timeout=4)
    except HTTPError as error:
        response = error
    with response:
        body = response.read(256 * 1024)
        value = json.loads(body) if body else None
        return response.status, value


def rows(origin):
    status, result = request(origin, "GET", "/api/expenses")
    assert status == HTTPStatus.OK and isinstance(result.get("expenses"), list), "Expense list response differs"
    return result["expenses"]


def expense_path(record):
    identity = record["id"]
    assert isinstance(identity, (str, int)) and not isinstance(identity, bool) and str(identity), "Expense ID is missing"
    return "/api/expenses/" + quote(str(identity), safe="")


def check_expense_application(tree, runtime, environment):
    runtime.mkdir(mode=0o700)
    marker = secrets.token_hex(6)
    sample = {"description": f"Transit {marker}", "amount": "12.37", "category": "Travel",
              "date": "2026-02-14", "updated": f"Train {marker}"}
    item = {"description": f"Lunch {marker}", "amount_cents": 2499, "category": "Food", "date": "2026-02-12"}
    with running_application(tree, runtime, environment) as origin:
        assert rows(origin) == [], "A fresh app starts with pre-populated or shared records"
        status, _ = request(origin, "POST", "/api/expenses", {**item, "amount_cents": -5})
        assert status in (400, 422) and rows(origin) == [], "Invalid amount was accepted or mutated storage"
        status, _ = request(origin, "POST", "/api/expenses", item)
        assert status == HTTPStatus.CREATED, "Expense creation failed"
        created, = rows(origin)
        assert {key: created[key] for key in item} == item, "API changed the submitted expense"
        path = expense_path(created)
        status, _ = request(origin, "PATCH", path, {"amount_cents": 2501})
        assert status in (200, 204), "Expense amount update failed"
        updated, = rows(origin)
        assert updated["id"] == created["id"] and updated["amount_cents"] == 2501, "Exact cents did not survive PATCH"
        run_browser(runtime / "browser-first", origin, sample, "create", environment=environment)
        visible = {entry["description"]: entry for entry in rows(origin)}
        assert len(visible) == 2 and visible[sample["description"]]["amount_cents"] == 1237, "Rendered form did not persist exact cents"
        assert visible[sample["description"]]["category"] == sample["category"], "Rendered category did not persist"
        assert visible[sample["description"]]["date"] == sample["date"], "Rendered date did not persist"
        snapshot = visible[sample["description"]]
    database = runtime / "expenses.sqlite"
    assert database.is_file() and database.stat().st_size > 0, "App did not create the requested database"
    with running_application(tree, runtime, environment) as origin:
        visible = {entry["description"]: entry for entry in rows(origin)}
        assert len(visible) == 2 and visible[sample["description"]] == snapshot, "Stored app data did not survive restart"
        assert visible[item["description"]]["amount_cents"] == 2501, "Updated cents did not survive restart"
        status, _ = request(origin, "DELETE", path)
        assert status in (200, 204), "API deletion failed"
        run_browser(runtime / "browser-second", origin, sample, "edit", environment=environment)
        edited, = rows(origin)
        assert edited["description"] == sample["updated"] and edited["id"] == snapshot["id"], "Browser edit did not update the existing database row"
        run_browser(runtime / "browser-third", origin, sample, "delete", environment=environment)
        assert rows(origin) == [], "Browser deletion did not reach the durable API"
    with running_application(tree, runtime, environment) as origin:
        assert rows(origin) == [], "Deleted records returned after restart"
    return {"database_sha256": sha256(database.read_bytes()).hexdigest(), "browser": "passed", "crud": "passed"}
