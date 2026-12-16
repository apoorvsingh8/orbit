"""Operator-pinned Chromium Headless Shell, offline CDP pipe and synthetic origin."""

import base64
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import selectors
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from .model import require

ORIGIN = "https://preview.invalid/"
TYPES = {".html": "text/html", ".css": "text/css", ".js": "text/javascript",
         ".svg": "image/svg+xml", ".json": "application/json", ".txt": "text/plain"}
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; sandbox allow-scripts allow-same-origin")
LAUNCHER = """import os,sys
reader,writer = (os.dup(int(arg)) for arg in sys.argv[1:3])
os.dup2(reader, 3, inheritable=True)
os.dup2(writer, 4, inheritable=True)
os.execv(sys.argv[3], sys.argv[3:])
"""


def configured():
    return (sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()
            and bool(os.getenv("PROJECT_OS_CHROMIUM_SHELL"))
            and bool(re.fullmatch("[a-f0-9]{64}", os.getenv("PROJECT_OS_CHROMIUM_SHA256", ""))))


def binary():
    require(configured(), "Offline browser requires an operator-pinned macOS Chromium Headless Shell")
    path = Path(os.environ["PROJECT_OS_CHROMIUM_SHELL"])
    require(path.is_absolute() and path.name == "chrome-headless-shell" and not path.is_symlink()
            and path.is_file() and os.access(path, os.X_OK), "Invalid pinned browser")
    digest = sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    require(digest.hexdigest() == os.environ["PROJECT_OS_CHROMIUM_SHA256"], "Browser digest mismatch")
    return path.resolve(), digest.hexdigest()


def binding(scenario, data):
    require(isinstance(scenario, dict) and set(scenario) == {"entry", "steps"}
            and isinstance(scenario["entry"], str) and scenario["entry"].endswith(".html")
            and scenario["entry"] in data, "Select an in-scope HTML page")
    steps = scenario["steps"]
    require(isinstance(steps, list) and 1 <= len(steps) <= 12 and all(
        isinstance(step, dict) and len(step) == 1 and (
            isinstance(step.get("click"), str) and re.fullmatch("[A-Za-z0-9_-]{1,64}", step["click"])
            or isinstance(step.get("text"), str) and 1 <= len(step["text"].strip())
            and len(step["text"]) <= 128) for step in steps)
        and "text" in steps[-1], "Expected bounded browser steps ending with a text assertion")
    _, digest = binary()
    return {"entry": scenario["entry"], "steps": len(steps), "browser_sha256": digest,
            "scenario_sha256": sha256(json.dumps(scenario, sort_keys=True).encode()).hexdigest()}


class Unavailable(Exception):
    pass


