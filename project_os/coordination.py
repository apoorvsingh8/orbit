"""Persist minimal observations returned by Codex's real thread tools."""

from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .model import require, utc_now
from .store import encode


def observations(root):
    path = root / "registry/observations.local.yaml"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


@contextmanager
def metadata_lock(directory):
    import fcntl
    descriptor = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def observe(root, response, rows):
    with metadata_lock(root / "registry"):
        return observe_legacy(root, response, rows)


def observe_legacy(root, response, rows):
    require(rows, "Workspace has no coordination registry")
    observed_at = utc_now()
    known = {row["thread_ref"] for row in rows if row["thread_ref"]}
    if "polls" in response:
        observed = [item["thread"] for item in response["polls"]]
    else:
        observed = response["threads"]
    merged = observations(root)
    for item in observed:
        if item["id"] not in known or merged.get(item["id"], {}).get("thread_source"):
            continue
        status = item["status"]
        flags = item.get("activeFlags", [])
        if isinstance(status, dict):
            flags = status.get("activeFlags", flags)
            status = status["type"]
        require(isinstance(status, str) and status, "Invalid Codex thread status")
        require(isinstance(flags, list) and all(isinstance(flag, str) for flag in flags),
                "Invalid Codex thread activity flags")
        merged[item["id"]] = {"thread_status": status, "thread_observed_at": observed_at,
                              "thread_flags": flags}
    path = root / "registry/observations.local.yaml"
    with NamedTemporaryFile(dir=path.parent, prefix=".observations-", delete=False,
                            mode="w", encoding="utf-8", newline="\n") as stream:
        temporary = Path(stream.name)
        try:
            stream.write(encode(merged))
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    return merged
