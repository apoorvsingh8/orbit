# Run a mission from one instruction

A mission turns a written outcome and a local policy into an exact proposal. The policy supplies the output paths, acceptance rules, worker, provider, and repair limit. Project OS records the proposal's digest. An operator approves that digest before the service can dispatch it. The controller verifies each result before writing it to the workspace or making it available to dependent jobs.

## Run the offline example

From the repository root on macOS or Linux, with Python 3.10 or newer, run:

```sh
python3 -B examples/offline_mission.py
python3 -B examples/offline_mission.py --provider claude
```

The first command uses the Codex fixture. The second runs the same mission through the Claude Code fixture. Run either command to follow the walkthrough.

The script creates a temporary workspace and prints the real CLI commands it runs. A scripted provider returns three synthetic answers through the CLI adapter. The example requires only Python and the local checkout. It uses a temporary home, a temporary executable directory, and its own workspace service configuration. To retain the outputs, publication receipts, policy, and fixture call log for inspection, run:

```sh
python3 -B examples/offline_mission.py --keep
```

The temporary path is printed at the end. Set `workspace` to the `workspace/` directory inside that path to inspect the stored plan and final status from the checkout.

```sh
python3 -B -m project_os --root "$workspace" mission show inventory-review
python3 -B -m project_os --root "$workspace" mission list
```

With the default invocation, the script removes the workspace when it exits.

## 1. Define the work and acceptance

The [sample inventory](../examples/inventory.csv) contains four items, two marked for repair. The [inventory policy](../examples/inventory-policy.json) approves two outputs for a worker with the `reporting` capability and a grant covering `reports/`.

| Job | Exact output | Acceptance | Dependency |
| --- | --- | --- | --- |
| `counts` | `reports/counts.json` | A JSON object with integer `needs_repair` equal to 2 and string `source` | None |
| `brief` | `reports/brief.md` | An exact SHA-256 match for the expected Markdown bytes, including the final newline | Verified `counts` |

The policy allows one repair per job. Its per-turn estimate reserves 100 tokens, 10 seconds, and one worker slot with zero metered cost. The example workspace makes 400 tokens and 40 seconds available, enough for the maximum four attempts across the two jobs.

Use a JSON rule when output can vary within a structured contract. Use `{"type":"sha256","expected":"…"}` when you already know the exact result bytes. A JSON field's type alone does not establish factual correctness. Here the rule includes an exact expected count, and the tutorial independently recomputes that count from the CSV. The scripted provider does not read the CSV or reason over it. For an actual isolated worker, place authorized input data in the authored instruction or supply it through a verified predecessor output.

### Select a subscription provider

Use `codex-subscription` for the supported Codex route or `claude-subscription` for an eligible local Claude Code Max login. Select the exact model and a compatible registered worker before compiling the mission. Provider and model changes require a new proposal and approval. The offline inventory example uses a fixture and does not require either account. For an isolated Claude workspace, follow the [Claude Code guide](claude-code.md).

## 2. Create and review the proposal

The following commands show the task setup that the example performs, with `project-os` standing for the CLI launcher. The runnable script exercises the same CLI with a fresh root and its selected fixture provider. The sample policy file contains the default Codex fixture settings. Claude fixture mode supplies its own exact provider, model, and worker in the temporary workspace.

```sh
project-os --root "$workspace" init workshop
project-os --root "$workspace" agent register report-worker --capability reporting --scope reports
project-os --root "$workspace" mission policy add inventory examples/inventory-policy.json
project-os --root "$workspace" mission start inventory-review --policy inventory \
  'Summarize the workshop inventory for the shift lead. Produce the repair count first and use the verified count for the written brief.'
project-os --root "$workspace" mission show inventory-review
```

In `mission show`, find the proposal digest, the authored requirements in `plan.graph.requirements`, and both producer and verification tasks in `plan.graph.tasks`. The brief producer depends on the counts verification task. Each entry in `plan.jobs` names the selected worker, exact artifact path, checks, dependencies, and worker prompt. The per-turn estimate and repair limit are part of the approved plan.

For a one-off specification, `mission add SPEC.json` accepts the policy fields together with `id`, `project`, and `instruction`. For a longer instruction, use `mission start … --policy NAME --instruction-file FILE`. Creation leaves the mission awaiting approval in either case.

## 3. Approve the digest and supervise execution

Use the digest returned by `mission start` or displayed by `mission show`, and select a future UTC expiration. The offline script first tries a different digest, verifies that the CLI rejects it, and verifies that an execute tick starts nothing while approval is missing.

```sh
project-os --root "$workspace" mission approve inventory-review \
  --digest "$digest" --expires "$expires"
project-os --root "$workspace" service tick
project-os --root "$workspace" service tick --mode execute
project-os --root "$workspace" mission list
```

A plain tick is monitor-only. With the fixture isolated, the script repeats execute ticks until both jobs finish. Outside the tutorial, a workspace configured for execution can use `service run --mode execute` to keep advancing approved work. Prefer `mission list` for statuses, attempt checks, and publication receipts. Use `mission show` locally when you need the full plan and prompts.

## 4. Follow the failure, repair, and retest

1. The fixture returns `needs_repair: 1`. The candidate is valid JSON but fails its approved outcome check. Both artifact paths are empty and the brief is waiting for its dependency.
2. The service starts the one permitted repair with a fresh run ID and feedback from the failed check. The fixture returns `needs_repair: 2`. The same check IDs now pass and the controller publishes `reports/counts.json`.
3. The brief receives the verified counts as input. Its exact-byte check passes and the controller publishes `reports/brief.md`.
4. The script compares each published file's SHA-256 with its receipt, checks the count against the sample CSV, and verifies that the brief matches the expected bytes.

A confirmed failed candidate can consume an approved repair. An uncertain provider outcome is held for reconciliation under its original run ID. The publisher preserves existing files. If a path already exists or the proposal needs a different scope, inspect the status and prepare a new proposal with an appropriate target.

## Expected result

The final mission status is `completed`. The counts job has two attempts with a failed check followed by a pass. The brief has one passing attempt.

`reports/counts.json` contains:

```json
{"needs_repair": 2, "source": "demo-inventory-v1"}
```

`reports/brief.md` contains:

```markdown
# Workshop inventory

2 items need repair.
```

The runnable example covers local orchestration, authorization, candidate verification, and publication with a fixture. Provider availability, account authentication, and host observation are separate operational checks.
