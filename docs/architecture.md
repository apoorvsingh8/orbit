# Architecture

Project OS is a local project coordinator. A toolkit checkout supplies the CLI, dashboard, and supervision code. A workspace supplies the project ledger, configuration, artifacts, and private service state. The CLI binds operations to one resolved workspace root. Federation gives selected operations access to explicitly enrolled roots, each with its own task and activity state.

```mermaid
flowchart TD
    Operator[Operator or authorized host] --> CLI[Project OS CLI]
    CLI --> Core[Project event ledger]
    Core --> Cache[SQLite projection]
    CLI --> Service[Workspace monitor or execute runner]
    Service --> Core
    Service --> Queue[Service journal and budgets]
    Service --> Telemetry[Registered-thread metadata cache]
    Codex[Supported Codex metadata source] --> Telemetry
    Queue --> Adapter[Approved provider adapter]
    Adapter --> Result[Private result]
    Result --> Check[Artifact checks and publisher]
    Check --> Artifact[Workspace artifact and evidence]
    Artifact --> Core
    Core --> Dashboard[Loopback dashboard]
    Queue --> Dashboard
    Telemetry --> Dashboard
```

The execute runner follows the queue-to-adapter path after approval. Monitor mode refreshes observations and produces status within the workspace. The optional macOS LaunchAgent supervises the monitor, and the monitor connects to configured host sources. The core CLI also runs in the foreground.

## State and persistence

| Component | Location relative to workspace | Purpose |
| --- | --- | --- |
| Project event ledger | `.project-os/events/` | Canonical, ordered JSON records for project creation, tasks, agents, claims, evidence, and releases. |
| Project projection | `.project-os/cache.sqlite3` | Disposable SQLite read model. The transaction also serializes project writes. |
| Service journal | `.project-os/service/events/` | Ordered runtime records for queue items, approvals, dispatch intents, reservations, outcomes, and reconciliation. |
| Service configuration and records | `.project-os/service/` | Local policy and timing settings, mission and automation records, private result files, coordination locks, and cached status. |
| Host observations | `registry/observations.local.yaml` and `.project-os/service/host-activity.json` | Source-attributed, workspace-scoped runtime metadata and independently aged persisted activity. |
| Verified artifacts | Approved workspace paths | Deliverables referenced by task evidence and release records. |

The event store validates file names, sequence numbers, and schemas during replay. Mutations replay the current state under a SQLite writer transaction before appending a validated record. Publication stages complete bytes before linking the event into its ordered location. The service uses a separate lock for journal mutations and a workspace runner lock to prevent overlapping foreground and background tick loops. Persisted service snapshots and caches are updated atomically. Restarting from the journals preserves the recorded claims and execution history.

New and adopted workspaces share the ledger format. Scaffold files organize context and work stages, while the ledger tracks orchestration state. Project and service runtime state can hold sensitive data. Treat backups and workspace exports as project data and keep the local runtime out of public source distributions.

## Tasks, authorization, and execution

Tasks declare dependencies, capabilities, and workspace-relative write scopes. Assignment chooses a registered eligible agent and creates a claim. A task becomes ready when its dependencies complete. Heartbeats make assigned work observable, and a stale heartbeat is a recovery signal. Task completion verifies evidence against the active claim and records artifact digests. Host status such as idle, active, or waiting on approval has no authority to complete a task.

The execution service has three paths for provider work.

| Path | Approved unit | Outcome |
| --- | --- | --- |
| Review queue | One exact read-only request bound to an active claim | The adapter preserves the private result and records a verified receipt. The user can review the result and record task evidence. |
| Automation plan | An enumerated dependency plan with exact jobs, workers, resources, and expected result digests | Verified predecessor results can supply selected input to later approved jobs. |
| Mission | An exact compiled plan with artifact paths, checks, eligible worker constraints, budget, and finite repair policy | The controller verifies approved output and publishes the artifact at its granted path. |

