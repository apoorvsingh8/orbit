"""Manual macOS same-thread transport check. No personal thread or project access.

ORBIT_TEST_CODEX_WAKE=verified python3 -B tests/live_codex_wake.py
Requires a file-backed ChatGPT login, sandbox-exec and a Codex CLI supporting
Unix app-server sockets. Uses two included turns per run. Each run creates a
new disposable project and thread. The original client stays connected while
the Orbit runner attaches to that same loaded thread for the second turn.

The harness queues a prerequisite and dependent QA task, checks the replies,
records CLI evidence and observes automatic stop. The read-only model has no
tools. This proves context reuse and wake delivery, not autonomous project
edits, worker dispatch, Desktop rendering or native scheduled automation.
The production adapter checks acceptance only. This fixture also inspects
the two synthetic replies from the original client to verify completion.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from project_os import backlog, chat_wake, sessions, team_queue, codex_wake as wake
from project_os.__main__ import parser, run
from project_os.store import Store
from workstreams.OS04 import cli_adapter, session_transport


def trial(owner, work):
    model = "gpt-6.2-sol"
    if not wake._included(owner):
        raise RuntimeError("No verified included capacity")
    models = wake._rpc(owner, 4, "model/list", {"limit": 50})["data"]
    if model not in [row["model"] for row in models]:
        raise RuntimeError("Model unavailable")
    setup = wake._rpc(owner, 5, "thread/start", {
        "model": model, "modelProvider": "openai", "cwd": str(work), "sandbox": "read-only",
        "approvalPolicy": "never", "developerInstructions": (
            "Synthetic Orbit transport test. Do not use tools. The harness independently records evidence. "
            "On the first coordinator check respond only with the integer result of 17+25. "
            "On the next coordinator check respond only with twice your previous answer.")})
    reference = setup["thread"]["id"]
    if setup.get("model") != model or setup.get("sandbox", {}).get("type") != "readOnly":
        raise RuntimeError("Wrong route")
    print("isolated thread", reference, flush=True)

    def cli(*args):
        return run(parser().parse_args(["--root", str(work), *args]))

    store = Store(work)
    store.transact(lambda _: ("project.created", {"id": "fixture"}), creating=True)
    chat = sessions.track_chat(work, "codex", reference)
    cli("agent", "register", "tester", "--provider", "codex", "--capability", "general",
        "--session-ref", "smoke", "--scope", ".")
    tasks = [{"id": key, "title": key, "brief": "Synthetic " + key, "scopes": [key + ".txt"],
              "role": role, "dependencies": deps, "acceptance": "Verify integer"}
             for key, role, deps in (("base", "build", []), ("qa", "test", ["base"]))]
    backlog.plan(work, {"tasks": tasks})
    queued = team_queue.enqueue(work, {"tasks": {t["id"]: t["brief"] for t in tasks}})
    if queued["queued"] != ["base", "qa"]:
        raise RuntimeError("Fixture queue setup failed")
    # A newly allocated thread has no rollout to resume until it receives its
    # first real input. Seed it once from the original, still-connected client.
    if not wake._included(owner):
        raise RuntimeError("No verified included capacity")
    wake._rpc(owner, 8, "turn/start", {"threadId": reference, "input": [
        {"type": "text", "text": "First coordinator check. What is 17 + 25? Return the integer only.", "text_elements": []}]})
    runner = None
    try:
        for index, (key, expected) in enumerate([("base", "42"), ("qa", "84")], 1):
            end = time.monotonic() + 90
            active = False
            while time.monotonic() < end:
                time.sleep(.25)
                state = chat_wake.status(store) if runner else {"last_delivery": "delivered"}
                if runner and not state["enabled"]:
                    raise RuntimeError("Early stop: " + state["reason"])
                thread = wake._rpc(owner, 6, "thread/read", {"threadId": reference, "includeTurns": False})["thread"]
                if thread["status"]["type"] == "idle" and state["last_delivery"] == "delivered":
                    thread = wake._rpc(owner, 7, "thread/read", {"threadId": reference, "includeTurns": True})["thread"]
                if thread["id"] != reference or thread["cwd"] != str(work):
                    raise RuntimeError("Unexpected identity")
                active |= thread["status"]["type"] == "active"
                if (thread["status"]["type"] == "idle" and len(thread["turns"]) == index
                        and state["last_delivery"] == "delivered"):
                    break
            else:
                raise RuntimeError("No verified same-thread turn")
            turn = thread["turns"][-1]
            messages = [i["text"].strip() for i in turn["items"] if i["type"] == "agentMessage"]
            if turn["status"] != "completed" or not messages or messages[-1] != expected:
                raise RuntimeError("Unexpected synthetic reply")
            if index == 1:
                chat_wake.start(store, session=chat["id"], qa_task="qa", interval=15, max_wakes=1, confirm=True)
            claim = cli("assign", key, "tester")["claim"]
            (work / (key + ".txt")).write_text(messages[-1] + "\n")
            cli("evidence", key, "--claim", claim, key + ".txt")
            cli("complete", key, "--claim", claim)
            if index == 1:
                runner = subprocess.Popen([sys.executable, "-B", "-m", "project_os", "--root", str(work),
                                           "chat-wake", "run"], cwd=Path(__file__).resolve().parents[1],
                                          stdout=subprocess.DEVNULL)
            print("same thread verified", index, turn["id"], "active seen", active, "evidence", key, flush=True)
        runner.wait(timeout=25)
        state = chat_wake.status(store)
        if state["state"] != "completed" or state["wakes"] != 1 or state["runner_active"]:
            raise RuntimeError("No verified automatic stop")
        print("PASS", state["state"], state["reason"])
    finally:
        if runner and runner.poll() is None:
            runner.terminate()
            runner.wait(timeout=20)


def main():
    if sys.platform != "darwin" or os.environ.get("ORBIT_TEST_CODEX_WAKE") != "verified":
        sys.exit("Explicit included-subscription opt-in required on macOS")
    with TemporaryDirectory(prefix="orbit-wake-", dir="/private/tmp") as name:
        scratch = Path(name)
        path = scratch / "socket" / "test.sock"
        path.parent.mkdir(mode=0o700)
        command, env, work = session_transport._codex_command(scratch, None)
        command[command.index("stdio://")] = "unix://" + str(path)
        # The CLI aliases this socket to its own per-user daemon directory. Allow
        # only the disposable endpoint and its matching lock outside the scratch root.
        endpoint = Path("/private/tmp") / f"codex-daemon-{os.geteuid()}" / sha256(os.fsencode(path)).hexdigest()
        lock = endpoint.with_suffix(".lock")
        if any(os.path.lexists(p) for p in (endpoint, lock)):
            raise RuntimeError("Fixture endpoint collision")
        with Path(command[2]).open("a") as profile:
            profile.write(f'(allow file-write* (literal {json.dumps(str(endpoint))}) (literal {json.dumps(str(lock))}))\n')
        os.environ["HOME"] = str(scratch)
        os.environ["ORBIT_CODEX_WAKE_SOCKET"] = str(path)
        with subprocess.Popen(command, env=env, cwd=work, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, start_new_session=True) as process:
            try:
                deadline = time.monotonic() + 10
                while not path.exists() and time.monotonic() < deadline and process.poll() is None:
                    time.sleep(.05)
                if process.poll() is not None:
                    raise RuntimeError("App server did not start")
                with wake._connect(path, 210) as owner:
                    trial(owner, work)
            finally:
                cli_adapter._stop(process)
                for item in (endpoint, lock):
                    item.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
