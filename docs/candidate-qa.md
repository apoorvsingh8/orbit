# Independent candidate acceptance

Use a disposable workspace and synthetic providers. The candidate tests start no real model, login, monitor, or external service. They use the public installed launcher and an executable allowlist in a synthetic home.

## Run the acceptance gates

```sh
python3 -B -m unittest discover -s tests -p 'test_candidate*.py' -v
PROJECT_OS_CANDIDATE_COMMANDS=1 python3 -B -m unittest discover -s tests -p 'test_candidate*.py' -v
```

The second command requires loopback sockets. Add `PROJECT_OS_CANDIDATE_CHROMIUM` pointing to a headless Chromium executable to require the rendered browser path. That check also needs Node.js 22 or later. It uses a disposable Chromium profile and the same loopback installer dashboard.

For exact artifact acceptance, set `PROJECT_OS_CANDIDATE_ZIP` to the reviewed ZIP and `PROJECT_OS_CANDIDATE_SHA256` to its independently verified SHA-256. The harness checks the digest before extracting. Without a supplied artifact it builds a synthetic ZIP from the checkout's payload selection. Keep the commit/tree comparison and the final distributed ZIP checksum with the release evidence.

## Acceptance matrix

| Gate | Required observation |
| --- | --- |
| ZIP and upgrade boundary | Initialize from the ZIP, remove the extracted copy, and resume from the installed launcher. Reject unsafe archive entries and preserve project state. Check backup/restore in a new private slot and preserve authored templates. Verify the opt-in local update channel rejects an incorrect SHA and rolls back to the retained payload with identical workspace evidence. Retest the exact release ZIP. |
| Conversational planning | Draft a topic and review the durable graph. Browser and CLI share receipts. Replay the same request before and after restart. Refuse a changed body, wrong digest, expired approval, and stale approval after revision. |
| Workspace and authority | Authenticate browser writes with origin and CSRF, remove filesystem targeting from the public boundary, and verify enrolled work stays in its own ledger. Plan approval and exact execution grant are separate. Confirm no dispatch without either and no model turn with disabled subscription or insufficient budget. |
| Worker bounds and recovery | Use two independent fixture jobs and a barrier after real reservations and before either worker finishes. Interrupt one fixture after dispatch, retain its identity, and reject replay without publication. Confirm a dependent remains queued after an unrelated verification and starts only after its own predecessor is verified. Retest overlapping writes and slot ceilings on the final candidate. |
| Verification and release evidence | Keep staged bytes private until independent verification. Compare published bytes and SHA-256. Reject substituted bytes. The rendered browser test must show a verified artifact after a real draft, policy, grant, execution, and verification sequence. |
| Knowledge privacy | Reject summary retention without explicit consent and omit its content from the console. |
| Provider readiness | The default suite uses a recording Codex executable through the real adapter. Broader provider and release claims require an exact approved model/worker and recording evidence per advertised route. |

## Integration findings

- The early console read disconnected because the goal parser failed to import. The corrected snapshot passed both transports, request replay after reopen, enrolled-workspace routing, backup/restore, and revision denial.
- The earlier parallel bridge disagreed with planning's approved-plan result and could publish without the separate verification step. After bridge integration, the exact-grant fixture, independent artifact publication, two-worker barrier, and rendered Chromium flow all passed in disposable workspace snapshots.
- A later snapshot regressed on machines without Git in PATH. `parallel.execute` returned HTTP 503 before worker start after the new base-revision probe attempted to run `git`. The correction passed all 14 candidate checks without Git, including rendered Chromium and the interrupted-dispatch hold.

- The explicit local update test passed. Ordinary setup deliberately kept the installed release. A mismatched update digest and an unknown rollback target left it unchanged. The approved update and rollback preserved all workspace event bytes. The onboarding guide now documents the required opt-in local update channel and reviewed SHA.

The copied-checkout offline regression ran 313 tests with 296 passing and 17 skips, including opt-in checks. Both bundled Codex and Claude recording examples passed.

The prior distributed onboarding ZIP at commit `92f38cc` passed the two portable CLI checks, including matched artifact bytes and denied spend. It does not contain the new console. No v1.0 distribution verdict has been issued.

## Staged ZIP rehearsal

All 15 candidate checks passed on the checksum-pinned staged artifact
`2608f2e721e17f0cf8c040abdb093bbed6b527defe58ed71dce1810835e26055`,
including Chromium with Git absent from the fixture PATH. This is a pre-freeze
archive, with no production release verdict attached. A later working-source retest also proved the dependent starts only after its exact predecessor is verified. Runtime validation used
macOS. Linux, native account authentication, and live providers were outside
this acceptance run.

The following 120-file final-stage package also passed all 15 tests, including
the dependent-job check, explicit local update and rollback, and the rendered
browser flow:

`767c0263b616e9c2cef3546f1ac95ee8cc142cdb6aceed4cc3f93b502ea4a273`

Its checksum sidecar matched. At the start of the run, the working source
already differed from that package in `workstreams/OS01/dashboard/command-center.js`.
Use the checksum of the final distributed bytes when recording the release gate.
