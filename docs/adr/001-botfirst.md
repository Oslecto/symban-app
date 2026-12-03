# ADR-001: Botfirst principle

- **Status:** Accepted
- **Date:** 2026-11-03
- **Issue:** #3 (epic #2)

## Context

Symban coordinates work between humans and AI agents. Agents are not an
integration bolted onto a human product: they are first-class users. They
create tasks, move cards, comment, ask a human for approval and report status.

If a capability exists only in the UI, an agent cannot use it, and the product
fails at its core purpose. If the UI and the agent interface each carry their
own copy of a rule, the two drift apart: a validation fixed in one path stays
broken in the other, and the activity timeline stops telling the truth about
who did what.

Agents reach Symban through a remote MCP server at `/mcp` (Streamable HTTP,
connect by URL with a token; built in #10). People reach it through Django
views rendered with htmx.

## Decision

**Anything a human can do in the UI must be doable by an agent via MCP.**
Concretely:

1. **One use case per capability.** Every user-facing capability is implemented
   once, as a use case in `apps/<app>/usecases/<verb_noun>.py`. That is where
   validation, rules and persistence orchestration live (see `CLAUDE.md`,
   "Layers" and "Golden rule of the use case").
2. **UI and MCP are thin adapters over the same use cases.** An htmx view and
   an MCP tool are the same kind of thing: parse input → call the use case →
   translate domain exceptions → render the result (HTML for the view, a tool
   result or tool error for MCP). Neither contains business logic, neither
   touches gateways or models directly. MCP tools live in `apps/mcp/tools/`
   (#10) and import only `usecases` and `domain` of other apps; the
   import-linter contract for that module is added together with the module.
3. **Parity is part of "done".** A feature PR that adds or changes a
   user-facing capability is only done when its MCP tool exists in the same
   PR, **or** the PR links the open issue that adds it. Linking an issue is a
   temporary escape hatch that lasts only until the #28 parity gate lands;
   after that the tool ships in the same PR or the use case carries an explicit
   exemption. A PR with no user-facing capability (infra, docs, refactor)
   states "N/A".
4. **Actor attribution.** Every use case that changes state receives an
   `actor` — the person or the agent acting — and writes an entry to the
   activity timeline in the same transaction as the change. The view passes
   the logged-in person; the MCP tool passes the agent resolved from the token.
   The use case never guesses the actor and never treats "no actor" as a
   valid default. The activity entry is written through a gateway, inside the
   same `transaction.atomic()` as the change: either both persist or neither
   does.
5. **Agents report through MCP; there is no inbound webhook for agents.**
   Product decision (Kanbanizator, product owner): agents read state and
   report status — started / blocked / done, approval requests, comments — by
   calling MCP tools on `/mcp`, which call the same use cases as the UI.
   Outbound webhooks remain, only to notify agents and dispatch work to them
   (#26, #27). *Amended by [ADR-002](002-integrations.md) (K134):* external
   tools may create work only through an Integration, a board resource with
   its own actor kind, its own secret and persisted idempotency; there is no
   other inbound webhook.
   *Clarified by K434 (request 605, option A):* a file's bytes may be sent to
   a one-use upload link that the `create_upload_link` tool issues. It is
   not an inbound webhook: the route is fixed, but it has no credential of
   its own; each link is only the continuation of one MCP call, scoped to
   one task and one agent, expiring in minutes, checked again with that
   call's credential.

## Exceptions

These are the **only** exceptions to the parity rule. Each is a product
decision by the owner.

### MCP tokens (2026-11-03; revised by K31.4, 2026-11-06, and K74, 2026-11-09)

- **Revoking an agent's MCP token is UI-only. Generating one is not a page
  action (K74).** Both use cases exist, and neither has an MCP tool. (#7, #25)
- **The agents page no longer generates or rotates an agent token (K74).**
  `POST /agents/<id>/token/` is not a route, so that POST does not replace
  the current token. Revoking a legacy token stays on the page.
  `generate_agent_token` stays exempt: the dev seed still issues one, and
  MCP must not mint an agent token.
- **Why: security.** The MCP token is the agent's credential. If a bot could
  mint tokens, one leaked token could be used to issue more credentials, keep
  access after its own token is revoked, or revoke the tokens of other
  agents. A human must stay in the loop for every credential an agent holds.
- **Creating an agent is no longer an exception (K31.4).** Until K31.4 it was
  UI-only with the tokens. The owner approved it through MCP on K31 (approval
  request #6): the `create_agent` tool and the agents page call the same use
  case (`agents.create_agent`), with the same name and color rules. It
  creates **no token and no webhook** and returns no secret, so it issues no
  credential: the new agent can be assigned tasks and named in `as_agent` at
  once, and a person adds a token or a webhook on the agents page if the
  agent needs one. Which credential may declare which `as_agent` is not
  decided here (approval request #7 on that is open).
- **`as_agent` is optional in `create_board` and `create_agent` (K65,
  2026-11-07).** the owner, approval request #29 on K57.4 and #39 on K65
  (option A): workspace writes need no acting agent. Without `as_agent` an
  agent token acts as its own agent; a workspace token acts as no agent,
  so the workspace webhook gets `actor: null` and `change.credential`, and
  the `event_id` replay is keyed by that token. Since K395.7 an agent token
  creates no board: an MCP board's creator and first member is the
  credential's person.
  Every other write still requires `as_agent` (K31.2). These two writes keep no timeline (#100),
  so no activity entry goes without an actor. Details in
  [docs/mcp.md](../mcp.md#workspace-writes-without-as_agent-k65).
- **Workspace MCP tokens are UI-only too (K31.1, 2026-11-05).** Issuing,
  listing, rotating and revoking a workspace-scoped MCP token
  (`agents.issue_workspace_token`, `agents.list_workspace_tokens`,
  `agents.rotate_workspace_token`, `agents.revoke_workspace_token`) have
  use cases but no MCP tool, for the same reason: a workspace token is a
  credential, and MCP never mints, rotates or revokes access credentials.
  The use cases also refuse an agent actor. A workspace may hold several
  at once (one per MCP connection); sharing MCP this way is optional, and
  agents keep their own tokens. Approved by the owner on K31 (approval request
  #6, design close comment 131).
  Listing those tokens by the person who created them
  (`agents.list_keys_by_issuer`, K143: the remove-person confirmation
  names the access keys that keep working) is UI-only for the same reason.
- **OAuth connections are workspace MCP credentials too (K107,
  2026-11-07).** Approving an OAuth client on the consent screen
  (`oauth.approve_connection`) creates a connection that acts as a
  workspace token; it is UI-only for the same reason, and the owner decided the
  consent screen is UI-only on K107. Listing the connections
  (`oauth.list_oauth_connections`) and revoking one (through
  `agents.revoke_workspace_token`) are UI-only like the workspace tokens. Admitting a dynamic client
  registration (`oauth.admit_client_registration`) is part of the OAuth
  protocol that `/oauth/register/` serves to clients, not a capability of
  a person or an agent, so it has no tool either.

### Agent webhook settings (2026-11-05)

- **Setting an agent's webhook URL, rotating its webhook signing secret and
  sending a test webhook are UI-only** (`agents.set_agent_webhook`,
  `agents.rotate_webhook_secret`, `dispatches.send_test_dispatch`). They have
  use cases like any other capability, but no MCP tool. (#26, #89)
- **Why: security.** These configure the agent's own delivery channel and
  its secrets. An agent must not redirect its own webhook (task snapshots
  would go wherever a leaked token says) or rotate its own signing secret.
  A human stays in the loop for where dispatches go and how they are signed.
- **The workspace webhook settings are UI-only too (K31.6, 2026-11-06).**
  Reading, saving (manager agent, URL, Authorization), turning on or off,
  rotating the signing secret of and sending a test to the workspace's
  manager webhook (`dispatches.get_workspace_webhook`,
  `dispatches.set_workspace_webhook`,
  `dispatches.set_workspace_webhook_enabled`,
  `dispatches.rotate_workspace_webhook_secret`,
  `dispatches.send_workspace_webhook_test`) have use cases but no MCP tool,
  for the same reason: turning it on reroutes every agent's wake-ups to one
  URL, so where they go and how they are signed stays with a person. The
  use cases also refuse an agent actor. Approved by the owner on K31 (approval
  request #6, task 27).

### Integration secrets (K134, 2026-11-09)

- **Generating, pasting or rotating an integration's secret or token is
  UI-only** ([ADR-002](002-integrations.md)). It has a use case like any
  other capability (`integrations.generate_integration_secret`,
  `integrations.paste_integration_secret`, K134.3), but no MCP tool. Configuring the integration itself (create, list, edit, turn on or
  off, preview) has its tools.
- **Why: security.** The secret is the credential an external tool signs
  its deliveries with, and MCP never issues a credential: a leaked token
  must not be able to mint the secret of an integration that creates tasks
  in a board. Approved by the owner on K134 (approval request #52).
- **Receiving a delivery is not a capability.** `POST /hooks/<public_id>/`
  is a protocol served to external tools, like the OAuth client
  registration above, so it has no tool either
  (`integrations.ingest_delivery`).
- **An email integration's address is a secret too (K136, 2026-11-09).**
  Creating or changing the address `<slug>-<token>@in.symban.app` of an
  email integration is UI-only (`integrations.issue_email_address`): the
  token is what lets anyone create tasks by email, so it is a credential,
  and MCP shows the address masked. Its allowed senders and reply rule have
  their tool (`update_integration`). Resend's inbound webhook
  (`POST /hooks/email/resend/`, `integrations.receive_email`) is a protocol
  like `ingest_delivery`. Approved by the owner on K136 (approval requests #54
  and #55).

### Public forms (K135.2, 2026-11-09)

- **Opening and sending a public form is not a capability either.**
  `GET/POST /f/<public_id>/` is a page served to anyone with the link, with
  no session and no token ([ADR-003](003-public-forms.md)), so it has no
  tool (`integrations.open_form`, `integrations.send_form`). An agent that
  wants a task calls `create_task`; configuring the form has its tools
  (`create_integration`, `update_integration`, `set_integration_enabled`).

### Password reset (K117, 2026-11-08)

- **Asking for a password reset link and setting a new password with it
  are UI-only** (`accounts.request_password_reset`, and
  `accounts.password_reset_available`, which shows or hides
  "Forgot password?" and the reset pages). Setting the new password is
  Django's own `PasswordResetConfirmView`, with no use case of ours.
- **Why.** They are for a person with no session, who proves who they are
  by opening an email. An agent has no password (it connects with an MCP
  token or OAuth), so it has nothing to reset; and a tool that asks for a
  reset would let an agent send emails to people of its workspace or
  others, a spam and phishing vector. Approved by the owner on K117 (approval
  request #45, decision 12).

### Account name (K156, 2026-11-09)

- **Changing your own name is UI-only** (`accounts.rename_account`, the
  Account page). The page and `POST /settings/account/name/` act only on
  `request.user`. There is no user id in the URL or the form.
- **Why.** A name is the signed-in person's account, not a board action.
  An agent must not rename a person. Approved by the owner on K156 (approval
  request #94, decision 14).

### Account photo (K219.3, 2026-11-17)

- **Changing or removing your own photo is UI-only**
  (`accounts.change_account_photo`, `accounts.remove_account_photo`, and
  `accounts.account_photo`, which shows the photo on the Account page and
  in the account menu). The page and `POST /settings/account/photo/` and
  `POST /settings/account/photo/remove/` act only on `request.user`, in
  their current workspace. There is no user id in the URL or the form.
- **Why.** The photo is the signed-in person's account, like the name. An
  agent must not change or remove a person's photo. An agent's own image
  is not this exception: it goes through `update_agent` (K219.2). The image
  is read at `/avatars/<id>.webp` by anyone of the workspace, a person or
  a token, as an agent's image (K219.1). Approved by the owner on K219
  (approval request #207, decision 1A).

### Account password (K156.2, 2026-11-09)

- **Changing your own password is UI-only** (`accounts.change_password`,
  the Account page). The page and `POST /settings/account/password/` act
  only on `request.user`. There is no user id in the URL or the form.
- **Why.** A password is the signed-in person's credential. An agent has
  no password (it connects with an MCP token or OAuth) and must not set
  one on a person. Approved by the owner on K156 (approval request #94,
  decision 14).

### Account email (K156.3, 2026-11-09)

- **Changing your own sign-in email is UI-only**
  (`accounts.request_email_change`, `accounts.resend_email_change`,
  `accounts.cancel_email_change`, `accounts.confirm_email_change`, and
  `accounts.pending_email_change`, which tells the Account page whether a
  change is waiting). The page and its posts act only on `request.user`.
  The confirmation link carries no user id and works without a session.
  There is no MCP tool.
- **Why.** The sign-in email is the person's credential. An agent must not
  change it, send the confirmation, cancel it, or read that a change is
  waiting. Approved by the owner on K156 (approval request #94, decision 14).
  The short notice to the previous address, sent when the change is
  confirmed, is part of that same approval (revision of decision note 69).

### Workspace people (K141, 2026-11-09)

- **Changing a person's role and removing a person from the workspace are
  UI-only** (`workspaces.change_member_role`,
  `workspaces.remove_member`, the Members page, K141.1). So are inviting
  a person by email, resending and revoking an invitation
  (`workspaces.invite_person`, `workspaces.resend_invitation`,
  `workspaces.revoke_invitation`, K141.2), the list of pending
  invitations (`workspaces.list_invitations`: it names people's email
  addresses, which agents do not see) and whether invitations are on
  (`workspaces.invitations_available`, a page switch). So is accepting an
  invitation on its emailed link's page (`workspaces.open_invitation`,
  `workspaces.accept_invitation`, `workspaces.sign_up_and_accept`, K141.3):
  it is a person proving the address the invite went to and joining with
  an account of their own, which an agent has neither of. Reading the people
  and their roles is not an exception: the Members page and the MCP
  `list_people` tool share `workspaces.list_members`.
- **Why: access.** Who belongs to a workspace and who manages it is the
  same kind of decision as issuing a credential: a leaked MCP token must
  not be able to bring people in, make itself an owner's peer or lock the
  owners out. Only an owner (a person) may; the use cases refuse an agent.
  Approved by the owner on K141 (approval request #56, option B, decision 4).
- **Per-board access** is the next section (K395.6). A single-board guest
  (K142, K395 phase 3) is not decided here.

### Board access (K395.6, 2026-11-27)

- **Who opens a board is managed on its Access page only.** Making a board
  private or open to the workspace (`boards.set_board_visibility`),
  adding and removing its members (`boards.add_board_member`,
  `boards.remove_board_member`), the Access page itself
  (`boards.get_board_access`) and the switcher's "Owner access" and "Leader access" groups
  (`boards.list_apart_access`, K398.5) have use cases but no MCP tool. Only the
  board's creator, a leader of its team (K398.4) or a workspace Owner
  changes it, and only a person: the use cases refuse an agent. Since
  K398.4 `set_board_visibility` also sets the board's team (a Team board
  or a private one whose team's leaders open it).
- **What MCP keeps:** the filter. Every tool answers with the boards the
  credential's person opens (K395.2, K395.3), and `create_board` makes a
  board for that person (K395.7), open to the workspace (K452: the same
  default as the page; it was private until then).
- **Why: access**, as for Workspace people above: a leaked token must not
  open a private board to itself or to others. The owner on K395 (comment
  21172: "vamos fazer hoje só pela interface"), confirmed in approval
  request #449 (option A, decision 9).

### Teams (K398.3, 2026-11-27)

- **Teams are managed on the Teams page only.** Reading the page
  (`workspaces.get_teams_page`), creating, renaming and deleting a team
  (`workspaces.create_team`, `workspaces.rename_team`,
  `workspaces.delete_team`, a workspace Owner only), and adding and
  removing its people and marking its leaders
  (`workspaces.add_team_member`, `workspaces.remove_team_member`,
  `workspaces.set_team_leader`, an Owner or a leader of the team) have use
  cases but no MCP tool. Only a person: the use cases refuse an agent.
  So do the teams the New board form offers (`boards.get_new_board_teams`,
  K398.5: the person's teams, every team for an Owner, Team preselected
  for someone in exactly one) and each person's teams on the Members page
  (`workspaces.list_member_teams`, read only).
- **What MCP keeps:** the filter. A Team board opens to its team and a
  team's leaders open every board of it, through the same check every
  tool already applies (K398.1); `create_board` makes a workspace board
  with no team (K452).
- **Why: access**, as for Board access above: who is in a team decides
  who opens its boards, so a leaked token must not join a team. The owner on
  K395 (comment 21172, approval #449 decision 9), confirmed for the Teams
  interface in approval #464.

### Sign up (K166, 2026-11-12)

- **Creating an account on the public sign-up page is UI-only**
  (`workspaces.request_signup`, the email + Turnstile step;
  `workspaces.open_signup`, the page behind the emailed link;
  `workspaces.complete_signup`, name and password, then joining a pending
  invitation or starting a workspace; and `workspaces.signup_available`,
  the `SIGNUP_ENABLED` page switch). There is no MCP tool, and
  `get_onboarding_guide` does not change.
- **Why.** It is a person proving their own address by email and making
  their own credential, which an agent has neither of; like accepting an
  invitation (Workspace people, above). A tool would let a leaked token
  send email to any address or mint accounts. Approved by the owner on K166
  (approval request #148, the design's "ADR-001" item).

### A person's mentions read receipt (K115.5, 2026-11-17)

- **Marking your own mentions as seen is UI-only**
  (`tasks.mark_mentions_seen_for_person`). Opening the top bar's @ panel
  moves the signed-in person's cursor (`Membership.mentions_seen_until`, a
  timeline id) to the newest mention the panel showed, which clears the
  count. `POST /mentions/seen/` acts only on `request.user`, in their
  current workspace; there is no person id in the form. It changes no task,
  so it writes no timeline entry.
- **Reading the panel is not this exception.** `tasks.list_my_mentions`
  is the person's side of the agent's inbox and carries
  `@user_action("list_my_inbox")`: an agent reads the same mentions of
  itself there (K115.3).
- **Why.** An agent already keeps its own "seen" as the cursor it passes to
  `list_my_inbox` (`since`), and a person does not use MCP. A
  `mark_mentions_seen` tool would serve no agent and would let a token mark
  a person's mentions as seen. Approved by the owner on K115 (approval request
  #202, item 7).

### A person's browser notifications (K232, 2026-11-17)

- **Choosing your own browser notifications and their sound is UI-only**
  (`accounts.set_notification_preferences`, and
  `accounts.notification_preferences`, which shows the choice on the
  Account page). The page and `POST /settings/account/notifications/` act
  only on `request.user`, in their current workspace
  (`Membership.notify_browser`, `Membership.notify_sound`). There is no
  user id in the URL or the form. The browser's own permission is asked
  only when the person clicks, and is never stored.
- **Why.** It is the person's choice about their own browser, like the
  name and the photo. An agent has no browser tab to notify: it learns of
  its mentions and requests by webhook and `list_my_inbox`. A tool would
  only let a token switch a person's notifications on or off. Design
  decision 12 on K232.

### Visitor analytics (K207, 2026-11-19)

- **Recording a public page view is UI-only** (`analytics.record_page_view`,
  the `landing_viewed` event from `/` and `GET /signup/`, through
  `core.page_views.tracks_page_view`). It is telemetry of an anonymous
  visitor, not a capability of a person or an agent: no agent "visits the
  landing", so there is no MCP tool. Design decision 4 on K207; the owner
  approved the solution (approval request 235).
- **Recording a step of the onboarding assistant is UI-only** (K320,
  `analytics.record_onboarding_step`, the `onboarding_step_viewed` event
  from the `/boards/welcome/` screens, through
  `core.onboarding_steps.tracks_onboarding_step`). Same reason: it is
  telemetry of a page a person opened, not a capability. An agent does not
  open the assistant's screens; it sets the workspace up over MCP. Design
  solution on K320 (the event is "UI-only telemetry, like
  `landing_viewed`").

### Unsubscribe link (K322, 2026-11-22)

- **Opting out of the activation and reactivation emails by the link in
  the email is UI-only** (`lifecycle.unsubscribe`, and
  `lifecycle.undo_unsubscribe`, the page's Undo). `GET` and the mail
  client's one-click `POST` (RFC 8058, `List-Unsubscribe-Post`) on
  `/email/unsubscribe/<token>/` opt out at once; `POST .../undo/` opts back
  in. The token is the person's id signed with `SECRET_KEY` under its own
  salt; there is no session and no account page for it yet.
- **Why.** Like the password reset, it is for a person with no session who
  proves who they are by opening an email. Agents do not get these emails,
  so they have nothing to opt out of, and a tool that opts people out
  would let a token silence the emails of people of its workspace.
  Opting out from the account's preferences, with its MCP tool, is
  K325 (phase 2). Design solution on K322 (comments 14446 and 14451);
  approved by the owner
  (approval request #303, option A).

### Not capabilities (K50, 2026-11-07)

- **A display preference kept only in the browser is not a capability.**
  Choosing the theme (System / Light / Dark in the account menu) is stored in
  the browser's localStorage: no model, no use case, nothing for an agent to
  read or change, so there is no MCP tool and nothing for the parity gate to
  check. The owner, approval request #41 on K50 (option C + localStorage). If the
  theme ever moves to the account, it becomes a use case with its tool, or a
  new exception here.
- **An unsent draft kept only in the browser is not a capability** (K359).
  What a person typed in a card and has not sent (`js/drafts.js`) stays in
  that browser's localStorage and never reaches the server: no model, no use
  case, nothing for an agent to read or change. Sending it is the capability,
  and that already has its tool (`add_comment`). The owner approved the
  browser-only design on approval request #361 on K359.

### Enforcement

The #28 parity gate lists these use cases as explicit exemptions, citing this
section. Any new exception needs its own decision recorded here.

## Consequences

- **Positive.** One rule, one place: a fix or a new validation reaches people
  and agents at once. The timeline answers "who did this, human or bot?" for
  every change. Tests target the use case and cover both entry points.
- **Cost.** Every feature carries an extra adapter (the MCP tool) and its test.
  Design decisions that only make sense with a mouse (e.g. drag and drop) must
  be expressed as an intent the use case understands (e.g. `move_task(task,
  column, position)`), which is the right shape anyway.
- **Review.** The PR template has an "MCP parity" checkbox; reviewers reject a
  feature PR that neither adds the tool nor links the issue for it.
- **Automation (later).** #28 turns the checkbox into a CI gate: use cases
  marked as user actions must have a registered MCP tool (or an explicit
  exemption), plus an end-to-end agent scenario.
- **Deployment.** MCP Streamable HTTP holds long-lived streaming responses,
  which needs an ASGI server; today the app runs on gunicorn (WSGI). Either the
  app moves to ASGI or `/mcp` runs as a separate process. To be decided in #10.
- **Idempotency.** The retry surfaces are MCP tool calls (an agent may
  repeat a call whose response it did not receive), outbound webhook
  deliveries and, since ADR-002, integration deliveries (a provider redelivers
  what it thinks failed); all follow `CLAUDE.md`, "Idempotency".
- **Design prototype.** The "Webhook" panel in the task modal of
  `docs/design/prototype-v6.html` (the `url` built around line 425 and the
  `<details class="hook">` block around lines 449–450, showing
  `POST /v1/hooks/.../tasks`) predates this decision and is obsolete: there is
  no inbound webhook to document. In #15 (task modal) that panel becomes an
  example MCP tool call for the task, not a webhook URL.
- **Existing code.** `apps/boards/usecases/create_board.py` predates this ADR
  and takes no `actor`: there is no `Person`, `Agent` or `Activity` model yet
  (#5, #7, #9). Since #9 every use case that changes a task takes an actor
  and writes a task timeline entry; changes outside a task (boards, columns,
  agents) have no timeline yet and wait on #100.

## Alternatives considered

- **Separate REST API for agents, MCP later.** Rejected: two agent interfaces
  to keep in sync, and MCP is what agent runtimes already speak.
- **Inbound webhooks for agent status callbacks.** Rejected: a second agent
  write path parallel to MCP, with its own signature, schema and retry
  contract, and logic that would drift from the use cases.
- **MCP tools calling gateways directly for speed.** Rejected: duplicates the
  rules held by the use case and bypasses actor attribution.
- **Parity as a guideline, not a rule.** Rejected: "we will add the tool later"
  is how agent support rots; the cost of the rule is small per feature.