At dispatch, the service checks the approval digest and expiry, scope, provider eligibility, and the workspace's available resources. It reserves capacity and records a unique dispatch intent before the worker starts. Returned results remain private. A confirmed failure may be eligible for an approved mission repair. An ambiguous interruption remains uncertain and retains the reservation until explicit reconciliation. The original intent and attempt identity stay durable across restart.

For mission publication, the model's answer provides candidate bytes. The controller checks strict UTF-8, nonempty output, and the approved JSON or SHA-256 acceptance rule. It resolves the approved target under the workspace, avoids symlink traversal for the publication path, and creates the final artifact using a no-clobber operation. The controller records verification, artifact digest, run identity and task evidence. An existing unrelated file at the approved path blocks publication. The staged bytes and verification record let the controller recognize its own publication after an interruption.

## Host telemetry and identity

Only explicitly registered thread IDs enter the metadata request path. Runtime status and persisted activity are stored and displayed as different signals.

1. **Desktop runtime status.** A supported Desktop host can report the current status and attention flags for the threads it owns. Supplied observations carry source timestamps. A separate Codex app server can also report status, with its own source identity.
2. **Persisted activity.** The opt-in stdio reader keeps a metadata-only app-server child under service supervision. It reads registered thread metadata and uses the source's `updatedAt` for activity. A successful read can refresh `observed_at` while the reported update time stays fixed. A partial or failed poll preserves unrefreshed samples, and a regressing activity timestamp cannot replace a newer valid one.
3. **Source continuity.** The v0.5 activity channel distinguishes manual samples from scheduled polls. Continuity requires two complete successful scheduled polls from the active monitor run and current coverage of the registered set. A stop, restart, dead monitor, incomplete poll, or failed poll clears that continuity. Cached activity then ages according to its own observation time.

A persisted terminal turn, an idle state from a separate runtime, and a recent poll each answer a different question. Native unattended Desktop state requires an operational observation-only endpoint for that Desktop runtime and independent evidence of real transitions. The v0.5 persisted-activity preview has its own evidence and can operate with Desktop status unavailable.

Telemetry paths issue no inference or chat mutations. They retain normalized metadata such as timestamps, allowed flags, source identity, and outcome counts. The activity reader omits turn items when reading optional historical turn metadata. It does not inspect the host's session storage directly.

## Read surfaces and privacy

The CLI exposes local projections through `resume`, `monitor`, `service status`, `queue list`, `mission list`, and `host-sync status`. Local user commands such as `mission show` and `queue result` can expose private content for review. Store that output with the workspace data under the same access controls.

The dashboard binds to IPv4 loopback and exposes read-only HTTP projections.

| Endpoint | Projection |
| --- | --- |
| `GET /api/v1/status` | Project, tasks, service state, budgets, host metadata, and other available workflow summaries. |
| `GET /api/v1/projects` | Entries in the configured project directory. |
| `GET /api/v1/projects/PROJECT_ID/status` | Status for an enrolled project ID resolved through the registry. |

The HTTP API projects metadata instead of queue instructions, mission prompts, or private result text. Identifiers, paths, and status are still workspace data. Treat the local dashboard as a tool for the workstation user. Authentication, public hosting, distributed coordination, and remote fleet management are outside this service's operating model.

## Release and recovery boundaries

A local release binds the workspace's exact Git commit and tree, the approved task set, an independent review, and the committed bytes of the recorded evidence. Claims, reservations, and uncertain outcomes remain per workspace. Recover using the recorded claim and run identity, review the actual artifact or provider outcome, and use the reconciliation interface to record the decision. Restoring a previous service executable changes the service definition. Back up the journals and evidence separately before a data migration.

Project OS 0.5 preserves the earlier project and queue formats and adds the persisted-activity channel. Python 3.10+ and platform filesystem features are required for the service. The LaunchAgent manager is macOS-specific. Dependency and mission tests use synthetic providers by default. Live provider availability, actual account entitlement, native Desktop source identity, and operator activation are separate verification steps.

See [Operations](operations.md) for setup, commands, configuration, troubleshooting, and the local test entry points.
