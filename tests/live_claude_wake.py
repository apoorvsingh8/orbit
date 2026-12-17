"""Manual macOS Claude transport check with synthetic history and no chat writes.

ORBIT_TEST_CLAUDE_WAKE=verified python3 -B tests/live_claude_wake.py
Consumes one included subscription turn. This verifies resume and recall only.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_os import claude_wake as wake
from project_os.model import utc_now


def fixture(root, ref, model):
    first = {"parentUuid": None, "isSidechain": False, "userType": "external",
             "cwd": str(root), "sessionId": ref, "version": "2.1.349", "type": "user",
             "message": {"role": "user", "content": "The approved next action token is ADVANCE_GOAL."},
             "uuid": str(uuid4()), "timestamp": utc_now()}
    reply = {**first, "parentUuid": first["uuid"], "type": "assistant", "uuid": str(uuid4()),
             "message": {"role": "assistant", "id": "msg_01synthetic", "type": "message", "model": model,
                         "content": [{"type": "text", "text": "READY"}], "stop_reason": "end_turn",
                         "usage": {"input_tokens": 1, "output_tokens": 1}}}
    return json.dumps(first) + "\n" + json.dumps(reply) + "\n"


def trial(root):
    model = "claude-sonnet-5-5"
    binary = wake.adapter._binary("claude")
    ref = str(uuid4())
    session = wake._session(root, ref)
    initial = fixture(root, ref, model)
    if not wake._included():
        raise RuntimeError("No verified included quota")
    session.parent.mkdir(mode=0o700)
    try:
        session.write_text(initial)
        env = {**wake.adapter._child_env(Path.home().resolve(), root), "ANTHROPIC_DEFAULT_HAIKU_MODEL": model}
        wrapper = wake._runtime(root, session)
        wrapper[-1] += "(deny file-write* (subpath " + json.dumps(str(session.parent.parent)) + "))"
        if env.get("CLAUDE_CODE_SKIP_PROMPT_HISTORY") != "1" or not wake._bound(session, root, ref):
            raise RuntimeError("Expected isolated read-only session")
        if wake._occupied(wrapper, binary, root, ref, env):
            raise RuntimeError("Session is open")
        prompt = b"Repeat only the approved next action token from the first user message."
        child = subprocess.run([*wrapper, *wake._command(binary, model, ref)], env=env,
                               input=prompt, capture_output=True, timeout=90, cwd=root)
        result = wake.adapter._result(child.stdout) or {}
        if (child.returncode or result.get("session_id") != ref or result.get("subtype") != "success"
                or result.get("is_error") is not False or set(result.get("modelUsage", {})) != {model}
                or result.get("result", "").strip() != "ADVANCE_GOAL" or session.read_text() != initial):
            raise RuntimeError("Synthetic resume unverified")
        print("Verified Claude UUID, approved model, action recall and unchanged synthetic transcript.")
    finally:
        session.unlink(missing_ok=True)
        session.parent.rmdir()


if __name__ == "__main__":
    if sys.platform != "darwin" or os.environ.get("ORBIT_TEST_CLAUDE_WAKE") != "verified":
        sys.exit("Explicit included-subscription opt-in required on macOS")
    with TemporaryDirectory(prefix="orbit-resume-", dir="/private/tmp") as name:
        trial(Path(name).resolve())
