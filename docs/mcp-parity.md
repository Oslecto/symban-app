# MCP parity

Anything a person can do in the UI, an agent can do through the MCP server
([ADR-001](adr/001-botfirst.md)). This page maps each UI action to the use case
that implements it and to the MCP tool that gives agents the same capability.
Tool arguments and results are in [mcp.md](mcp.md).

A view and a tool are thin adapters over use cases in `apps/<app>/usecases/`.
Usually both call the same use case. Some UI reads go through a use case shaped
for the page (a card, a picker), while the tool reads the same data through
another one; the table names both.

## How it is enforced

Each use case a person reaches from the UI marks its `execute` with
`@user_action(...)` (`core/user_action.py`):

```python
@user_action("approve", "reply")      # the MCP tools that cover it
@user_action(ui_only=True)            # an ADR-001 exemption, see below
@user_action()                        # a gap: no tool yet
```

The parity gate, `apps/mcp/test_parity.py`, runs with the test suite in CI
and fails when:

- a marked use case names a tool that is not registered;
- a marked use case has no tool and is neither an exemption nor in the gate's
  ledger of open decisions (`OPEN_PARITY_GAPS`, which only shrinks: a gap that
  gets its tool must leave it);
- the UI-only use cases differ from the ADR-001 exemptions, an MCP tool module
  imports an exempt use case, or a tool is named after an exempt capability;
- a view (or a `core/` helper of the views) imports a use case with no mark,
  in any import form, so forgetting the mark fails too.

The gate checks that each named tool is registered, not that it gives agents
the same capability: that is checked in review, against the table below.

## UI action → use case → MCP tool

