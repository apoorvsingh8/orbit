#!/usr/bin/env python3
"""Manual, opt-in live smoke test for the Orbit team queue. NOT part of unittest discovery.

Spends three tiny included-subscription Claude turns (claude-sonnet-5-5 only; no Codex, no API key,
Claude Usage credits must be OFF) inside a disposable temp workspace and temp toolkit install.

    ORBIT_QUEUE_SMOKE=verified python3 -B tests/live_queue_smoke.py [--timeout 300]

Sequence: setup -> pause -> enqueue {a,b} -> steer b (replaced in place) -> resume (consumer wakes)
-> start-now c while work is active -> poll to completion -> verify arithmetic -> cleanup.
Output is one sanitized JSON report: session IDs, states and timings only (no briefs or candidate text).

Side effect outside the temp dir: setup writes a receipt ~/.orbit-team/<workspace-id>.json (the
checkout cannot opt itself in). It is revoked with `team --disable` in the cleanup step.
"""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

MODEL = "claude-sonnet-5-5"
SOURCE = Path(__file__).resolve().parents[1]
FORMAT = " Reply with only the final integer and nothing else."
# task id -> (brief, expected answer). b is first queued with a decoy that steering must replace.
TASKS = {"a": ("What is 17 + 25?" + FORMAT, "42"),
         "b": ("What is 9 * 8?" + FORMAT, "72"),
         "c": ("What is 100 - 37?" + FORMAT, "63")}
DECOY_B = "What is 2 + 2?" + FORMAT


class Failure(Exception):
    pass


