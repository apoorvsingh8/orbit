# Orbit stage 03 · Verify

## Inputs

- Working `../01_frame/output/plan.md` and `../02_deliver/output/delivery.md`, after their stages pass.
- Reference [stage check policy](../../_shared/checks.md).

## Process

1. Evaluate each acceptance criterion against the artifact and evidence. Record the checks performed and any remaining gaps.
2. Route scoped QA or review as planned. Record the candidate revision or test environment and the disposition of blocked checks. Return a failed criterion to Deliver for authorized repair and rerun dependent checks. Revisit Frame if the criteria or authorized scope changes.
3. Write the handoff with artifact paths, disposition, and decisions or approvals still required.

## Outputs

- `output/handoff.md` records acceptance evidence and the next authorized action.

## Check

The designated reviewer confirms each acceptance criterion against the actual artifacts and records the verdict in `output/check.md`.
