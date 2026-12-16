# Independent release gates

The test runner never calls a real model or changes an account. OS04 collects any separately authorized subscription evidence. Run the disposable tests before testing the final installed archive.

```sh
python3 -B -m unittest discover -s tests -p 'test_release*.py' -v
PROJECT_OS_RELEASE_SURFACES=1 python3 -B -m unittest discover -s tests -p 'test_release*.py' -v
```

The surface suite requires ephemeral loopback and OpenSSL for synthetic TLS certificates. It uses an isolated home, a digest-approved ZIP if supplied, and an executable path containing fixture providers only. The receiver is a temporary loopback server. It intentionally returns one failure before acknowledging a retry.

To check the exact v1.9 candidate, set `PROJECT_OS_CANDIDATE_ZIP` to the absolute path to `Orbit-v1.9.zip` and independently pin its `PROJECT_OS_CANDIDATE_SHA256`. Set `PROJECT_OS_V19_ACCEPT=1` and run `python3 -B -m unittest discover -s tests -p 'test_v19_accept*.py' -v` for installed v1.9 acceptance. A historical v1.8 release check uses the original v1.8 archive and its own verified checksum. The foreground portability test runs under the host's Python with an empty executable path and a Unicode workspace name. Repeat it on each platform claimed by the release. It exercises setup with no dashboard or provider, ledger creation, and reopening after removing the extracted source. The POSIX background-dashboard and TLS transport checks are separate from the foreground smoke.

## Live-provider receipt bundle

Before setting `PROJECT_OS_RELEASE_LIVE_EVIDENCE`, obtain the expected archive SHA-256 through a trusted release channel. Store the evidence outside the ZIP and repository. Set `PROJECT_OS_REQUIRE_LIVE_EVIDENCE=1` to make missing receipts a failing release gate instead of an opt-in skip. Provide a bounded JSON document with `schema_version: 1`, `candidate_sha256`, and `runs`. The array holds one receipt per subscription. Each receipt has exactly these fields.

| Fields | Required evidence |
| --- | --- |
| `provider`, `account_route` | `codex-subscription` with `chatgpt`, or `claude-subscription` with `claude.ai`. |
| `route_verified`, `paid_fallback_disabled`, `synthetic_input`, `execution` | The first three are true only after confirming the route, account purchase guard, and entirely synthetic data. `execution` is `live` for an observed real turn. |
| `requested_model`, `observed_model` | The exact approved model and positive provider evidence of the same executed model. Missing reroute warnings cannot populate the observed field. |
| `run_id`, `plan_sha256`, `grant_sha256` | A sanitized run identifier and exact approved plan and grant digests from the final installed archive. |
| `usage` | `{"basis":"measured","tokens":123}` with the actual positive integer token count. Estimated and unknown accounting cannot establish measured live usage. |
| `artifact`, `verifier` | `artifact` gives a safe local sibling `file` and its `sha256`. `verifier` gives the matching `run_id`, `sha256`, and `verdict:"pass"` from independent observation. The file must contain only the bounded synthetic deliverable. |

Receipt validation checks evidence integrity, schema, and candidate binding. The release reviewer still establishes that the receipts came from the authorized live runs. Report unavailable executed-model identity or spending-policy evidence as an open gate. Preserve engineering smoke results separately.

## Working-snapshot findings

- The installed loopback monitor denied anonymous, invalid, and revoked bearer authority, refused bearer-only writes, and kept bearer values out of public state. The separate HTTPS listener passed a trusted synthetic certificate, explicit peer filtering, origin guard, write denial, and bearer revocation. This is local TLS evidence. A phone, private network, or external tunnel needs its own operator evidence.
- A disposable receiver observed an identical notification key and body after a failed acknowledgment. Retry respected backoff, and successful acknowledgment recorded delivery. The outbox cursor resumed after dashboard restart without duplicate IDs.
- Memory denied stale decision evidence and reader-restricted exports. Metadata-only export required the reviewed selection digest and became unavailable after revocation.
- The previous frozen ZIP passed the foreground portability smoke on macOS. Native Linux and Windows remain unverified by this QA runner.
- On the initial integrated snapshot, a valid bundled tool preview and separately approved exact single-use grant resulted in HTTP 422 for execution. `governance.reserve` only admitted existing model providers and the offline fixture at that point. The corrected snapshot passed the installed MCP and plugin checks. Declared tools did not acquire authority. Drifted arguments, a broadened scope, repeat execution under a consumed grant, and revoked grants were denied.
- The reported Codex engineering smoke is useful provider-path evidence. It ran before the archive freeze and carried no positive executed-model identity. It does not satisfy the exact archive receipt gate. The Claude release receipt remains pending.

## Disposable ZIP rehearsal

A 131-entry working-source ZIP passed 23 executable checks across the candidate
and release suites. The live-receipt gate was skipped because independently
collected release receipts were not supplied. The added plugin-specific denial
and result-redaction check also passed on a subsequent installed snapshot.
The exact archive gate must be rerun with the coordinator's frozen checksum.

The separate HTTPS listener was exercised with a locally generated test
certificate and two loopback peer identities. Notification delivery used an
HTTP loopback receiver and demonstrated retransmission with the same
idempotency key and payload. This does not establish cross-device networking
or an external receiver's durability guarantees.

The corrected working-source offline suite collected 384 tests. It passed 349
with 35 skips, including platform and opt-in checks. Both recording-provider
mission examples passed. The earlier failing bundled-tool admission snapshot
is superseded by this source verification.

Claude native login metadata establishes the account route only. The live
Claude gate remains open until the paid-usage guard is verified and an exact
candidate turn supplies qualifying evidence. The pre-freeze Codex smoke
measured usage, but absent reroute evidence does not establish the executed
model. Its observed token usage also exceeded the admission estimate, so the
estimate cannot be presented as a provider-enforced spend or token cap.

The checksum-pinned staged rehearsal ZIP
`f6ff0bec1ce6d213bf58eceff05e608f37d86ca4daffdd0d53554bc58fe08b78`
passed 24 checks, with the live receipt test skipped. It covered both bundled tool subprocesses, notification retry, TLS scope,
foreground installation on macOS, and the separately approved Chromium path.
A subsequent installed-source retest added the disabled-notification control. The rehearsal
does not identify the final release bytes.
