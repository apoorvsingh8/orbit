"""Private, isolated QA child. Only the sandboxed test path imports candidate code."""

import ctypes
import hashlib
from html.parser import HTMLParser
import json
import marshal
import os
from pathlib import Path
import posixpath
import resource
import sys
import unittest
from urllib.parse import urlsplit


def confine():
    # Only unittest gets scratch writes. Deny network, process creation and source writes.
    if sys.platform != "darwin":
        return False
    paths = [Path.cwd(), Path(os.__file__).resolve().parent,
             Path("/usr/lib"), Path("/System/Library")]
    roots = " ".join(f'(subpath {json.dumps(str(path))})' for path in paths)
    policy = f"(version 1)(deny default)(allow file-read* {roots})"
    if sys.argv[1] == "python-tests":
        scratch = Path.cwd().parent / "scratch"
        if os.environ.get("TMPDIR") != str(scratch) or scratch.is_symlink() or not scratch.is_dir():
            return False
        # SQLite checks each ancestor for symlinks before opening a database.
        ancestors = " ".join(f'(literal {json.dumps(str(path))})' for path in scratch.parents)
        policy += f"(allow file-read-metadata {ancestors})"
        policy += f"(allow file-read* file-write* (subpath {json.dumps(str(scratch))}))"
    sandbox = ctypes.CDLL("/usr/lib/libsandbox.dylib")
    return sandbox.sandbox_init(policy.encode(), 0, None) == 0


def run_tests():
    if sys.argv[1] == "python-tests":
        # Load the interpreter's SQLite dylib before confinement. -I -S excludes
        # site and candidate imports until after the sandbox has been installed.
        import sqlite3  # noqa: F401
    try:
        active = confine()
    except (AttributeError, OSError):
        active = False
    if not active:
        return 3
    # Keep stdout/stderr and test-provided text away from the receipt.
    report = os.dup(1)
    os.dup2(2, 1)
    sys.path.insert(0, os.getcwd())
    if sys.argv[1] == "probe":
        request = json.load(sys.stdin)
        import app
        value = getattr(app, request["function"])(*request["args"])
        if type(value) not in (str, int, bool, type(None)):
            return 1
        os.write(report, json.dumps(value, ensure_ascii=False).encode("utf-8"))
        return 0
    suite = unittest.defaultTestLoader.discover(".", pattern="test*.py")
    result = unittest.TestResult()
    suite.run(result)
    if not result.wasSuccessful() or result.skipped or result.expectedFailures:
        return 1
    if not 1 <= result.testsRun <= 10000:
        return 2
    os.write(report, str(result.testsRun).encode("ascii"))
    return 0


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.title = self.body = self.content = False
        self.tags = []
        self.assets = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        values = dict(attrs)
        if tag in ("img", "script", "link"):
            key = "href" if tag == "link" else "src"
            if key in values or tag != "script":
                self.assets.append(values.get(key) or "")

    def handle_endtag(self, tag):
        if tag in self.tags:
            del self.tags[len(self.tags) - 1 - self.tags[::-1].index(tag):]

    def handle_data(self, data):
        if data.strip():
            self.title |= "title" in self.tags
            self.body |= "body" in self.tags
            self.content |= ("body" in self.tags and "script" not in self.tags
                             and "style" not in self.tags and "title" not in self.tags)


def smoke(path, files):
    page = Page()
    page.feed(Path(path).read_text(encoding="utf-8"))
    page.close()
    assets = []
    for url in page.assets:
        parsed = urlsplit(url)
        target = posixpath.normpath(posixpath.join(posixpath.dirname(path), parsed.path))
        if parsed.scheme or parsed.netloc or not parsed.path or target.lstrip("/") not in files:
            return {"passed": False, "reason": "unverified_asset"}
        target = target.lstrip("/")
        if not Path(target).stat().st_size:
            return {"passed": False, "reason": "empty_asset"}
        assets.append(target)
    return {"passed": bool(page.title and page.body and page.content), "assets": sorted(set(assets)),
            "title_present": page.title, "body_content": page.content}


def inspect(files):
    checks = []
    for path in files:
        kind = "compile" if path.endswith(".py") else "html"
        if kind == "html" and not path.endswith(".html"):
            continue
        try:
            if kind == "compile":
                code = compile(Path(path).read_text(encoding="utf-8"), path, "exec", dont_inherit=True)
                result = {"passed": True, "bytecode_sha256": hashlib.sha256(marshal.dumps(code)).hexdigest()}
            else:
                result = smoke(path, files)
        except SyntaxError as error:
            result = {"passed": False, "reason": "syntax", "line": error.lineno}
        except (ValueError, OverflowError, RecursionError, AssertionError):
            result = {"passed": False, "reason": "invalid_source"}
        checks.append({"kind": kind, "path": path, **result})
    print(json.dumps(checks))


if __name__ == "__main__":
    resource.setrlimit(resource.RLIMIT_FSIZE, (262144, 262144))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (4, 4))
    if sys.platform.startswith("linux"):
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    if sys.argv[1] in {"python-tests", "probe"}:
        sys.exit(run_tests())
    inspect(sys.argv[2:])