def check(condition, message):
    if not condition:
        raise Failure(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--timeout", type=float, default=300, help="Seconds to wait for all workers")
    args = parser.parse_args()
    if sys.platform != "darwin" or os.getenv("ORBIT_QUEUE_SMOKE") != "verified":
        sys.exit("Refusing to run. macOS only; set ORBIT_QUEUE_SMOKE=verified to confirm included quota "
                 "and disabled Claude Usage credits.")
    if not shutil.which("claude"):
        sys.exit("The claude CLI is not on PATH.")

    started = time.monotonic()
    timings, report = {}, {"model": MODEL, "checks": {}}

    def mark(name):
        timings[name] = round(time.monotonic() - started, 2)

    with tempfile.TemporaryDirectory(prefix="orbit-queue-smoke-") as directory:
        base = Path(directory).resolve()
        workspace, install = base / "workspace", base / "toolkit"
        workspace.mkdir()

        def run(*argv, body=None):
            done = subprocess.run([sys.executable, "-B", *map(str, argv)], input=json.dumps(body) if body is not None else "",
                                  text=True, capture_output=True, timeout=240, cwd=base)
            if done.returncode:
                raise Failure(f"{Path(str(argv[0])).name} {' '.join(map(str, argv[1:3]))} exited {done.returncode}: "
                              + done.stderr.strip()[-300:])
            return json.loads(done.stdout)

        def cli(*argv, body=None):
            return run(install / "orbit", "--root", workspace, *argv, body=body)

        def queue():
            return {i["id"]: i for i in cli("team", "--queue-status")["items"]}

        enabled = False
        try:
            run(SOURCE / "setup.py", "--workspace", workspace, "--install-dir", install, "--standalone",
                "--plans", "claude", "--team-route", "claude=" + MODEL, "--team-turns", "6",
                "--claude-credits-off", "--no-browser", "--no-launch")
            enabled = True
            mark("setup")
            for key in TASKS:
                cli("task", "add", key, "Arithmetic " + key, "--scope", key + ".txt")
            auth = cli("team", "--status")["authorization"]
            check(auth.get("enabled") and list(auth["routes"]) == ["claude"] and auth["routes"]["claude"] == MODEL,
                  "Only the claude-sonnet-5-5 route may be enabled")

            paused = cli("team", "--queue-pause")
            check(paused["paused"] is True, "pause did not take effect")
            queued = cli("team", "--enqueue", body={"tasks": {"a": TASKS["a"][0], "b": DECOY_B}})
            check(queued["queued"] == ["a", "b"] and queued["paused"], "enqueue while paused failed")
            before = queue()["b"]["digest"]
            steered = cli("team", "--steer", "b", body={"brief": TASKS["b"][0]})
            check(steered["action"] == "replaced_queued", "steer should replace a queued brief in place")
            after = queue()
            check(after["b"]["digest"] != before and after["b"]["seq"] == 2, "steer must change digest, keep position")
            mark("paused_enqueue_steer")
            time.sleep(4)  # a paused queue must not dispatch anything
            check(all(i["state"] == "queued" for i in queue().values()), "paused queue dispatched work")
            report["checks"]["pause_blocks_dispatch"] = True
            report["checks"]["steer_replaced_in_place"] = True

            resumed = cli("team", "--queue-resume")
            check(resumed["paused"] is False and not str(resumed["consumer"]).startswith(("not_started", "unauth")),
                  "resume did not wake the consumer: " + str(resumed["consumer"]))
            report["resume_consumer"] = resumed["consumer"]
            mark("resumed")
            now = cli("team", "--start-now", body={"tasks": {"c": TASKS["c"][0]}})
            check(now["queued"] == ["c"], "start-now did not queue c")
            report["start_now_consumer"] = now["consumer"]
            mark("start_now")

            first_seen, done_at = {}, {}
            deadline = time.monotonic() + args.timeout
            while time.monotonic() < deadline:
                items = queue()
                for key, item in items.items():
                    if item["session"]:
                        first_seen.setdefault(key, round(time.monotonic() - started, 2))
                    if item["state"] == "completed":
                        done_at.setdefault(key, round(time.monotonic() - started, 2))
                check(not any(i["state"] == "failed" for i in items.values()),
                      "a worker failed: " + json.dumps({k: i["note"] for k, i in items.items() if i["state"] == "failed"}))
                if len(done_at) == len(TASKS):
                    break
                time.sleep(2)
            else:
                raise Failure("timed out; states: " + json.dumps({k: i["state"] for k, i in queue().items()}))
            mark("all_completed")
            final = queue()
            sessions = {key: final[key]["session"] for key in TASKS}
            check(all(sessions.values()) and len(set(sessions.values())) == 3, "each task needs its own session")

            watched = cli("team", "--watch", *sessions.values(), "--results")
            check(watched["completed"], "watch reports an unfinished session")
            answers = {}
            for key, sid in sessions.items():
                text = watched["candidates"][sid].strip().strip("`").strip().rstrip(".")
                answers[key] = text if re.fullmatch(r"-?\d+", text) else "<non-integer reply, %d chars>" % len(text)
            report["verified"] = {key: answers[key] == TASKS[key][1] for key in TASKS}
            check(all(report["verified"].values()),
                  "wrong or malformed candidates for: " + ",".join(k for k, ok in report["verified"].items() if not ok))
            check(answers["b"] != "4", "steered task b used the decoy brief")
            report["checks"]["steered_brief_used"] = True

            report["sessions"] = sessions
            report["providers"] = sorted({r["provider"] for r in watched["sessions"]})
            check(report["providers"] == ["claude-subscription"], "unexpected provider: " + str(report["providers"]))
            report["seconds_to_dispatch"] = first_seen
            report["seconds_to_complete"] = done_at
            report["final_counts"] = cli("team", "--queue-status")["counts"]
            for sid in sessions.values():
                cli("command", body={"action": "sessions.cancel", "request_id": "close-" + sid, "payload": {"id": sid}})
            report["result"] = "PASS"
        except Failure as exc:
            report["result"] = "FAIL"
            report["reason"] = str(exc)
        finally:
            if enabled:
                try:
                    cli("team", "--queue-pause")
                    cli("team", "--disable")  # removes ~/.orbit-team/<workspace-id>.json
                    report["cleanup"] = "authorization revoked"
                except Exception as exc:  # report, never mask the primary result
                    report["cleanup"] = "revoke FAILED: %s; remove ~/.orbit-team/ receipt manually" % type(exc).__name__
            time.sleep(1)
            mark("total")
            report["timings_seconds"] = timings
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0 if report["result"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
