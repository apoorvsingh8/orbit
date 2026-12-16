"""Route explicit per-project operations to the local enrollment registry."""

from pathlib import Path

from workstreams.OS03.project_registry import ProjectRegistry

from .model import require


def manage(root, args):
    registry = ProjectRegistry(root)
    if args.action == "overview":
        from collections import Counter
        from .store import Store

        def summary(folder):
            state = Store(folder).replay()[1]
            tasks = state["tasks"]
            return {"id": state["project"]["id"], "total": len(tasks),
                    "counts": dict(Counter(t["status"] for t in tasks.values()))}

        rows = [summary(root)]
        for item in registry.list():
            try:
                rows.append(summary(registry.select(item["id"])))
            except (OSError, ValueError, RuntimeError):
                rows.append({"id": item["id"], "status": "unavailable"})
        return rows
    if args.action == "add":
        require(Path(args.path).resolve() != registry.journal.store.root,
                "The registry host is already available as the default project")
        return registry.enroll(args.id, args.path)
    if args.action == "list":
        return registry.list()
    if args.action == "select":
        return {"id": args.id, "root": str(registry.select(args.id))}
    if args.action == "remove":
        return registry.remove(args.id)
    return registry.tick(args.id)


def public(root):
    if not (root / ".project-os/events").is_dir():
        return []
    return ProjectRegistry(root).public_projects()


def monitor_enrollments(root, interval):
    registry = ProjectRegistry(root)
    results = []
    for project in registry.list(explicit_only=True):
        key = project["id"]
        if Path(project["root"]) == root:
            continue
        try:
            result = registry.tick(key, interval=interval)
        except (OSError, ValueError):
            results.append({"id": key, "status": "unavailable"})
        else:
            health = result["service"]
            results.append({"id": key, "status": health["status"], "last_tick_at": health["last_tick_at"]})
    return results
