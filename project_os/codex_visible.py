"""Verify first-party Codex Desktop observations for an operator-owned workflow.

The coordinator calls Desktop's native tools. Orbit's subprocess has no
documented interface for invoking those tools or creating Desktop sidebar rows.
These checks consume decoded results directly from the tool caller. They are
not an authorization boundary for JSON provided by a worker.
"""

from pathlib import Path

from .codex_wake import _included_limits, _thread_id


def included_usage(usage):
    """Check the Codex bucket from Desktop get_usage_limits before a native turn."""
    if not isinstance(usage, dict) or usage.get("ordinaryUsageAllowed") is not True:
        return False
    buckets = usage.get("rateLimitsByLimitId")
    limits = buckets.get("codex") if isinstance(buckets, dict) else usage.get("rateLimits")
    if not isinstance(limits, dict) or limits.get("limitId") != "codex":
        return False
    plan = limits.get("planType")
    return plan in ("plus", "pro", "prolite") and _included_limits(limits, plan)


def _matches(row, reference, root, host_id):
    if (not isinstance(row, dict) or row.get("id") != reference or row.get("kind") != "codex"
            or row.get("hostId") != host_id or row.get("parentThreadId") is not None):
        return False
    cwd = row.get("cwd")
    return isinstance(cwd, str) and Path(cwd).is_absolute() and Path(cwd).resolve() == root


def visible_worker(root, reference, *, project_id, before, sidebar, detail, host_id="local"):
    """Confirm the returned create_thread ID in Desktop recents and read_thread.

    `before` contains the coordinator ID and every formerly bound worker ID.
    The caller obtains `reference` from a new native create_thread result and
    records the confirmed reference before giving the workstream another turn.
    A missed recents entry is unverified and must not trigger a second creation.
    """
    if (not _thread_id(reference) or not project_id or not host_id or reference in before
            or not isinstance(sidebar, dict) or not isinstance(detail, dict)):
        return False
    try:
        workspace = Path(root).resolve(strict=True)
        rows = sidebar.get("threads")
        if not workspace.is_dir() or not isinstance(rows, list):
            return False
        matches = [row for row in rows if _matches(row, reference, workspace, host_id)]
        return (len(matches) == 1 and matches[0].get("projectId") == project_id
                and _matches(detail.get("thread"), reference, workspace, host_id))
    except (OSError, RuntimeError, ValueError):
        return False


def completed_turn(root, reference, turn_id, detail, *, host_id="local"):
    """Verify an exact completed Desktop turn on the expected chat and host."""
    if not _thread_id(reference) or not _thread_id(turn_id) or not isinstance(detail, dict):
        return False
    try:
        workspace = Path(root).resolve(strict=True)
        turns = detail.get("turns")
        if (not workspace.is_dir() or not _matches(detail.get("thread"), reference, workspace, host_id)
                or not isinstance(turns, list)):
            return False
        matching = [turn for turn in turns if isinstance(turn, dict) and turn.get("id") == turn_id]
        return len(matching) == 1 and matching[0].get("status") == "completed" and matching[0].get("error") is None
    except (OSError, RuntimeError, ValueError):
        return False
