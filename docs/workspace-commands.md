# Workspace catalog commands

The catalog combines managed runs, their worker tasks and sessions, and local inbox items in an initialized project. A run can contain its planner session, tasks and open questions. Each task can contain current and earlier worker sessions. A standalone session appears at the top level. The catalog shows only registered activity and reads the metadata already available in the project. Explicitly adopted chats show their local alias and cached host signals. Claude lifecycle signals report observed events. A submit or stop event alone cannot establish current execution.

The dashboard and CLI use the same commands/v1 envelope. Use `payload._project` to select an explicitly enrolled project. The `id` returned by the catalog identifies the thread for that workspace. The `source_id` identifies the local source record for navigation to its existing workflow.

| Command | Payload |
| --- | --- |
| `workspace.list` | Use an empty object for the default catalog. Optional filters include `kind`, `status`, `provider`, `query`, `filter` and `include_children`. |
| `workspace.show` | Pass the catalog `id` to read the thread, immediate parent, children and recent metadata events. Read two IDs independently to compare them. |
| `workspace.update` | Pass `id` and `operation`. Include the current `expected_revision` when updating from a previously loaded row. |
 
List kinds are `orchestrator`, `session`, `task`, and `inbox`. The default result includes nested items. Use `include_children:false` for top-level items only. Search covers labels and metadata. The first page returns up to 50 items by default. Set `limit` to 1–100 and use the returned `next_offset` for the next page. Lists reflect the current state on every read, so activity can change between pages.

## Organize and interpret activity

- **Rename** sets a user-authored display title of 1–80 printable characters. Send `operation:"rename"` and `title` with `workspace.update`. Send `title:null` to restore the generated title. Search matches the displayed title and local source ID. Catalog rows expose the effective `title` and nullable `custom_title`.
- **Pin** and **unpin** change sorting. A pin can coexist with a snooze or settlement.
- **Snooze** requires a future UTC `until` at most one year away. It hides the item from Active and Needs input while the snooze is in force.
- **Settle** clears the snooze and moves the item out of Active and Needs input. **Reactivate** clears both flags. These operations apply to the selected thread. Its related threads retain their own preferences.
- **Active** lists unsnoozed, unsettled catalog items. A row's `active` field reports supported activity evidence separately. Use `activity_at`, `activity_source`, `observed_at`, and `freshness` to interpret the signal. A stale observation retains its original timestamp.
- **All threads** includes every eligible thread regardless of organizer state. **Needs input** combines recorded attention with organizer visibility. **Pinned**, **Snoozed** and **Settled** select those organizer flags.

Catalog controls neither answer an approval nor start a provider turn. Open the source workflow for its separately authorized controls. The catalog excludes prompts, native session references, candidate bytes, absolute paths and provider transcripts. Choosing a workspace or comparing threads fetches local metadata without launching a worker or contacting a provider.

For platform QA steps, see the [browser testing instructions](browser-testing.md) and [iOS Simulator testing instructions](ios-simulator-testing.md).
