# Historical integration status for v0.6–1.0

This page preserves earlier release evidence. For current guidance see the [dashboard map](v18-workspace.md#dashboard-map), [backlog and team workflows](everyday-work.md), [automatic route setup](onboarding.md#automatic-workers-from-chat) and [operations](operations.md).

This matrix records implementation and verification separately. A runtime feature counts as tested when its public path has been exercised with the stated evidence.

| Area | Owner | State | Evidence or remaining gate |
| --- | --- | --- | --- |
| Versioned commands, project scope and browser parity | OS00 | Implemented and tested | Shared CLI and HTTP replay, concurrent duplicate rejection, enrolled workspace isolation, browser origin and CSRF checks |
| First-run and conversational browser control | OS01 | Implemented and tested on macOS | Rendered goal, plan, policy, grant, execution and artifact flow passed in the earlier checksum-pinned candidate |
| Install, project lifecycle, backup, restore and updates | OS02 | Implemented and tested on macOS | Disposable cold start, private backup, restore in a distinct slot and installed release checks |
| Goal-to-plan, clarification, revision and artifact publication | OS03 | Implemented and tested with fixtures | Digest and expiry checks, provider-assisted refinement with a recording transport, fresh approval after revision, artifact SHA-256 |
| Provider discovery and execution adapters | OS04 | Tested offline and in pre-freeze subscription runs | Both subscription runs produced independently verified synthetic artifacts with measured usage. Claude Code confirmed the executed model. Codex did not expose positive executed-model evidence. Exact final-archive provider receipts remain open |
| Project conversations, knowledge, decisions and handoffs | OS05 | Implemented and tested with fixtures | Workspace isolation, explicit retention consent, approved context and metadata-only exports |
| Bounded jobs, supervision and recovery | OS06 | Implemented and tested with fixtures | Exact worker grants, bounded parallel jobs, cancellation, independent verification and replay controls |
| Authorization, usage, inbox and independent review | OS07 | Implemented and tested with fixtures | Execution grants, expiry, budgets, revision checks and project-bound bearer monitoring summary |
| Bundled MCP and plugin execution | OS03, OS07 | Implemented and tested on macOS | The pinned stdio tool and local plugin checks exercised exact argument and implementation binding, single-use grants and verified numeric output |
| Notification delivery and mobile monitor | OS06, OS07 | Implemented and tested with local fixtures | The installed surface passed webhook retry with identical key and body, deduplication, and the trusted read-only TLS path. Actual phone connectivity depends on the operator's private network and trusted certificate |
| Unattended Codex thread activity | OS06 | Persisted activity tested, native state gate open | Real registered-thread update times advanced across three scheduled App Server stdio polls. The native Desktop proxy lacked a verified endpoint, so native state and attention transitions could not be confirmed |
| Native portability | OS02 | macOS tested | Foreground installation and ledger require native Linux and Windows evidence. The Windows path has narrower capabilities than the POSIX execution service |
| Independent acceptance and ZIP provenance | OS08 | Exact archive gate pending | Source checkout and disposable installation checks, then checksum-pinned candidate and Chromium tests |

## Release gates

The final archive still needs independent acceptance. The live provider gates require final-archive receipts with supported billing safeguards and exact observed models. Connected host apps and effective tool access remain unknown without supported host proof. The command dashboard binds to loopback. Notification delivery and the separate private TLS monitor each require explicit setup. The native Desktop state gate remains separate from persisted chat activity.