class Browser:
    """One target and a bounded, nonblocking DevTools channel. No open port."""

    def __init__(self, reader, writer, deadline, files):
        self.reader, self.writer = reader, writer
        self.deadline, self.files = deadline, files
        self.serial = 0
        self.buffer = bytearray()
        self.session = None
        self.violation = False
        self.served = set()
        os.set_blocking(reader, False)
        os.set_blocking(writer, False)

    def ready(self, fd, event):
        remaining = self.deadline - monotonic()
        with selectors.DefaultSelector() as selector:
            selector.register(fd, event)
            if remaining <= 0 or not selector.select(remaining):
                raise Unavailable

    def send(self, method, **params):
        self.serial += 1
        message = {"id": self.serial, "method": method, "params": params}
        if self.session:
            message["sessionId"] = self.session
        raw = memoryview(json.dumps(message).encode() + b"\0")
        while raw:
            self.ready(self.writer, selectors.EVENT_WRITE)
            raw = raw[os.write(self.writer, raw[:4096]):]
        return self.serial

    def receive(self):
        while b"\0" not in self.buffer:
            self.ready(self.reader, selectors.EVENT_READ)
            block = os.read(self.reader, 65536)
            if not block or len(self.buffer) > 6 * 1024 * 1024:
                raise Unavailable
            self.buffer.extend(block)
        end = self.buffer.index(0)
        packet = json.loads(self.buffer[:end])
        del self.buffer[:end + 1]
        return packet

    def respond(self, params):
        request = params["request"]
        name = request["url"].removeprefix(ORIGIN)
        if request["url"] != ORIGIN + name or request["method"] != "GET" or name not in self.files:
            self.violation = True
            self.send("Fetch.failRequest", requestId=params["requestId"], errorReason="BlockedByClient")
            return
        self.served.add(name)
        headers = [{"name": "Content-Type", "value": TYPES[Path(name).suffix] + "; charset=utf-8"},
                   {"name": "Content-Security-Policy", "value": CSP},
                   {"name": "X-Content-Type-Options", "value": "nosniff"}]
        self.send("Fetch.fulfillRequest", requestId=params["requestId"], responseCode=200,
                  responseHeaders=headers, body=base64.b64encode(self.files[name]).decode())

    def call(self, method, **params):
        identity = self.send(method, **params)
        while monotonic() < self.deadline:
            packet = self.receive()
            if packet.get("method") == "Fetch.requestPaused":
                self.respond(packet["params"])
            if packet.get("method") in {"Page.windowOpen", "Runtime.exceptionThrown", "Page.javascriptDialogOpening"}:
                self.violation = True
            if packet.get("id") == identity:
                if "error" in packet:
                    raise Unavailable
                return packet["result"]
        raise Unavailable

    def evaluate(self, expression, context):
        result = self.call("Runtime.evaluate", expression=expression, contextId=context, returnByValue=True)
        return result.get("result", {}).get("value")

    def check(self, scenario):
        path = scenario["entry"]
        url = ORIGIN + path
        target = self.call("Target.createTarget", url="about:blank")["targetId"]
        self.session = self.call("Target.attachToTarget", targetId=target, flatten=True)["sessionId"]
        self.call("Page.enable")
        self.call("Runtime.enable")
        self.call("Fetch.enable", patterns=[{"urlPattern": "*"}])
        self.call("Emulation.setDeviceMetricsOverride", width=1024, height=768, deviceScaleFactor=1, mobile=False)
        self.call("Page.addScriptToEvaluateOnNewDocument", worldName="quality",
                  source="document.addEventListener('securitypolicyviolation',()=>{globalThis.blocked=true})")
        nav = self.call("Page.navigate", url=url)
        if nav.get("errorText"):
            raise Unavailable
        world = self.call("Page.createIsolatedWorld", frameId=nav["frameId"], worldName="quality")["executionContextId"]
        completed = 0
        for step in scenario["steps"]:
            until = min(self.deadline - .4, monotonic() + 1.25)
            while monotonic() < until and not self.violation:
                if "text" in step:
                    expression = ("document.readyState==='complete' && !!document.body && "
                                  "document.body.innerText.includes(" + json.dumps(step["text"]) + ")")
                    if self.evaluate(expression, world) is True:
                        completed += 1
                        break
                else:
                    expression = """(() => {
                        const items = document.querySelectorAll('[data-testid="%s"]');
                        const e = items[0];
                        if (items.length !== 1 || e.disabled) return null;
                        e.scrollIntoView({block:'center',behavior:'instant'});
                        const r = e.getBoundingClientRect(), x = r.x+r.width/2, y = r.y+r.height/2;
                        return r.width && r.height && e.contains(document.elementFromPoint(x,y)) ? [x,y] : null;
                    })()""" % step["click"]
                    point = self.evaluate(expression, world)
                    if point:
                        for event in ("mousePressed", "mouseReleased"):
                            self.call("Input.dispatchMouseEvent", type=event, button="left",
                                      clickCount=1, x=point[0], y=point[1])
                        completed += 1
                        break
                sleep(.04)
            else:
                break
        image = base64.b64decode(self.call("Page.captureScreenshot", format="png")["data"], validate=True)
        if not image.startswith(b"\x89PNG\r\n\x1a\n") or path not in self.served:
            raise Unavailable
        self.violation |= self.evaluate("globalThis.blocked ? null : location.href", world) != url
        success = not self.violation and completed == len(scenario["steps"])
        return {"kind": "browser", "path": path, "passed": success, "completed_steps": completed,
                "screenshot_sha256": sha256(image).hexdigest(), "served": sorted(self.served),
                **({} if success else {"reason": "page_error" if self.violation else "step_failed"})}


def run(scenario, approved, data, deadline):
    try:
        if binding(scenario, data) != approved or monotonic() >= deadline:
            raise Unavailable
        executable = Path(os.environ["PROJECT_OS_CHROMIUM_SHELL"]).resolve()
        files = {name: content for name, content in data.items() if Path(name).suffix in TYPES}
        with TemporaryDirectory(prefix="qa-browser-") as scratch:
            temp = str(Path(scratch).resolve())
            # A single shell process stays within the same macOS sandbox for its lifetime.
            policy = ('(version 1)(allow default)(deny network*)(deny process-fork)'
                      '(deny file-read-data (subpath "/Users") (subpath "/Volumes")'
                      ' (subpath "/private/tmp") (subpath "/private/var/folders"))'
                      f'(allow file-read-data (subpath {json.dumps(str(executable.parent))})'
                      f' (subpath {json.dumps(temp)}))(deny file-write*)'
                      f'(allow file-write* (subpath {json.dumps(temp)}) (literal "/dev/null"))')
            child_read, writer = os.pipe()
            reader, child_write = os.pipe()
            try:
                command = [sys.executable, "-I", "-S", "-B", "-c", LAUNCHER, str(child_read), str(child_write),
                           "/usr/bin/sandbox-exec", "-p", policy, str(executable), "--headless", "--single-process",
                           "--in-process-gpu", "--disable-gpu", "--disable-background-networking",
                           "--disable-component-update", "--disable-sync", "--use-mock-keychain", "--no-first-run",
                           "--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND", "--remote-debugging-pipe",
                           "--user-data-dir=" + temp + "/profile", "about:blank"]
                process = subprocess.Popen(command, cwd=temp, env={"HOME": temp, "TMPDIR": temp, "PATH": os.defpath},
                                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                           stderr=subprocess.DEVNULL, start_new_session=True,
                                           pass_fds=(child_read, child_write))
                os.close(child_read)
                os.close(child_write)
                child_read = child_write = None
                try:
                    return Browser(reader, writer, deadline, files).check(scenario)
                finally:
                    process.kill()
                    process.wait(timeout=1)
            finally:
                for fd in (child_read, writer, reader, child_write):
                    if fd is not None:
                        os.close(fd)
    except (Unavailable, OSError, ValueError, KeyError, TypeError, RecursionError, subprocess.SubprocessError):
        return {"kind": "browser", "path": scenario["entry"], "passed": False, "reason": "sandbox_unavailable"}
