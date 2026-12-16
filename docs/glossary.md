# Orbit glossary

| Term | Meaning |
| --- | --- |
| **Toolkit** | The Orbit program, dashboard and bundled guides installed at `install_dir`. Multiple workspaces can use one installation. |
| **Workspace** | The project directory selected at setup. Its `.project-os` state records Orbit activity for that project. |
| **Project ID** | The recorded identity of a workspace. An enrollment gives a dashboard an explicit route to another project authorized by its operator. |
| **Workspace item** | A catalog entry such as a task, workflow, session, or decision. Its exact ID identifies the record within the selected project. |
| **Task** | A unit of work with an outcome, dependency, scope, assignee or status. |
| **Claim** | The exact ID for a current task assignment. Use it to report progress, evidence, and completion on that assignment. |
| **Workflow or plan** | A goal translated into jobs, dependencies, and checks. A revision and digest identify the version under review. |
| **Provider and model** | The selected execution service and exact model on that route. A local account label, worker, model, and provider supply different parts of the route. |
| **Scope** | The files, targets, and actions permitted for the job. |
| **Approval** | A recorded decision on an exact action or plan revision. Expiry limits when it may be used. |
| **Execution grant** | Authority for a bounded dispatch, including the exact reviewed target, route, and resource estimate. A plan approval and an execution grant are separate. |
| **Budget** | Workspace admission limits such as tokens, worker time, slots or money. |
| **Candidate** | Output staged for review. Checks determine whether it can become a verified result. |
| **Evidence and digest** | Evidence records an observed result. A digest is a hash that lets Orbit confirm the exact approved plan or recorded file bytes. |
| **Receipt** | A recorded command or run outcome. If it is uncertain, inspect the actual state before retrying. |
| **Continuity** | An approved way for eligible managed work to continue on a specified alternate route or to resume when its authorized route becomes available. |
| **Loopback** | The same computer's local address, typically `127.0.0.1`. A local review link opens only where the matching dashboard is available. |
