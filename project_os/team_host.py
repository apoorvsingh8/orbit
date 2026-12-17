"""Read the interactive coordinator identity anew at public CLI boundaries."""
import os

from . import sessions
from .model import require


HOST_IDS = (("codex", "CODEX_THREAD_ID"), ("claude", "CLAUDE_CODE_SESSION_ID"))
HEADLESS_FLAG = "--confirm-user-approved-headless"


def host_ids():
    return [(provider, value) for provider, key in HOST_IDS if (value := os.getenv(key))]


def interactive():
    origin = os.getenv("CODEX_INTERNAL_ORIGINATOR_OVERRIDE", "").lower()
    return bool(host_ids() or origin in {"codex desktop", "codex_desktop"} or os.getenv("CLAUDECODE") == "1")


def coordinator(root):
    hosts = host_ids()
    require(len(hosts) == 1,
            "Interactive dispatch held. The host must expose exactly one CODEX_THREAD_ID or "
            "CLAUDE_CODE_SESSION_ID. Report the missing or ambiguous host identity.")
    provider, reference = hosts[0]
    parent = sessions._base(root)
    matches = []
    for path in parent.iterdir() if parent.exists() else ():
        if path.is_symlink() or not path.is_dir():
            continue
        row = sessions._load(path, required=False)
        if (row and row.get("id") == path.name and row.get("source") == "adopted"
                and row.get("session_type") == "orchestrator"
                and row.get("provider") == provider + "-subscription" and row.get("reference") == reference):
            matches.append(path.name)
    require(len(matches) == 1,
            "Interactive dispatch held. Track this exact host conversation in this workspace with team --track.")
    return matches[0]


def headless(root, confirmed):
    if not interactive():
        return
    coordinator(root)
    require(confirmed, "Managed dispatch held. Use team --visible-plan and team --visible-attach, "
            f"or pass {HEADLESS_FLAG} for an explicit user request to run managed headless work.")


def visible(root, planned_coordinator):
    if interactive():
        require(coordinator(root) == planned_coordinator,
                "Visible worker plan must name the current tracked coordinator.")
