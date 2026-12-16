# Read native subscription usage

To refresh a selected project’s subscription data, send `subscriptions.refresh` with the provider, the local account label you want to associate with the current sign-in, and `enabled:true`. An account label is chosen by the local operator. Refresh uses the CLI’s current native login, so use a separate label after switching accounts. The command responds with sanitized observed metadata. Opening the workspace, polling the dashboard, and using a route advisory read the cached state.

```sh
printf '%s\n' '{"action":"subscriptions.refresh","request_id":"refresh-native-1","payload":{"provider":"codex-subscription","account":"personal-codex","enabled":true}}' \
  | project-os --root WORKSPACE command
```

Use `claude-subscription` for Claude Code, with the corresponding account label. Use a new request ID for each intentional refresh. The current native probes require the macOS credential isolation used by the installed CLI adapters. A missing CLI, unsupported login path, unavailable quota query, or unrecognized screen yields incomplete or unknown telemetry.

- **Codex** uses the native App Server account and rate-limit reads. Project OS can report quota percentages, durations, reset times, and whether credits are available when the CLI provides them. A no-credits observation requires both native flags to say that neither available credits nor unlimited credits apply. The provider’s auto-reload preference remains unknown. [Codex App Server account and rate limits](https://learn.chatgpt.com/docs/app-server#6-rate-limits-chatgpt)
- **Claude Code** reads the native first-party subscription login and opens the built-in `/usage` panel in a disposable isolated terminal. Project OS records established session and weekly percentages and an explicit Usage credits switch when visible. Localized reset text and window lengths stay unknown. If the native terminal does not expose a recognized English `/usage` menu, Project OS leaves the quota unverified without submitting the command. [Claude Code commands](https://code.claude.com/docs/en/commands)

A reported percentage is an observation as of its timestamp. Refresh does no model inference and makes no billing or quota changes. Usage data carries no execution authority, and current capacity does not establish the provider’s billing policy. The adapter returns only plan categories, fixed window labels, normalized counters, and explicit credit facts. It retains no terminal or provider event data.
