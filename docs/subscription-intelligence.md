# Subscription quota and continuity

Project OS stores quota observations for the selected workspace. Use an opaque account label for each native login you intend to track. Associate aliases with the same account only when you know they refer to that login. A native refresh reads whichever account is currently signed in to the CLI on that host. Choose a different label when you switch accounts.

```sh
printf '%s\n' '{"action":"subscriptions.refresh","request_id":"quota-first","payload":{"provider":"claude-subscription","account":"personal-claude","enabled":true}}' \
  | project-os --root WORKSPACE command
```

See [native subscription usage](native-subscription-usage.md) for supported providers and what their local metadata can disclose.

## Observe, review, and reserve headroom

- `subscriptions.list {}` shows known account labels, aliases, quota windows, evidence sources, and policy. `subscriptions.history {provider,account,limit?}` shows up to 256 snapshots per account. Matching observations across linked account labels share one history entry. Account-wide percentages are never added across hosts.
- `subscriptions.observe {provider,account,observed_at,windows,host?}` records manually observed quotas. Each window has an `id`, optional `remaining_percent`, optional UTC `reset_at`, and optional `window_seconds`. Use UTC timestamps ending in `Z`. Omit undisclosed values. `subscriptions.alias {provider,account,alias}` explicitly links two labels for the same provider and merges their history.
- `subscriptions.policy` accepts `freshness_seconds` (default 900, 60–86,400), `reserved_percent` (default 10 percent), and `unknown` (`hold` by default or `allow_pinned` for advisory display of a single explicitly pinned route). Each command changes only the fields supplied.
- `subscriptions.route {candidates,complexity,purpose?}` compares supplied provider, model, account and capability tiers (`low`, `medium` or `high`). Enter `estimated_percent` to estimate additional units of similar work from the most constrained applicable window after reserved headroom. Treat the result as an estimate based on your input. A quota percentage does not reveal a provider’s token budget, request budget or price. Worker advice protects the reserve. Orchestrator advice can include it.

The console and normal commands read cached observations. A window becomes stale when its reset passes or its freshness expires. A previous 100 percent used reading gives no evidence of remaining capacity after reset. Manual entries stay available for review and estimates. Automatic routing requires fresh provider evidence and exact existing execution authorization. Codex uses the same eligibility as the native subscription preflight: an eligible personal plan and explicit evidence of no available credits and no unlimited credits. The auto-reload preference stays unknown when the CLI does not disclose it. Claude requires an explicit disabled Usage credits setting. The native dispatch checks run again before inference.

## Resume after a quota wait

Refresh the bound native account once explicitly, then set `auto_refresh: true` with `subscriptions.policy`. An authorized continuity run that is already waiting can check the same account again at its next due service tick. `refresh_interval_seconds` sets the minimum time between automatic attempts for a provider in this workspace (default 300, range 60–3,600). The controller rechecks fresh evidence after the probe and resumes only if its exact approved route is eligible. A passed reset alone does not make it eligible. If the provider supplies no absolute reset, exhausted windows are periodically rechecked. Set `auto_refresh: false` to stop automatic probes.

The automatic check queries CLI metadata with no inference. Unknown capacity, missing authorization, or an uncertain earlier turn keeps execution waiting. An alternate needs separate approval and verified exhaustion of the primary route.
