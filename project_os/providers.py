"""Provider names used by the workspace execution interface."""

CLAUDE_SUBSCRIPTION = "claude-subscription"
CODEX_SUBSCRIPTION = "codex-subscription"
SUBSCRIPTION_PROVIDERS = frozenset({CLAUDE_SUBSCRIPTION, CODEX_SUBSCRIPTION})
EXECUTION_PROVIDERS = SUBSCRIPTION_PROVIDERS | {"ollama", "lmstudio"}