### Boards and columns

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See the boards (home, board switcher) | `boards.list_boards` | `list_boards` |
| Open a board: columns and cards | `boards.get_board`, `boards.list_columns`, `tasks.list_task_cards` | `get_board` |
| The open board updates itself without a reload (K38) | `tasks.get_board_version` | `get_board_version` |
| A script watches the board's public version URL, no token (K284) | `tasks.get_watched_version`, `boards.get_watch_key` | `get_board_version` (`watch_url`) |
| The open board reads out what others changed, for screen readers (K39) | `tasks.get_live_changes` | `list_changes` |
| Pick a template in "New board" | `boards.list_board_templates` | `list_board_templates` |
| Set up a process by talking to an AI (K148; in the UI, the welcome's talk screen gives the sentence to send, K189) | `boards.get_onboarding_guide` | `get_onboarding_guide` |
| Watch the AI build the board during onboarding, then "<board> is ready" (K189.2); the first card an agent worked on, linked (K320.3) | `boards.list_boards`, `tasks.get_board_summary`, `agents.list_agents`, `playbooks.get_playbook`, `boards.get_first_agent_card` | `list_boards`, `get_board_summary` (stages, `last_agent_activity_at`), `list_agents` with `board_id`, `get_playbook` with `board_id`, `list_activity` (the card of the board's first agent entry) |
| See the board's "finish setting up" banner until an agent writes its first card, and that card's link when it does (K320) | `boards.get_setup_banner` | `get_board_summary` (`last_agent_activity_at` of each board: null everywhere = no agent wrote yet), `list_activity` (the first agent entry and its card). Whether an AI is connected needs no tool: an agent calling one is. The banner's × is kept in the browser only (presentation) |
| See how to ask the AI to keep a board running (board menu, K148.3), with the board's own instruction (K438) | `boards.keep_it_running` | `get_playbook` with `keep_running: "board"` (`text`, the whole message); the step itself in `get_onboarding_guide`, the ids in `list_agents`; also the `setup_process` prompt |
| Create a board | `boards.create_board` | `create_board` |
| Rename a board | `boards.update_board` | `update_board` (`name`) |
| Archive a board (Board settings, after the confirmation) / undo it from the toast | `boards.update_board` | `update_board` (`archived`, K157.5) |
| See the archived boards ("Archived boards (n)" in the switcher) and an archived board's summary on its old link (K157.6) | `boards.list_archived_boards`, `boards.list_boards` (`archived`) | `list_boards` with `archived: true`; `get_board` (`archived`) and `get_board_summary` for what one holds |
| Restore an archived board (its list, its summary) | `boards.update_board` | `update_board` with `archived: false` |
| Generate a new watch URL (Board settings › Watch URL, after the confirmation) | `boards.update_board` | `update_board` with `rotate_watch_url: true` (K284.2) |
| Add a column | `boards.add_column` | `add_column` |
| Rename a column | `boards.rename_column` | `rename_column` |
| Reorder columns | `boards.reorder_columns` | `reorder_columns` |
| Remove a column, moving its tasks | `boards.remove_column` (the view finds the board with `boards.get_column`) | `remove_column` |
| Mark or unmark a trigger column | `boards.set_column_trigger` | `set_column_trigger` |
| See a board's archived tasks | `tasks.list_archived_tasks` | `list_tasks` with `include_archived` |

### Tasks

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| Add a task to a column | `tasks.create_task` (the column's new count from `tasks.list_tasks`) | `create_task` (`list_tasks` to read the column) |
| Open the task modal | `tasks.get_task`, `tasks.get_task_card`, `dispatches.last_task_deliveries` | `get_task` |
| Read the task's timeline | `tasks.list_activity` | `list_activity` (also inside `get_task`) |
| Edit title or description | `tasks.update_task` | `update_task` |
| See and edit a task's card field values (K257.3: the modal's Fields section and long texts) | `tasks.list_card_fields`, `tasks.update_task` | `get_task` (`fields`), `update_task` (`fields`) |
| Check or uncheck a checklist item of the description (K34) | `tasks.set_checklist_item` | `set_checklist_item` |
| Make a task a subtask of another, or take it out of its parent (K54; the modal's Parent picker lands in K54.4) | `tasks.set_task_parent` | `set_task_parent` |
| Set what a task depends on, from the detail's "Depends on" block (K212; the picker lists `tasks.list_dependency_options`) | `tasks.set_task_dependencies` | `set_task_dependencies` (`list_tasks` to pick) |
| Move a card (drag and drop, "Move to" column) | `tasks.move_task` (the modal's column choices from `boards.list_columns`) | `move_tasks` with one id (K203.1) |
| Comment | `tasks.add_comment` | `add_comment` |
| Assign a person or an agent | `tasks.assign_task` (the picker lists `tasks.list_assignable`: the people who open the task's board, K412, and its agents) | `assign_task` (pick from `list_people` and `list_agents` with the task's `board_id`) |
| Unassign | `tasks.unassign_task` | `unassign_task` |
| Archive / restore a task | `tasks.archive_task` / `tasks.unarchive_task` | `archive_tasks` with one id (K203.1) / `unarchive_task` |
| See a task's attachments (K85.3: the modal's Attachments block) | `tasks.list_attachments`, `tasks.attachments_enabled` (whether "+ Attach file" shows) | `list_attachments` (also inside `get_task`) |
| Attach a file (K85.3: "+ Attach file" or drop on the modal) | `tasks.add_attachment` | `add_attachment` (without storage it answers `Attachments are not configured on this server.`) |
| Download an attachment (K85.2) | `tasks.open_attachment` | `get_attachment` (`tasks.read_attachment_chunk`: up to 1 MB per call, in pieces from `offset`, K169) |
| Preview an attachment (K308.1: `/files/<id>/<name>/preview`, Markdown, text, JSON, CSV, image) | `tasks.open_attachment`, `tasks.read_attachment_chunk` (the first 1 MB of a text file), `tasks.list_attachments` (previous/next) | `get_attachment` (the bytes; the preview is only their presentation), `list_attachments` |
| Remove an attachment (K85.3: the ⋯ menu) | `tasks.remove_attachment` | `remove_attachment` |

### Labels (K158)

The open card and the board pills (K158.2) and the board's Filter (K158.3) are the UI. Filter is the viewer's URL (`?labels=`), OR, over the cards the board already shows. Agents filter with `list_tasks(tag_ids)`, the same OR rule. There is no separate filter tool.

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See a board's labels | `tasks.list_tags` | `list_tags` |
| Create a label | `tasks.create_tag` | `create_tag` |
| Rename or recolour a label | `tasks.update_tag` | `update_tag` |
| Delete a label | `tasks.delete_tag` | `delete_tag` |
| Add a label to a card | `tasks.add_tag` | `add_tag` |
| Remove a label from a card | `tasks.remove_tag` | `remove_tag` |
| Filter cards by label | `tasks.list_tasks` (`tag_ids`, OR) | `list_tasks` with `tag_ids` |

### Reports (K400)

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See the Reports page: delivered, created, worked, in progress and waiting, by person or by board, over 7, 30 or 90 days (K400.2) | `tasks.get_work_report` | `get_work_report` |
| See "Reports" in the avatar menu (every member, K410) | `tasks.can_read_reports` | `get_work_report` (refuses a credential with no person with `Reports are for the workspace's people.`) |

### Approvals ("Waiting on you")

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See what is waiting (top-bar counter, panel) | `tasks.list_waiting` | `list_waiting` |
| Approve a request | `tasks.answer_approval` | `approve` |
| Reply to a request | `tasks.answer_approval` | `reply` |
| Read a request (after a stale answer) | `tasks.get_approval_request` | `get_approval_request` |

### Mentions (K115)

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See your mentions on every board (top-bar @ button and panel, K115.5) | `tasks.list_my_mentions` | `list_my_inbox` (an agent's mentions of itself, kind `mention`) |
| Open the @ panel, which marks your mentions as seen | `tasks.mark_mentions_seen_for_person` | none: UI-only, see [Exemptions](#exemptions); an agent's "seen" is its `list_my_inbox` cursor |

### Agents and workspace

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See the agents (grouped by board with a filter, K121.4) | `agents.list_agent_cards`, `agents.get_agent` | `list_agents` (`board_id` for one board's; each agent names its `board`) |
| See each agent's last webhook delivery | `dispatches.last_deliveries` | `list_deliveries` (`agent_id`, any agent of the workspace; an agent token defaults to its own, K203.3) |
| Which workspace am I in | `workspaces.get_current_workspace` | `whoami` (`workspace_id`) |
| Create an agent (on the board chosen in its modal) | `agents.create_agent` | `create_agent` (`board_id`, default your own board; creates no token and no webhook; K31.4) |
| Edit an agent's name and color (inline Edit on its card) | `agents.update_agent` | `update_agent` (K109.1) |
| Archive an agent (Archive on its card, after the confirmation) | `agents.archive_agent` | `archive_agent` (K109) |
| Restore an archived agent ("Archived agents" section) | `agents.unarchive_agent` | `unarchive_agent` (K109) |
| Revoke an agent's legacy MCP token | `agents.revoke_agent_token` | none: UI-only, see [Exemptions](#exemptions) |
| Issue, list, rotate or revoke a workspace MCP token | `agents.issue_workspace_token`, `agents.list_workspace_tokens`, `agents.rotate_workspace_token`, `agents.revoke_workspace_token` | none: UI-only, see [Exemptions](#exemptions) |
| Set an agent's webhook URL | `agents.set_agent_webhook` | none: UI-only, see [Exemptions](#exemptions) |
| Rotate an agent's webhook signing secret | `agents.rotate_webhook_secret` | none: UI-only, see [Exemptions](#exemptions) |
| Send a test webhook | `dispatches.send_test_dispatch` | none: UI-only, see [Exemptions](#exemptions) |
| See, save, turn on or off, rotate the secret of or test the workspace webhook | `dispatches.get_workspace_webhook`, `dispatches.set_workspace_webhook`, `dispatches.set_workspace_webhook_enabled`, `dispatches.rotate_workspace_webhook_secret`, `dispatches.send_workspace_webhook_test` | none: UI-only, see [Exemptions](#exemptions) |
| Ask for a password reset link (K117); see whether reset is available | `accounts.request_password_reset`, `accounts.password_reset_available` | none: UI-only, see [Exemptions](#exemptions) |
| Change your own name (Account page, K156) | `accounts.rename_account` | none: UI-only, see [Exemptions](#exemptions) |
| Change or remove your own photo (Account page, K219.3) | `accounts.change_account_photo`, `accounts.remove_account_photo`, `accounts.account_photo` | none: UI-only, see [Exemptions](#exemptions); the image itself is served at `/avatars/<id>.webp` (`agents.open_avatar`) |
| Choose your own browser notifications and their sound (Account page, K232) | `accounts.set_notification_preferences`, `accounts.notification_preferences` | none: UI-only, see [Exemptions](#exemptions); agents learn of their mentions and requests by webhook and `list_my_inbox` |
| Change your own password (Account page, K156.2) | `accounts.change_password` | none: UI-only, see [Exemptions](#exemptions) |
| Change your own sign-in email (Account page, K156.3) | `accounts.request_email_change`, `accounts.resend_email_change`, `accounts.cancel_email_change`, `accounts.confirm_email_change`, `accounts.pending_email_change` | none: UI-only, see [Exemptions](#exemptions) |
| See the workspace's people and their roles (Members page, K141.1) | `workspaces.list_members` | `list_people` (each person's `role`) |
| Change a person's role; remove a person (a person's page under Members, owners only, K420) | `workspaces.change_member_role`, `workspaces.remove_member` | none: UI-only, see [Exemptions](#exemptions) |
| Invite people by email (one address or a pasted list, K437); resend or revoke an invitation; see the pending invitations (Members page, K141.2) | `workspaces.invite_person`, `workspaces.resend_invitation`, `workspaces.revoke_invitation`, `workspaces.list_invitations`, `workspaces.invitations_available` | none: UI-only, see [Exemptions](#exemptions) |

### Playbook (K44)

Since K57.2 each board has its own playbook; since K409.3 it is a page of
the board's settings, `/b/<id>/settings/playbook/` (Boards › Settings ›
Playbook). `/playbook/` opens the board asked for (`?board=`) or come
from, else the first; `/b/<id>/playbook/` moved there (301). Every tool below
takes an optional `board_id`.

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| Pick the board whose playbook to open | `playbooks.get_playbook_board` | `board_id` on the tools below; `whoami` names the default board |
| Read a board's playbook, or an older version of it | `playbooks.get_playbook` | `get_playbook` (`version` for an older one; `whoami` has `playbook.version`) |
| See the playbook's history | `playbooks.list_playbook_revisions` | `list_playbook_revisions` |
| See one version's changes (diff against the version before) | `playbooks.get_playbook_change` | `get_playbook` with `version` and `version - 1` |
| Edit the playbook | `playbooks.update_playbook` | `update_playbook` |
| Restore an older version | `playbooks.revert_playbook` | `revert_playbook` |

### "Keep it running" instruction of a board (K438)

A board's own instruction, added to the default "Keep it running" message
for every member: `/b/<id>/settings/keep-running/` (Boards › Settings ›
Keep it running). Kept like the playbook, through the same use cases with
`document=KEEP_RUNNING`; the tools take `keep_running: "board"`.

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| Read the instruction, or an older version of it | `playbooks.get_playbook` | `get_playbook` with `keep_running: "board"` (also `text`, the whole message) |
| See its history | `playbooks.list_playbook_revisions` | `list_playbook_revisions` with `keep_running: "board"` |
| See one version's changes | `playbooks.get_playbook_change` | `get_playbook` with `keep_running`, `version` and `version - 1` |
| Edit it; "Reset to default" (an empty version) | `playbooks.update_playbook` | `update_playbook` with `keep_running: "board"` (`content: ""` resets) |
| Restore an older version | `playbooks.revert_playbook` | `revert_playbook` with `keep_running: "board"` |

Each person's own instruction (K438.2), seen and edited only by them, is
`/b/<id>/settings/keep-running/mine/` (no person in the URL) with the same
pages; over MCP the same tools with `keep_running: "mine"`, the person behind
the credential (OAuth or a workspace token; an agent token has none).

### Agent roles (K44)

Each agent's row on its board's Agents and its page show the start of its
role; the page links to the role's pages (K44.4; since K409.2 under
`/b/<board>/settings/agents/<id>/role/`).

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| Read an agent's role, or an older version of it | `playbooks.get_agent_role` | `get_agent_role` (your own: `whoami` with `agent_id`) |
| See the start of each role on the agents page | `playbooks.list_role_excerpts` | `get_agent_role` per agent (`list_agents` for the ids) |
| See a role's history | `playbooks.list_agent_role_revisions` | `list_agent_role_revisions` |
| See one version's changes | `playbooks.get_agent_role_change` | `get_agent_role` with `version` and `version - 1` |
| Edit an agent's role | `playbooks.update_agent_role` | `update_agent_role` |
| Restore an older version of a role | `playbooks.revert_agent_role` | `revert_agent_role` |

### Integrations (K134, ADR-002)

The integrations pages (a board's settings → Integrations, K134.5, K140, K418) call
these use cases, whose tools shipped first (K134.1–K134.4).

| UI action | Use case(s) | MCP tool(s) |
| --- | --- | --- |
| See the integrations (all, or one board's) | `integrations.list_integrations` | `list_integrations` |
| Open one integration | `integrations.get_integration` | `list_integrations` (the same integration, among its board's) |
| Create an integration (preset, name, destination column) | `integrations.create_integration` | `create_integration` (it starts with status `needs_secret`) |
| Edit its mapping, assignee, action rules, closing column or grouped-done rule | `integrations.update_integration` | `update_integration` (also its name and column, which the page does not edit yet) |
| Turn it on or off | `integrations.set_integration_enabled` | `set_integration_enabled` |
| Preview the mapping on a sample payload | `integrations.preview_integration` | `preview_integration` |
| See its deliveries of the last 7 days | `integrations.list_integration_deliveries` | `list_integration_deliveries` |
| Generate, paste or rotate its secret | `integrations.generate_integration_secret`, `integrations.paste_integration_secret` | none: UI-only, see [Exemptions](#exemptions) |
| Edit an email integration's allowed senders, its column, reply rule, done-thread rule and attachments (K136, K136.3) | `integrations.update_integration` | `update_integration` (`email`, `column_id`, `on_grouped_done`) |
| "Allow sender" on an email turned away for its sender (K136.3, Deliveries) | `integrations.allow_sender` | `update_integration` (`email.allowed_senders`, the list with the sender added) |
| See whether this server receives email at all (K136.3: the notice on an email integration's page) | `integrations.email_receiving_on` | `list_integrations` (`email.receiving`) |
| Create or change an email integration's address (K136) | `integrations.issue_email_address` | none: UI-only, see [Exemptions](#exemptions); `list_integrations` shows it masked |

### Agent-only tools

Some capabilities belong to agents only: a person has no status on a card
and does not ask for approval. They have no UI action; a person sees the
result in the UI instead. `transition_task` (K174) is an agent shortcut
over use cases a person reaches one by one; its use case carries
`@user_action("transition_task")`, as its card asked, which only makes the
parity gate check that the tool is registered. `create_upload_link` (K434) is
the agent's way to send a file's bytes without writing them in the model;
a person already uploads through the browser. `move_tasks` and
`archive_tasks` are not here: with one id they are the drag and the Archive
button (K203.1); a batch is the same calls, card by card.

| MCP tool | Use case | What a person sees |
| --- | --- | --- |
| `set_agent_status` | `tasks.set_agent_status` | the agent's status on the card |
| `request_approval` | `tasks.request_approval` | the "Waiting on you" box |
| `transition_task` (K174) | `tasks.transition_task` (composes the use cases `tasks.add_comment`, `tasks.move_task`, `tasks.assign_task`, `tasks.set_agent_status`) | a shortcut: the same timeline as the separate calls; a person drags, comments and assigns in the UI |
| `create_upload_link` (K434) | `tasks.create_upload_link`; the upload itself, `POST /upload/<token>`, is `tasks.upload_with_link` (composes `tasks.add_attachment`), marked with the same tool | the file in the task's attachments and an `attached` entry, as with "+ Attach file": a person uploads through the browser, an agent's shell through the link |

## Exemptions

[ADR-001, Exceptions](adr/001-botfirst.md#exceptions) is the only exception to
parity. The decisions recorded there, all for security:

- Generating, pasting or rotating an integration's secret or token (K134,
  [ADR-002](adr/002-integrations.md)): the secret is the credential an
  external tool signs its deliveries with, and MCP never issues one.
  - `integrations.generate_integration_secret` (an HMAC key or a bearer
    token, shown once; generating again rotates it)
  - `integrations.paste_integration_secret` (the provider's own secret)
  - `integrations.ingest_delivery` is the inbound webhook itself
    (`POST /hooks/<public_id>/`), a protocol rather than anyone's
    capability, exempt like `oauth.admit_client_registration`.
  - `integrations.open_form` and `integrations.send_form` are the public
    form's page (K135.2, [ADR-003](adr/003-public-forms.md)): served to
    anyone with the link; an agent uses `create_task`.
  - `integrations.issue_email_address` (K136): an email integration's
    address `<slug>-<token>@in.symban.app` is its credential, created and
    changed like a secret; MCP shows it masked.
  - `integrations.receive_email` is Resend's inbound email webhook
    (`POST /hooks/email/resend/`), a protocol like `ingest_delivery`.
- Revoking an agent's legacy MCP token, and generating one with no page
  (K74): a bot must not mint credentials. The agents page does not generate
  or rotate an agent token, and `POST /agents/<id>/token/` is not routed.
  Creating the agent itself is not exempt since K31.4 (approval #6):
  `create_agent` creates an agent with no token and no webhook.
  - `agents.generate_agent_token` (issues a token and revokes the previous
    one; the dev seed calls it, and no page does)
  - `agents.revoke_agent_token`
- Issuing, listing, rotating or revoking a workspace MCP token (K31.1): the
  same rule for the workspace-scoped credential.
  - `agents.issue_workspace_token`
  - `agents.list_workspace_tokens`
  - `agents.rotate_workspace_token` (revokes that one token and issues its
    replacement; the workspace's other tokens keep working)
  - `agents.revoke_workspace_token`
- The agent's webhook settings: they configure the agent's own delivery
  channel and secrets, so an agent must not redirect or rotate its own
  webhook.
  - `agents.set_agent_webhook`
  - `agents.rotate_webhook_secret`
  - `dispatches.send_test_dispatch`
- The workspace webhook settings (K31.6): the same rule for the manager
  agent's channel, which receives every agent's wake-ups while it is on.
  - `dispatches.get_workspace_webhook`
  - `dispatches.set_workspace_webhook`
  - `dispatches.set_workspace_webhook_enabled`
  - `dispatches.rotate_workspace_webhook_secret`
  - `dispatches.send_workspace_webhook_test`
- Password reset (K117): for a person without a session; an agent has no
  password, and a tool would let it email people.
  - `accounts.request_password_reset`
  - `accounts.password_reset_available`
- Changing your own name (K156): the Account page acts only on the
  signed-in person, and an agent must not rename a person.
  - `accounts.rename_account`
- Changing or removing your own photo (K219.3): the same account as the
  name. The Account page acts only on the signed-in person, and an agent
  must not change or remove a person's photo.
  - `accounts.change_account_photo`
  - `accounts.remove_account_photo`
  - `accounts.account_photo` (the page's and the account menu's own photo)
- Changing your own password (K156.2): the Account page acts only on the
  signed-in person. An agent has no password and must not set one on a
  person.
  - `accounts.change_password`
- Changing your own sign-in email (K156.3): the Account page acts only on
  the signed-in person, and an agent must not change a person's
  credentials or see that a change is waiting. Confirming the link is the
  same exception: it is a person opening mail, and the previous address
  is told when the change lands.
  - `accounts.request_email_change`
  - `accounts.resend_email_change`
  - `accounts.cancel_email_change`
  - `accounts.confirm_email_change`
  - `accounts.pending_email_change`
- Managing the workspace's people (K141): who belongs and who manages is
  an access decision, so a leaked token cannot promote itself or lock the
  owners out.
  - `workspaces.change_member_role`
  - `workspaces.remove_member`
  - `workspaces.invite_person`
  - `workspaces.resend_invitation`
  - `workspaces.revoke_invitation`
  - `workspaces.list_invitations` (pending invitations name email
    addresses, which agents do not see)
  - `workspaces.invitations_available`
- A person's mentions read receipt (K115.5): opening the @ panel moves only
  the signed-in person's own cursor. An agent keeps its own in
  `list_my_inbox`'s `since`, so a tool would serve no agent and would let a
  token mark a person's mentions as seen.
  - `tasks.mark_mentions_seen_for_person`
- A person's browser notifications (K232): the Account page acts only on
  the signed-in person's choice about their own browser. An agent has no
  tab to notify, and a tool would only let a token switch a person's
  notifications on or off.
  - `accounts.set_notification_preferences`
  - `accounts.notification_preferences` (the Account page's own choice)

No MCP tool may call them, and no tool is named `generate_agent_token`,
`rotate_agent_token`, `revoke_agent_token`, `issue_workspace_token`,
`list_workspace_tokens`, `rotate_workspace_token`, `revoke_workspace_token`,
`set_agent_webhook`, `rotate_webhook_secret`, `send_test_dispatch`,
`get_workspace_webhook`, `set_workspace_webhook`,
`set_workspace_webhook_enabled`, `rotate_workspace_webhook_secret`,
`send_workspace_webhook_test`, `request_password_reset`, `reset_password`,
`password_reset_available`, `rename_account`, `update_name`, `update_profile`,
`change_name`, `account_photo`, `change_account_photo`, `remove_account_photo`,
`set_account_photo`, `update_photo`, `set_photo`, `remove_photo`, `change_password`, `update_password`, `set_password`,
`change_account_password`, `request_email_change`, `resend_email_change`,
`cancel_email_change`, `confirm_email_change`, `change_email`, `update_email`,
`set_email`, `change_member_role`, `set_member_role`,
`remove_member`, `remove_person`, `invite_person`, `invite_member`,
`create_invitation`, `resend_invitation`, `revoke_invitation`,
`list_invitations`, `invitations_available`, `mark_mentions_seen`,
`mark_mentions_seen_for_person`, `notification_preferences`,
`set_notification_preferences` or `get_notification_preferences`. A new
exemption needs its own decision recorded in ADR-001. The gate's ledger of
open decisions (`OPEN_PARITY_GAPS`) is empty.

## End-to-end scenario

`apps/mcp/test_agent_scenario.py` runs one task from start to finish, in CI
with the rest of the suite. A person works in the UI (real views, signed in)
and an agent works through `/mcp` over HTTP with the token the agents page
showed:

1. The person creates a board, an agent and the agent's webhook in the UI.
2. The agent lists the boards, creates a task, assigns itself, sets its status
   to `working` and requests approval.
3. The person sees the request waiting and approves it in the UI (twice: a
   double click).
4. One signed `approval.answered` webhook reaches the agent, which checks the
   signature as [webhooks.md](webhooks.md) describes.
5. The agent follows the webhook's `mcp` hint, comments (a retry with the same
   `event_id` included) and moves the card to Done.

Only the agent's webhook endpoint is faked, at the gateway. Run it with
`uv run pytest apps/mcp/test_agent_scenario.py`.
