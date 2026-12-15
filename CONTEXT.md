# Project OS contributor context

The `project-os` checkout launcher and `python3 -m project_os` share the same CLI. Installations run from a checkout, including the bundled dashboard assets and optional agent skill. Python 3.10 or later and a POSIX host are assumed. The optional login service uses macOS launchd.

- `project_os/` contains command routing, durable workspace state, queue and mission integration, and the dashboard server.
- `workstreams/OS01/dashboard/` contains the static browser client. `workstreams/OS02/project-orchestrator/` contains the optional agent skill, workspace templates and macOS monitor manager.
- `workstreams/OS03/` through `workstreams/OS07/` contain graph and mission planning, provider adapters, telemetry and knowledge, recovery, and authorization and budgets.
- `tests/` covers integrated behavior. Workstream tests cover their component boundaries.

Run the synthetic suite from the checkout root.

```sh
sh scripts/test-offline.sh
```

The [GitHub Actions example](docs/ci-example.yml) is an inactive reference configuration for the same suite.

Project events are the durable source for replay. Keep cache data rebuildable. Review execution scope and approval checks before changing the queue or artifact publisher. Desktop host status and persisted activity have separate sources and freshness rules.
