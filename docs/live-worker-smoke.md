# Subscription worker smoke test

Run this opt-in test from the Project OS checkout. It uses the installed provider CLI and an existing personal sign-in. It creates a new temporary project, approves exactly one synthetic Markdown job, checks measured usage, and independently verifies the artifact before publication. Use a fresh verified account preflight for each provider. The command consumes included subscription quota.

- For Codex, verify the first-party ChatGPT login, remaining included usage, and available credit status for the same personal account. Choose an exact ID from the installed CLI's model list. Keep automatic billing settings as observed. The test runs the Codex adapter with isolated subscription-home mode. [Codex usage guidance](https://help.openai.com/en/articles/11369540-using-codex-with-your-chatgpt-plan)
- For Claude Code, verify a first-party Pro or Max login and confirm that Usage credits are disabled in the account. Choose an exact model ID. Authentication status alone cannot establish the credit setting. [Claude Usage credits](https://support.claude.com/en/articles/12429409-manage-usage-credits-for-paid-claude-plans)

Use the variables only after verifying the corresponding conditions. Keep the evidence directory private and outside the release archive if capturing the verified synthetic artifact.

```sh
PROJECT_OS_SMOKE_PROVIDER=codex-subscription \
PROJECT_OS_SMOKE_MODEL='EXACT_MODEL_ID' \
PROJECT_OS_SMOKE_INCLUDED_QUOTA=verified \
python3 -B -m unittest workstreams.OS04.test_live_worker -v
```

For Claude, use `PROJECT_OS_SMOKE_PROVIDER=claude-subscription` and also set `PROJECT_OS_SMOKE_CLAUDE_CREDITS_DISABLED=verified`. The code requires that extra opt-in before setting the fixture's local preflight flag. The workspace reservation is an estimate. Provider-reported usage may exceed it because the native CLI counts its own context.

The test outputs a redacted engineering receipt. It can retain the verified synthetic artifact in an existing directory named by `PROJECT_OS_SMOKE_EVIDENCE_DIR`. Claude supplies the observed model through its usage result. Codex CLI 0.173.0 supplies usage and reports explicit rerouting, with the observed model omitted from normal completion events. The Codex adapter rejects an explicit reroute before it can stage a candidate. Use the engineering receipt as evidence of an approved request and verified output. An exact-model release gate needs positive executed-model evidence. [Codex CLI v0.173.0 JSONL events](https://github.com/openai/codex/blob/rust-v0.173.0/codex-rs/exec/src/exec_events.rs)
