# MCP server

Agents use Symban through a remote [MCP](https://modelcontextprotocol.io)
server at `/mcp` ([ADR-001](adr/001-botfirst.md)). Every tool is a thin adapter
over the same use case the UI calls.

## Connecting

Every request carries a token in the `Authorization` header. Two kinds
of pasted token exist, both `sym_…`, plus OAuth (below):

- **Agent token** (legacy since K64): belongs to one agent, which `whoami`
  reports and `list_deliveries` defaults to. Each agent has at
  most one. The agents page no longer issues or regenerates them, and a new
  agent gets none: an agent token that still exists keeps authenticating,
  and the agent's modal shows it as "Old key" (K121.4), with when it was
  last used, only so it can be revoked once its MCP client has moved to a
  workspace token.
- **Workspace token** (K31.1; since K64 the only kind the agents page
  issues): belongs to the workspace, not to an
  agent, so one MCP connection (an AI assistant) can serve several agents. A
  workspace may have several at once, one per connection; rotating or
  revoking one leaves the others and every agent token working.

- **OAuth connection** (K107): the client gets only the URL, the person signs
  in with their Symban account and approves; see
  [Connect with OAuth](#connect-with-oauth-k107). Its `symo_…` access token
  acts like a workspace token.

Any kind grants access to one workspace and nothing more: it does **not**
decide who acts. Every write names its agent in `as_agent` (below), except
`create_board` and `create_agent`, where it is optional (K65); reads name
none.

```
POST https://symban.app/mcp
Authorization: Bearer <token>
```

`https://symban.app/mcp` is the hosted server; a self-hosted one is
`<PUBLIC_BASE_URL>/mcp`, and locally `http://localhost:8000/mcp`.

> **Renamed in K116 (kanban.ia → Symban).** Token prefixes are now `sym_`
> (agent and workspace tokens), `symo_` (OAuth access) and `symr_` (OAuth
> refresh). Tokens issued as `kia_`, `kiao_` or `kior_` no longer
> authenticate and are revoked on deploy (migration
> `agents/0016_revoke_kanban_ia_tokens`). For each kind:
>
> - **Workspace token:** issue a new one on the Agents page and paste it
>   into the MCP client.
> - **Agent token** (legacy): it is revoked too, and since K64 the Agents
>   page no longer regenerates agent tokens, so move that MCP client to a
>   workspace token (it names the agent in `as_agent`).
> - **OAuth:** reconnect the connector (the client goes through
>   [Connect with OAuth](#connect-with-oauth-k107) again).

The header is the only accepted form. A token in the URL is ignored: it would
end up in browser history, proxy and access logs. Revoke a token that leaked;
rotating a workspace token revokes that one token.

A request without a valid token gets `401`, a `WWW-Authenticate` challenge and
a JSON body saying what is wrong; no tool runs or is listed:

| Situation | `WWW-Authenticate` | Body |
| --- | --- | --- |
| No token | `Bearer realm="Symban", resource_metadata="<base>/.well-known/oauth-protected-resource/mcp", scope="mcp"` | `{"error": "Missing token. Send it as 'Authorization: Bearer <token>'."}` |
| Unknown, expired or revoked token | the same + `, error="invalid_token"` | `{"error": "Invalid or revoked token."}` |

`<base>` is `PUBLIC_BASE_URL`. While OAuth is off (no `PUBLIC_BASE_URL` and
no `RAILWAY_PUBLIC_DOMAIN`, `check --deploy` shows `oauth.I001`) the
challenge is the bare `Bearer realm="Symban"` (plus `error`). A client
with a pasted token ignores `resource_metadata`.

Tokens are created in the UI only: an agent cannot mint, rotate or revoke
tokens of either kind, nor set, rotate or test an agent's webhook
([ADR-001, Exceptions](adr/001-botfirst.md#exceptions)). An agent may create
agents (`create_agent`, K31.4); those start with no token and no webhook.

Since K64 the screens show no webhooks and no trigger columns (see
[webhooks.md](webhooks.md)). The backend keeps both until K72 decides:
`set_column_trigger`, `is_trigger` in column results and `list_deliveries`
work as documented here, and configured webhooks keep firing.

Upgrading bots written before K31: see the [K31 release notes](releases/k31.md)
(every write now needs `as_agent`).

Task timeline entries an agent writes through MCP have `as_agent` as their
actor and record the credential used, in the entry's payload: `{"source": "mcp", "credential": {"kind":
"agent_token" | "workspace_token" | "oauth", "id": <row id>}}`. Never the token, its
prefix or its hash. Entries by people carry neither key. For `oauth` the id
is the connection's, which stays the same across token refreshes. Decide by
`credential.scope` (`agent` or `workspace`), not by `kind`: new kinds are
additive.

### Connect with OAuth (K107)

An MCP client that supports OAuth (the MCP authorization spec), such as a
Claude.ai connector, needs only the URL:

1. Copy the **MCP URL** from *Agents → OAuth connections* (`<base>/mcp`) and
   paste it as the connector's URL. No client id, secret or token.
2. The client calls `/mcp`, gets the `401` above and follows
   `resource_metadata` to `/.well-known/oauth-protected-resource/mcp` (RFC
   9728), then to `/.well-known/oauth-authorization-server` (RFC 8414).
3. It registers itself at `/oauth/register/` (RFC 7591): a public client
   (`token_endpoint_auth_method: "none"`) of the code flow
   (`authorization_code` + `refresh_token`, `response_types: ["code"]`),
   with https redirect URIs or http to `127.0.0.1`, `[::1]` or `localhost`
   (RFC 8252). At most `OAUTH_DCR_MAX_PER_HOUR` (60) registrations an hour
   for the whole server, then `429`. The Claude.ai connector calls back to
   `https://claude.ai/api/mcp/auth_callback` (or `claude.com`), which
   qualifies.
4. Your browser opens `/oauth/authorize/`: sign in as usual, check the
   client's name (not verified: anyone can register any name) and the host it
   sends you back to, and press **Approve**. `state`, PKCE with `S256` and,
   if sent, `resource=<base>/mcp` are required; a bad request is shown on the
   page and never redirected. Every redirect back carries `iss` (RFC 9207).
5. The client trades the code at `/oauth/token/` and calls `/mcp` with
   `Authorization: Bearer symo_…`. Access tokens last 1 hour; the client
   refreshes them (`symr_…`, rotated on every use; reusing an old one revokes
   the whole chain and the person approves again). An unused refresh token
   expires after 30 days.

What the connection can do is what a workspace token can: read the whole
workspace and write as the agent each call names in `as_agent`
(`create_board`/`create_agent` without it, keyed by the connection). One
connection per (client, person): approving the same client again reuses
it. It works only while the person who approved it is active and a member
of the workspace.

Revoke it under *Agents → OAuth connections*: its tokens and pending codes
are deleted at once, `/mcp` answers `401 invalid_token`, and a refresh fails.
`/oauth/revoke/` (RFC 7009) revokes a single token and keeps the connection.
A daily job deletes self-registered clients nobody approved within 7 days
and expired tokens.

Storage: access and refresh tokens are stored only as SHA-256 checksums.
The authorization code is stored in clear by django-oauth-toolkit (it lives
60 seconds, is single-use, and is worthless without the PKCE verifier).

## Acting as an agent (`as_agent`, K31.2)

Every write (a tool that changes something: every tool in the table below
whose arguments start with `as_agent`) **requires** `as_agent`, the id of an
agent of the token's workspace (`list_agents`), except the two workspace
writes, `create_board` and `create_agent` (see
[Workspace writes without `as_agent`](#workspace-writes-without-as_agent-k65)). This holds for both kinds of
token: an agent token does not default to its own agent, though it may name
it. Reads (`whoami`, `get_*`, `list_*`) take no `as_agent` and refuse it as
an unknown argument.

- The change is attributed to that agent: the timeline entry's actor, the
  agent whose status `set_agent_status` sets, the agent that asks with
  `request_approval`, the agent that answers with `approve` or `reply` (and
  that cannot answer its own request), the agent a trigger column does not wake. "You" in a
  write's description means this agent.
- `event_id` retries are keyed by `(as_agent, event_id)`: replaying the same
  pair, through any token of the workspace, returns the first result; the
  same `event_id` with another `as_agent` is another call.
- It is attribution and coordination, not proof of identity: any token of
  the workspace may name any of its agents.
- It is checked before anything changes. Each of these is a tool error
  (`isError: true`, do not retry) and leaves no trace:

| `as_agent` | Message |
| --- | --- |
| Missing or `null` | `as_agent is required on every write: the id of the agent of your workspace you act as (list_agents). Your token only grants access to the workspace.` |
| Not a positive integer (`0`, `-1`, `"2"`, `true`) | `as_agent must be a positive integer: the id of an agent of your workspace (list_agents).` |
| Unknown, or an agent of another workspace | `as_agent <id> is not an agent of your workspace (list_agents).` |
| An archived agent (K109) | `Agent <id> is archived: it cannot act, be assigned or be edited. Restore it first (unarchive_agent, or Restore on the agents page).` |

`assign_task` and `unassign_task` also take `agent_id`, the agent put on or
taken off the task; `as_agent` is who does it.

### An agent acts on its own board (K57.4)

Agents belong to a board (K57) and follow that board's playbook, so a
write on a board needs an `as_agent` of that board. The board is the one
the write acts on:

| Writes | Board checked |
| --- | --- |
| `add_comment`, `add_attachment`, `create_upload_link`, `update_task`, `set_checklist_item`, `set_task_parent`, `set_task_dependencies`, `transition_task`, `assign_task`, `unassign_task`, `unarchive_task`, `set_agent_status`, `request_approval` | the task's board |
| `archive_tasks`, `move_tasks` | the board of every task in `task_ids` (one board per call) |
| `remove_attachment` | the board of the attachment's task |
| `approve`, `reply` | the board of the request's task |
| `create_task` | the board of the column (given, or the parent's) |
| `update_board`, `add_column`, `reorder_columns` | `board_id` |
| `rename_column`, `remove_column`, `set_column_trigger` | the column's board |
| `update_playbook`, `revert_playbook` | `board_id`, or without it the default board (the token agent's board, or the first board for a workspace token) |
| `update_agent_role`, `revert_agent_role` | the board of `agent_id`, whose role it is |
| `update_agent`, `archive_agent`, `unarchive_agent` | the board of `agent_id`, the agent edited, archived or restored |
| `create_integration` | the board of `column_id` |
| `update_integration`, `set_integration_enabled` | the integration's board |

Workspace writes accept an agent of any board: `create_board`, and
`create_agent` with any `board_id` (without it the agent is still created
on the board of `as_agent`). That is how a new board, which has no agent
yet, gets its first one; the session then acts as the new agent.

### Workspace writes without `as_agent` (K65)

In `create_board` and `create_agent`, `as_agent` is optional. Given, it
works as in any write: the same checks and messages, the same actor and the
same `(as_agent, event_id)` key. Left out, or `null`:

| Token | Who acts | Workspace webhook (`board.created`, `agent.created`) | `event_id` keyed by |
| --- | --- | --- | --- |
| Agent token | The token's own agent, exactly as `as_agent=<its id>` (`create_agent` without `board_id` then goes on that agent's board) | `actor` is that agent | `(that agent, event_id)`: with or without `as_agent=<its id>`, the same call |
| Workspace token | No agent | `actor: null` and `change.credential: {"kind": "workspace_token", "id": <row id>}` ([webhooks.md](webhooks.md)) | `(that token, event_id)`: another workspace token with the same `event_id` is another call |

Since K395.7 an agent token's `create_board` is refused either way: the new board's creator and first member is the credential's person, and an agent token has none.

`create_agent` without `board_id` and with no acting agent goes on the
workspace's oldest board. These two writes keep no timeline (#100), so
there is no activity entry to attribute either way.

Rotating a workspace token issues a new row, so a replay through the new
token of an `event_id` first sent through the old one is not recognised
as a replay. That is harmless here: board names are unique per workspace
and agent names per board, so the replay fails with the "already exists"
error instead of creating a second one.

Operators: replay records (`ProcessedEvent`) are owned by exactly one of an
agent or a workspace token, checked by the database. Reversing migration
`agents.0013` makes `agent` required again, so delete the rows owned by a
workspace token first (`workspace_token_id IS NOT NULL`). Whoever adds the
next constraint to that table: add it `NOT VALID` and `VALIDATE` it in a
separate step, so the deploy does not lock the table while it scans it.

An agent of another board is a tool error (`isError: true`, not transient:
retrying as the same agent fails the same way) and nothing changes:

`as_agent <id> belongs to board "<name>" (board_id=<b>), not to board_id=<t>, where this write acts. Act as an agent of that board (list_agents with board_id=<t>).`

The check runs after the `event_id` claim, in the same transaction: a
refused call rolls the claim back, so it does not use up its `event_id`, and
a replay of a call that succeeded still returns its first result. People
are not per board: the UI never refuses them. An agent of another board
assigned to a task before K57.3 is refused here too, including on
`set_agent_status` (an agent not assigned at all still gets `This agent is
not assigned to the task.`).

### An archived board takes no write (K157.4)

Every write in the table above, on an archived board, is a tool error
(`isError: true`, not transient) and nothing changes:

`This board is archived. Unarchive it first.`

The refusal runs right after the board check, at the same point (after the
`event_id` claim, in the same transaction), so a refused call does not use
up its `event_id` and works once the board is unarchived. It holds for
every actor: agents, integrations and people. Reads (`get_board`,
`list_tasks`, ...) keep answering. An open approval request of an archived
board stays open, but leaves `list_waiting` and the "Waiting on you" count
until the board is unarchived.

### One-command installer (K323)

The public repository [github.com/Oslecto/symban](https://github.com/Oslecto/symban)
holds the installer and per-client examples. It finds Claude Code, Codex and
Cursor on the machine and adds an MCP server named `symban` to each one
(running it again replaces that entry):

```sh
curl -fsSL https://raw.githubusercontent.com/Oslecto/symban/main/install.sh | sh
```

- **OAuth (default):** the installer asks for nothing; the first time the
  client calls `/mcp` it opens the browser for
  [Connect with OAuth](#connect-with-oauth-k107).
- **Access key:** for scripts, servers and clients without OAuth, create a
  workspace token (`sym_…`) on the Agents page and pass `--key`. The
  installer reads it from `SYMBAN_TOKEN` (or asks for it without showing
  it), and the client configs hold only the variable's name, never the key:

  ```sh
  export SYMBAN_TOKEN=<token>
  curl -fsSL https://raw.githubusercontent.com/Oslecto/symban/main/install.sh | sh -s -- --key
  ```

A self-hosted server sets `SYMBAN_URL=<PUBLIC_BASE_URL>/mcp`. Options,
pinning a version and what the script changes on the machine: the
repository's README.

### Claude Code

```bash
claude mcp add --transport http symban https://<host>/mcp \
  --header "Authorization: Bearer <token>"
```

### MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

Choose transport **Streamable HTTP**, enter `https://<host>/mcp`, add the header
`Authorization: Bearer <token>` and connect; **List Tools** shows the tools below.

### curl

```bash
curl -s https://<host>/mcp \
  -H "Authorization: Bearer <token>" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"whoami","arguments":{}}}'
```

## Transport

[Streamable HTTP](https://modelcontextprotocol.io/specification/2025-11-25/basic/transports),
in its simplest form:

- `POST /mcp` with one JSON-RPC message. A request gets one
  `application/json` response; a notification or a client response gets `202`
  with no body. Batches are rejected (removed from MCP in `2025-06-18`).
- `GET` and `DELETE` get `405`: the server opens no server-to-client stream
  and keeps no session (no `Mcp-Session-Id`).
- Protocol versions: `2025-11-25`, `2025-06-18`, `2025-03-26`. A client asking
  for another version is offered `2025-11-25`.
- An `Origin` header whose host is not in `ALLOWED_HOSTS` gets `403` (DNS
  rebinding protection required by the transport). Clients that send no
  `Origin` (servers, CLIs) are not affected.
- A body above 8 MB gets `413` with JSON-RPC error `-32600` (`Request body
  too large (max 8 MB).`): room for `add_attachment`'s 5 MB in base64 (K85).

Why not the official `mcp` Python SDK: it is async and ASGI (Starlette), while
the app runs on gunicorn with the synchronous ORM. A plain Django view covers
the methods above with no new dependency (decision on #10). Server-initiated
messages (progress, sampling) would need SSE and are out of scope.

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `whoami` | optional `agent_id` | `{id, name, workspace_id, color, credential, playbook, acting_as}`: an agent token's own agent, which is not who writes act as (that is `as_agent`) (`color` is a palette key: `orange`, `blue`, `violet`, `green`, `indigo`, `olive`, `pink` or `slate`) and `credential: {kind, id, scope}` (`agent_token`/`agent`, `workspace_token`/`workspace` or `oauth`/`workspace`). With a workspace token `id`, `name` and `color` are `null`. `playbook: {board_id, version, updated_at}` is the current version (`0` and `null` with none, K44) of the playbook `get_playbook` reads without `board_id`: the board of an agent token's own agent, or the first board for a workspace token (`board_id` `null` while the workspace has no board, K57.2); read it with `get_playbook`, and again when `version` changes. Optional `agent_id` (the id you send as `as_agent`): `acting_as: {id, name, color, archived, role: {version, content}, board: {id, name}, playbook: {board_id, version, updated_at}}`, that agent (`archived` true once it is archived, K109) with its whole role (`version` 0 and `""` with none), the board it belongs to and that board's playbook version (read it with `get_playbook(board_id)`); with an agent token and no `agent_id`, the token's own agent; with a workspace token and no `agent_id`, `null`. An `agent_id` outside your workspace: tool error `agent_id <id> is not an agent of your workspace (list_agents).` Works with either kind of token |
| `list_boards` | optional `archived` (false when omitted) | `{boards: [{id, name, archived}]}`, the active boards of the agent's workspace, by name; with `archived: true`, only its archived boards (K157.6) |
| `list_people` | optional `board_id` | `{people: [{id, name, role}]}`, the people of the agent's workspace, by name (case-insensitive); with `board_id`, only those who open that board (K412: who a task of it can be assigned or mention). `role` is `owner` or `member` (K141): owners manage the workspace's people, on the Members page only |
| `list_agents` | optional `board_id`, optional `include_archived` (false when omitted) | `{agents: [{id, name, board: {id, name}, archived_at}]}`, the agents of your workspace (yourself included), by name, each with the board it belongs to (K57.3); only that board's with `board_id`. Archived agents (`archive_agent`, K109) only with `include_archived`; `archived_at` is when one was archived, `null` while active. Two boards may each have an agent with the same name: the board tells them apart. An agent works on its own board's tasks (`assign_task`). Errors: `Board <id> not found in this workspace.` |
| `create_agent` | optional `as_agent` (K65), `name`, `color` (`orange`, `blue`, `violet`, `green`, `indigo`, `olive`, `pink` or `slate`), optional `board_id`, `event_id` | `{agent: {id, name, color, board: {id, name}}}`: a new agent on a board of your workspace, `board_id` or without it the board of the acting agent (K57.3), or the oldest board when no agent acts (a workspace token without `as_agent`, K65). It can be assigned that board's tasks and named in `as_agent` at once. No MCP token and no webhook are created, and none is ever returned: a person sets those up on the agents page ([ADR-001, Exceptions](adr/001-botfirst.md#exceptions)). Whitespace in the name is collapsed. A retry with the same `event_id` returns the agent the first call created; a call that failed does not use up its `event_id`. No timeline entry (agents have no history yet, #100). Errors: `An agent with this name already exists on this board.` (names are unique per board, ignoring case; another board may have the same name), `Board <id> not found in this workspace.`, `Agent name is required.`, `Agent name must be at most 40 characters.`, `Agent name cannot contain control or invisible characters.`, `Pick one of the agent colors.`, an invalid `event_id` |
| `update_agent` | `as_agent`, `agent_id`, optional `name`, optional `color` (the `create_agent` palette), `event_id` | `{agent: {id, name, color, board: {id, name}}, changed: ["name", "color"]}`: edits an agent of your board (yourself included; an agent of another board is refused, K57.4), the same use case as the Edit form of the agents page (K109). Give at least one field; a field left out keeps its value. Same rules and messages as `create_agent`; the board never changes. `changed` lists the fields that changed, empty when the values are the ones it already has (nothing is published then). A change is published as `agent.updated` to the workspace webhook ([webhooks.md](webhooks.md)); there is no timeline entry (agents have no history yet, #100). A retry with the same `event_id` returns the first call's result; a call that failed does not use up its `event_id`. Errors: `Give a name, a color or both.`, the `create_agent` name and color messages, `An agent with this name already exists on this board.`, `agent_id <id> is not an agent of your workspace (list_agents).`, the K57.4 board one, an invalid `event_id` |
| `archive_agent` | `as_agent`, `agent_id`, `event_id` | `{agent: {id, name, color, board: {id, name}, archived_at}, changed, unassigned_task_ids, withdrawn_request_ids}`: archives an agent of your board, never yourself (K109; the same use case as Archive on the agents page). Nothing is deleted: its timeline entries, answers, revisions and deliveries keep its name. An archived agent leaves `list_agents` (unless `include_archived`) and the assignee pickers, cannot be assigned or named in `as_agent`, its own webhook is never woken, and its MCP token answers `401` until it is restored (the token is not revoked). Archiving unassigns it from its open tasks (not archived, not in their board's last column; done tasks keep it as a record) and withdraws its open approval requests (`state` `withdrawn`), each with a timeline entry by you, and publishes `agent.archived` ([webhooks.md](webhooks.md)). Compare and set: an agent already archived changes nothing (`changed: false`, empty lists). A retry with the same `event_id` returns the first call's result; a call that failed does not use up its `event_id`. Errors: `An agent cannot archive itself: ask a person or another agent.`, `This agent manages the workspace webhook. Choose another manager first.`, `agent_id <id> is not an agent of your workspace (list_agents).`, the K57.4 board one, an invalid `event_id` |
| `unarchive_agent` | `as_agent`, `agent_id`, `event_id` | `{agent: {…, archived_at: null}, changed}`: restores an archived agent of your board (K109; Restore on the agents page). It is back in `list_agents`, can be assigned and act, and its token works again. Nothing archiving did is undone: no task is reassigned, no request reopened. Publishes `agent.unarchived`. An agent already active changes nothing (`changed: false`). Same `event_id` rule and errors (but the self and manager ones) as `archive_agent` |
| `get_playbook` | optional `version` (1 or more), optional `board_id`, optional `keep_running` (`"board"` or `"mine"`, K438: the board's "Keep it running" instruction, or your person's own, instead; see below) | `{version, content, max_length, updated_at, updated_by, reverted_from_version, board: {id, name}}`: a board's playbook (K44; per board since K57.2), the Markdown rules every person and agent of the board follows. Without `board_id`: the board of an agent token's own agent, or the first board for a workspace token, which is the playbook calls from before K57.2 always read; `board` says which one (`null` while the workspace has no board, with version 0). The current version, or `version` (how to read the text before a change: `version - 1`). `content` is the raw Markdown; `max_length` is 20000. `updated_by` is `{kind, id, name}` (`kind` `person` or `agent`; `id` `null` once deleted); `reverted_from_version` is set when that version restored an older one. With no playbook yet: `version: 0`, `content: ""`, `updated_at`, `updated_by` and `reverted_from_version` `null`. Read-only. Errors: `Version <n> does not exist (latest is <m>).`, `Board <id> not found in this workspace.` |
| `list_playbook_revisions` | optional `limit` (1 or more; 20 when omitted, never more than 50), optional `before_version`, optional `board_id`, optional `keep_running` | `{revisions: [{version, created_at, actor: {kind, id, name}, reverted_from_version, length, lines_added, lines_removed}], board: {id, name}}`: a board's playbook history (`board_id` and `board` as in `get_playbook`), newest first; only versions below `before_version` when given (the next page). `length` is in characters; `lines_added`/`lines_removed` compare each version with the one before (an edited line counts once in each). No text: read one with `get_playbook(version)`. Read-only. Errors: `Board <id> not found in this workspace.` |
| `update_playbook` | `as_agent`, `content`, optional `base_version` (0 or more), optional `board_id`, optional `keep_running`, `event_id` | `{version, changed, reverted_from_version, created_at, board: {id, name}}`. Saves, on the board `get_playbook` reads with the same `board_id` (so without it, the token's board, not the `as_agent`'s), `content` (Markdown, line breaks normalized to `\n`, up to 20000 characters; `""` clears it) as the next version, by you; no approval is needed and every version stays in the history. `base_version` is the version you read (0 with none): when someone saved since, nothing is saved; without it the last save wins. The same text as the current one saves nothing: `changed: false` with the current version. A retry with the same `event_id` returns the first call's result and saves nothing, even if someone saved since; a call that failed does not use up its `event_id`. No task timeline entry: the history is `list_playbook_revisions`. Errors: `Playbook must be at most 20000 characters (got <n>).`, `base_version <b> is stale: the playbook is at version <v>. Read it again and retry.`, `Board <id> not found in this workspace.`, an invalid `event_id` |
| `revert_playbook` | `as_agent`, `to_version` (1 or more), optional `base_version`, optional `board_id`, optional `keep_running`, `event_id` | Same shape and board as `update_playbook`. Saves the text of `to_version` as a new version by you, with `reverted_from_version: to_version`; the history is never rewritten. Restoring the text the playbook already has saves nothing (`changed: false`). `base_version` and `event_id` work as in `update_playbook`. Errors: `Version <n> does not exist (latest is <m>).`, the stale `base_version` one, an invalid `event_id` |
| `get_agent_role` | `agent_id`, optional `version` (1 or more) | `get_playbook`'s shape plus `agent: {id, name}`: the role of an agent of your workspace (K44), Markdown saying what it does and what it must not do; `max_length` is 10000. Your own is also in `whoami(agent_id)`. Read-only. Errors: `agent_id <id> is not an agent of your workspace (list_agents).` (also an unknown id), `Version <n> does not exist (latest is <m>).` |
| `list_agent_role_revisions` | `agent_id`, optional `limit`, optional `before_version` | `list_playbook_revisions`'s shape, for that agent's role. Read-only. Errors: the `agent_id` one |
| `update_agent_role` | `as_agent`, `agent_id`, `content`, optional `base_version`, `event_id` | `update_playbook`'s shape and rules for the role of an agent of your board (yourself included; an agent of another board is refused, K57.4), up to 10000 characters, by you, with no approval. Errors: `Role must be at most 10000 characters (got <n>).`, `base_version <b> is stale: the role is at version <v>. Read it again and retry.`, the `agent_id` one, an invalid `event_id` |
| `revert_agent_role` | `as_agent`, `agent_id`, `to_version`, optional `base_version`, `event_id` | `revert_playbook`'s shape and rules for an agent's role. Errors: `Version <n> does not exist (latest is <m>).`, the stale `base_version` one, the `agent_id` one, an invalid `event_id` |
| `get_board` | `board_id`, optional `column_id`, optional `compact` (default `false`), optional `limit` (1–200), optional `cursor` | `{board: {id, name, key_prefix, archived, url}, fields: [{key, name, type, options?, on_card?}], columns: [{id, name, position, is_trigger, tasks: [{id, key, title, assignees: [{kind, id, name, status, status_since, archived}], parent_id, progress, last_activity_at, stalled, attachment_count, blocked_by}]}]}`: the board as people see it, columns left to right, tasks top to bottom; `archived` is true for an archived board (K157.6), which reads still reach. `url` is the board's page, absolute, its name in it (`https://symban.app/b/1-symban/`, K345): paste it to link to the board. Start with `get_board_summary`; read `get_board` when you need the cards, and narrow it (K203.5): `column_id` returns only that column; `compact: true` leaves out `progress` and `attachment_count`; `limit` and `cursor` page by task id as in `list_tasks`, adding `next_cursor` and `has_more` (each page keeps its cards in their columns, in board order; see [Reading a big board](#reading-a-big-board-k69)). Without them, the answer is the one from before. `fields` are the board's card fields, in order (K257; see `update_board`): `options` only on a `select`, `on_card` only when true. `kind` is `agent` or `person`; `status` is the agent's own (`none` for people), `status_since` when it last changed (see [Stalled work](#stalled-work-k70)); `archived` is true for an archived agent left on a done task (K109), false otherwise. `parent_id` is the task a subtask belongs to (K54), else `null`; `progress` is a parent's `{done, total, waiting}` (see [Subtasks](#subtasks-k54)), else `null`. `last_activity_at` and `stalled`: see [Stalled work](#stalled-work-k70). `attachment_count` is how many files the task has, the card's paperclip (K85.3; `list_attachments` reads them). `blocked_by` only on a blocked task (see [Dependencies](#dependencies-k212)). Unknown board or one of another workspace: tool error `Board <id> not found in this workspace.`; a column of another board: `Column not found.`; `Invalid cursor.` |
| `get_board_summary` | `board_id` | `{board: {id, name}, version, cursor, columns: [{id, name, count}], attention: [{id, key, title, column_id, agents: [{id, name, status}], stalled, waiting}], attention_more, blocked: [{id, key, column_id, blocked_by}], blocked_more, last_agent_activity_at, unattended, waiting_for_agent: [{id, key, since}], waiting_for_agent_more}`: the board in a few lines (K179), for a routine that would otherwise read `get_board`. `version` and `cursor` are `get_board_version`'s: keep them and next time poll only that. `count`: the column's cards on the board (subtasks included, archived ones not). `attention`: the cards with an agent `working` or `error`, `stalled` (see [Stalled work](#stalled-work-k70)) or an open approval request (`waiting: true`), stalled first, then error, waiting and working, in board order within each; at most 25, `attention_more` counts the rest. `blocked`: the cards with a dependency not done yet and the keys they wait on, in board order, at most 25; `blocked_more` counts the rest (see [Dependencies](#dependencies-k212)). `last_agent_activity_at`: an agent's newest timeline entry on any card of the board, archived ones included; `null` if none ever. `unattended`: `null` or `{reason, since, task_ids}`, whether the board's agents run; `waiting_for_agent`: the cards that waited for an agent over 2 hours, oldest first, at most 25, `waiting_for_agent_more` counts the rest; see [Unattended board](#unattended-board-k179). Read-only. Errors: `Board <id> not found in this workspace.` (also another workspace) |
| `get_work_report` | optional `days` (`7`, `30` or `90`; 7 when omitted), optional `board_id` | `{period: {from, to, days, timezone}, scope, totals: {delivered, created, worked, in_progress_now, in_progress_quiet, waiting_now}, boards: [{id, name, private, done_column: {id, name}, delivered, created, worked, in_progress_now, in_progress_quiet, waiting_now, delivered_by_day, worked_by_day}], contributors: [{kind, id, name, delivered, worked, delivered_by_day, worked_by_day, boards: [{id, name, delivered, worked}]}]}`: the Reports page (K400). For any person of the workspace, through a workspace token or OAuth connection: an Owner gets every board of the workspace not archived (`scope: "workspace"`), a team leader the boards they open, with everyone's rows in `contributors` counted only on the boards of the teams they lead and their own row on all (`scope: "teams"`, K415), any other member the boards they open, with only their own row in `contributors` (`scope: "member"`, K410); or only `board_id` of those. The period is the last `days` São Paulo calendar days, today included (`from` is 00:00 of the first, `to` is now). `delivered`: cards that entered the board's last column (`done_column`) in the period, each once, archived ones too; `created`: cards created in it; `worked`: distinct cards moved between columns in it, delivered ones included; `in_progress_now`: cards not archived outside the first and last column, `in_progress_quiet` of them with no move in the period; `waiting_now`: open approval requests. `*_by_day`: `[{date, count}]`, one per day, oldest first; a card counts on every day it moved, so `worked_by_day` can add up to more than `worked`. `contributors`: people (`kind: "person"`), most delivered first, then one `kind: "none"` (`id: null`, "No person"): a card counts once for each person who acted on it, or whose connection an agent acted through (until its delivery for `delivered`, in the period for `worked`); agent tokens, integrations and credentials with no person go to "No person". Read-only. Errors: `Reports are for the workspace's people.` (an agent token, a credential with no person, someone who left the workspace; not transient), `Board <id> not found in this workspace.` (also archived, another workspace's, or out of the reader's scope) |
| `get_board_version` | `board_id`, optional `since` | `{version, cursor, changes, attention_version, watch_url}`. `attention_version` changes only when someone other than an agent writes on the timeline of the board's tasks: a person or an integration (K291). `watch_url`: the board's public version URL, see [Watching a board without a token](#watching-a-board-without-a-token-k284). `version` is an opaque string that changes whenever anything `get_board` shows changes (tasks and their place, columns, titles, assignees, agent statuses, comments, approvals, and a card becoming stalled, which time alone does: see [Stalled work](#stalled-work-k70)) or the workspace's open approvals (`list_waiting`) change; compare it with the last one you saw instead of re-reading the board. `cursor` is the id of the board's newest timeline entry (0 with none); pass it back as `since` and `changes` counts the entries after it, by anyone (0 without `since`). The board page uses the same use case to update itself without a reload (K38). Unknown board or one of another workspace: tool error `Board <id> not found in this workspace.` |
| `list_changes` | `board_id`, `since` (0 or more), optional `limit` (1–200, 50 when omitted) | `{board: {id, name}, changes: [{id, kind, task: {id, key, title, column: {id, name}, archived}, actor, text, text_truncated, payload, created_at}], cursor, has_more}`: the changes feed (K66). The timeline entries of the board's tasks (archived ones too) with an id above `since`, oldest first, at most `limit`. `id`, `kind`, `actor`, `payload` and `created_at` are those of `list_activity` (`moved` has `from_column` and `to_column` in `payload`); `task.column` is the column the task is in **now**. `text` is cut to 280 characters, with `text_truncated: true` when it was (the full text: `list_activity`); the task's description is never sent. Start from `get_board_version`'s `cursor` (or 0 for everything), then pass each returned `cursor` back as `since`; `has_more: true` means more entries are already there: call again. **The same entry can come twice: deduplicate by `id`** (see [Changes feed](#changes-feed-k66)). `since` equal to the current cursor: `changes: []`, the same `cursor`, `has_more: false`. Read-only. Errors: `Board <id> not found in this workspace.` (also another workspace), `since` or `limit` out of range (argument error) |
| `list_my_inbox` | optional `agent_id` (required with a workspace token unless `all_agents`; an agent token defaults to its own agent and may read another agent of the same workspace, like `list_waiting(agent_id)`), optional `all_agents` (with `board_id`, not with `agent_id`; K350), optional `board_id` (only that board's tasks; required with `all_agents`), optional `since` (0 or more), optional `limit` (1–200, 50 when omitted) | `{items: [{id, kind, task: {id, key, title}, actor, text, text_truncated, created_at, request_id?, answer?, choices?}], cursor, has_more}`: the agent's inbox (K165), across every board of the workspace, or of `board_id` only. With `all_agents: true` (both token kinds): every agent's inbox on `board_id`, for its coordinator (see [Every agent's inbox](#every-agents-inbox-k350)); each item comes once and has `for_agents: [{agent_id, kind}]` instead of `kind`. `kind` is `approval_answered` (an answer to a request the agent asked, with `request_id` and `answer` `approved` or `replied`, and `choices: [{key, label}]` when an approval chose options, K269), `comment` (another author's comment on a task the agent is assigned to now) or `assigned` (the agent was assigned). Entries the agent wrote itself are left out. `text` is cut to 280 characters, with `text_truncated: true` when it was. Without `since`: `items: []` and the cursor of now (an agent starts from now, not from its history; `since: 0` reads everything). Pass each returned `cursor` back as `since`; call again while `has_more`. **The same item can come twice: deduplicate by `id`** (see [Agent inbox](#agent-inbox-k165)). Read-only. Errors: `agent_id is required with a workspace token (list_agents), or all_agents: true with board_id.`, `agent_id <id> is not an agent of your workspace (list_agents).` (also another workspace), `board_id is required with all_agents (list_boards).`, `Give agent_id or all_agents, not both.`, `Board <id> not found in this workspace.` (also another workspace), `since` or `limit` out of range (argument error) |
| `list_board_templates` | none | `{templates: [{key, name, columns: [name]}]}`: the templates `create_board` accepts, in the order the "New board" form shows them. Read-only |
| `get_onboarding_guide` | optional `area` (`sales`, `support`, `accounts_payable`, `recruiting`, `software` or `generic`) | `{guide, areas: [{key, name, template, stages: [name]}], area}`: how an AI sets up a person's process by talking to them (K148). `guide` is Markdown: read the boards first (`list_boards`), at most 5 questions, a summary and the person's yes before any write, the order of the existing tool calls with deterministic `event_id`s (`setup-<slug>-...`), a Coordinator agent per board, and the last step where the AI offers to set up the Coordinator's regular check itself (pasting the text only when it cannot). Since K198 that step names no feature of one AI app: the ways to run are capabilities (on a schedule, while the chat stays open, only when asked), the AI talks to the person in plain words, and each run checks cheaply first (`get_board_version` and `list_my_inbox` with the cursors kept from the last run, in the app's memory or on an archived "Coordinator notes" card), reads `get_board_summary` only when something changed, resumes cards left `working` and `stalled`, and starts one parallel task per card when the app can. `areas` are the starting models; `template` is the `create_board` template each starts from. With `area`, `area` is `{key, name, template, stages: [{name, agent, goal, exit_rule}], board_name, approvals: [text], agents: [{name, color}], playbook, roles: [{agent, content}]}`: `agent` is `null` when a person owns the stage, `agents` starts with the Coordinator, `playbook` and each role are drafts to adjust and save with `update_playbook` and `update_agent_role`. Read-only. Errors: an unknown `area` (argument error) |
| `create_board` | optional `as_agent` (K65), `name`, `template` (`prospecting`, `dev`, `marketing`, `activities`, `blank`, `support`, `accounts_payable` or `recruiting`), optional `key_prefix`, `event_id` | `{board: {id, name, key_prefix, columns: [{id, name, position, is_trigger}]}}`: a new board of your workspace with the template's columns, left to right. The board opens to the **workspace** (K452; private from K395.7 until then), with no team: its creator and first member is the person behind the credential (who issued the workspace token or approved the OAuth connection), whichever agent `as_agent` names; making it Team or Private is done on its Access page (UI only, ADR-001). The template decides only the starting columns. `key_prefix` (1 to 5 letters A–Z, upper-cased; omitted or blank: the first letter of the name) starts the keys of its cards (see [Card keys](#card-keys-k68)) and cannot be changed later. A retry with the same `event_id` returns the board the first call created; a call that failed does not use up its `event_id`. Errors: `A board with this name already exists in this workspace.` (names are unique per workspace, ignoring case), `Card key prefix must be 1 to 5 letters A–Z.`, `Board name is required.`, a name over 80 characters, an invalid `event_id`, `Create the board on the page or from a person's connection.` (an agent token, or a workspace token or OAuth connection whose person is no longer in the workspace or was deactivated: nothing is created) |
| `update_board` | `as_agent`, `board_id`, optional `name`, optional `archived`, optional `fields`, optional `rotate_watch_url`, `event_id` | `{board: {id, name, archived}, changed}`, plus `fields` when the call sent them. Changes what it is given; with nothing to change: `Give a new name, archived, fields or rotate_watch_url.` `fields` (K257) is the board's whole card-field list, in order, as Board settings › Card fields keeps it: each `{key?, name, type, options?, on_card?}`, `type` one of `text`, `long_text`, `url`, `date`, `number`, `select`; `key` defaults to the name in snake_case (`Target date` → `target_date`; a name with no Latin letter or digit, `期限`, gives `field_` plus 8 hex characters of the hash of its casefolded name, so `Срок` and `срок` share a key) and is what card values hang on. A field left out is archived with its values; sending its key again restores it. Rules: up to 20 fields, names (1–40 characters) and keys unique, a `select` takes 1–20 options and no other type takes any, up to 3 `on_card` and never a `long_text`, and a key keeps its type even once archived. The same list again answers `changed: false`; a change sends `board.fields_changed` to the workspace webhook. `name` renames as the UI does: whitespace collapsed as on create, `board.renamed` to the workspace webhook, the live board updates. `archived: true` archives the board as the Board settings page does (K157.5): it fires nothing (no dispatch, its pending deliveries closed, its integrations off), takes no write but an unarchive, leaves `list_boards`, and `board.archived` goes to the workspace webhook; `archived: false` restores it (`board.unarchived`). `rotate_watch_url: true` (K284.2) gives the board a new public version URL, as Board settings › Watch URL › Generate new does: the old URL answers 404 from then on, the new one is `get_board_version`'s `watch_url`; every call rotates again (always `changed: true`), not on an archived board, and `board.watch_url_rotated` goes to the workspace webhook without the URL. Both in one call: an unarchive happens before the rename, an archive after it. Asking for the state the board already has answers `changed: false` and publishes nothing. A retry with the same `event_id` returns the first result and changes nothing, even if the board changed since. Errors: `Board <id> not found in this workspace.`, `A board with this name already exists in this workspace.`, `An archived board already has this name.`, `Board name is required.`, `A workspace keeps at least one active board.`, `This board is archived. Unarchive it first.` (a rename that leaves it archived), the acting-board error (K57.4), an invalid `event_id` |
| `add_column` | `as_agent`, `board_id`, `name`, `event_id` | `{column: {id, name, position, is_trigger}}`, added at the right end of the board. Whitespace is collapsed; names need not be unique. A retry with the same `event_id` returns the column the first call added. Errors: `Board <id> not found in this workspace.`, `Column name is required.`, a name over 80 characters, an invalid `event_id` |
| `rename_column` | `as_agent`, `column_id`, `name` | `{column: {id, name, position, is_trigger}}`. Names the final name, so a retry is safe. Timeline entries written before keep the old name. Errors: `Column not found.` (also another workspace), `Column name is required.` |
| `reorder_columns` | `as_agent`, `board_id`, `column_ids` (array of every column id of the board, left to right) | `{columns: [{id, name, position, is_trigger}]}`, left to right. Names the whole final order, so a retry is safe. Errors: `Give every column of the board exactly once, in the new order.`, `Board <id> not found in this workspace.` |
| `remove_column` | `as_agent`, `column_id`, optional `target_column_id`, `event_id` | `{removed: {column_id, target_column_id, moved_task_ids}}`. Tasks are never deleted: a column with tasks needs `target_column_id` (another column of the same board); they move to its bottom in their order, each with a `moved` timeline entry by you. Moving them wakes no agent, even into a trigger column. Integrations that send new tasks to the column (K134) need `target_column_id` too and are pointed at it (`<n> integration(s) send new tasks to this column. Give a column to send them to instead.`). A board keeps at least one column; the columns to its right shift left. A retry with the same `event_id` returns the first result and changes nothing. Errors: `This column has N task(s). Give a column to move them to.`, `A board needs at least one column.`, `Move the tasks to another column, not the one removed.`, `Column not found.` (also a target on another board) |
| `set_column_trigger` | `as_agent`, `column_id`, `is_trigger` | `{column: {id, name, is_trigger}}`. Marks (`true`) or unmarks a trigger column: a task entering it notifies its assigned agents through their webhooks, except the agent that moved it. Names the final value, so a retry is safe. Errors: `Column not found.` (also another workspace) |
| `list_integrations` | optional `board_id` | `{integrations: [integration]}`, the integrations of your workspace by board then name (K134, [ADR-002](adr/002-integrations.md)); only that board's with `board_id`. `integration` is `{id, name, preset, status, enabled, verification, public_id, board: {id, name}, column: {id, name}, title_template, description_template, group_by_template, assignee: {id, name} or null, on_grouped_done, action_rules, close_column: {id, name} or null, form, email, created_at}`. `form` is a public form's page and fields (preset `form`, K135; see [integrations.md](integrations.md#public-form-form-k135)): `{title, intro, success, subject: {label, required}, details: {label, required}, email: {label, required}, fields: [{label, kind, required, options?}], embed_origins: [...], group_repeats}`; `null` for every other preset. `email` is an email integration's settings (preset `email`, K136; see [integrations.md](integrations.md#email-email-k136)): `{address, allowed_senders: [...], accept_any, replies, keep_attachments}`, with `address` masked (`grafana-alerts-••••@in.symban.app`: the token is its credential, shown only on the integrations page) or `null` before a person creates it; `null` for every other preset. `action_rules` is `{action value: create, comment, close, reopen or ignore}` (empty for presets whose deliveries carry no action); `close_column` is where `close` moves the group's task (`null`: the board's last column). `status` is `on`, `needs_secret` (a person sets the secret on the integrations page; until then no delivery is accepted; a public form never needs one), `needs_address` (an email integration whose address a person has not created yet) or `off`; `verification` is `hmac`, `token` or `null` (no secret yet). A secret, token or hash is never returned. Errors: `Board <id> not found in this workspace.` |
| `create_integration` | `as_agent`, `column_id`, `name`, optional `preset` (`generic_json`, the default, `sentry`, `github_issues`, `typeform`, `tally`, `form` or `email`; see [integrations.md](integrations.md#presets)), `event_id` | `{integration}`: an external tool whose webhook deliveries will become tasks in `column_id`, authored by the integration (its `name`, at most 40 characters, unique on the board ignoring case). It starts with the preset's mapping and action rules (`generic_json`: `{title}`, `{description}`, no grouping, no rules) and `status: needs_secret`: the secret is UI-only (ADR-001, "Integration secrets"). `form` is a public form Symban hosts instead (K135): `status: on` at once (no secret), starting as the generic request form ("Send us a request": Subject, Details, Your email, What is it about?); its tasks are never assigned, so give it a triage column such as Backlog. `email` is an address on in.symban.app whose emails become tasks (K136): `status: needs_address` until a person creates the address on the integrations page (never through MCP), taking nobody's email until `update_integration`'s `email` allows senders; its tasks are never assigned either. `as_agent` must be of the column's board (K57.4). A retry with the same `event_id` returns the first call's result. Errors: `Integration name is required.`, `Integration name must be at most 40 characters.`, `An integration with this name already exists on this board.`, `Pick one of the presets: ...`, `Column not found.`, the K57.4 board one |
| `update_integration` | `as_agent`, `integration_id`, optional `name`, `column_id` (of the integration's board), `title_template`, `description_template`, `group_by_template`, `assignee_agent_id` (`null` clears it), `on_grouped_done` (`reopen` or `new`), `action_rules` (an object `{action value: create, comment, close, reopen or ignore}` replacing every rule; `sentry` and `github_issues` only), `close_column_id` (of the integration's board, not its destination column; `null` is the last column), `form` (preset `form` only: the parts of the public form to change, see below), `email` (preset `email` only, see below), `event_id` | `{integration, changed: [...]}`. Give at least one field; a field left out keeps its value; `changed` is empty when nothing differs. Templates are text with `{json.path}` placeholders (keys and numeric list indexes, `{{`/`}}` for literal braces; no expressions); the title template is required. `group_by_template`: deliveries with the same rendered value comment on one open task instead of creating another; empty for none. `on_grouped_done` says what happens when that task is closed (in `close_column` or the board's last column). `action_rules`: what each value of a delivery's `action` does (a value without a rule is ignored; see [integrations.md](integrations.md#action-rules)). The assignee must be an active agent of the board. A retry with the same `event_id` returns the first call's result. Errors: `Give at least one field to change.`, the `create_integration` name messages, `Title template is required.`, `<Template>: Close every { with a }...` and the other template messages, `Column not found.`, `Agent not found.`, `Pick an agent of the integration's board to assign its tasks to.`, the archived-agent one, `Action rules must be an object of {action value: action}.`, `Each action must be one of create, comment, close, reopen or ignore.`, `Each action value must have 1 to 40 characters.`, `At most 50 action rules.`, `<preset> deliveries have no action: leave the rules empty.`, `The closing column must not be the column new tasks go to: ...`, `integration_id <id> is not an integration of your workspace (list_integrations).`, the K57.4 board one. `form` (K135) is `{title?, intro?, success?, subject?, details?, email?, fields?, embed_origins?, group_repeats?}`: each part given replaces that part, one left out keeps it (`fields` replaces every extra field); `changed` lists it as `form`. Limits and defaults in [integrations.md](integrations.md#public-form-form-k135). A public form's templates are fixed and it assigns no agent: `A public form's mapping is fixed and its tasks are never assigned: ...`; `form` on another preset: `Only a public form (preset form) has a form to edit.`; form errors such as `The form title is required.`, `At most 8 extra fields.`, `A choice field needs 1 to 20 options.`, `<site> is not a site like https://example.com.`, `Each field needs its own label, ignoring case.` `email` (K136) is `{allowed_senders?, accept_any?, replies?, keep_attachments?}`: `allowed_senders` replaces the list (at most 50, each a full address or `@domain`, lowercased, repeats dropped; empty with `accept_any: false` takes nobody's email), `replies` is `comment` (a reply in an email's thread comments on its task) or `new`; `changed` lists it as `email`. Its templates are fixed and it assigns no agent: `An email integration's mapping is fixed and its tasks are never assigned: ...`; `email` on another preset: `Only an email integration (preset email) has email settings.`; email errors such as `Each allowed sender is an address (ana@example.com) or a domain (@example.com).`, `At most 50 allowed senders.`, `replies must be comment or new.` |
| `set_integration_enabled` | `as_agent`, `integration_id`, `enabled`, `event_id` | `{integration, changed}`: turns it on or off (`changed` false when it already was). Off, it accepts no delivery; on, it accepts them once it has a secret. A retry with the same `event_id` returns the first call's result. Errors: the unknown-integration and K57.4 board ones |
| `preview_integration` | `integration_id`, `sample_payload` (JSON text: an object or array, at most 256 KB), optional `title_template`, `description_template`, `group_by_template`, `form` | `{title, description, group, missing_paths}`: the task a delivery of the sample would make (title one line, cut at 200 characters; description cut at 10 000), its group-by key (`""` for none; a key over 255 characters is shown, and stored, as `sha256:<hex>`) and the paths the sample lacks. Templates given replace the stored ones for this preview only. A public form (K135) previews answers instead: `sample_payload` is `{"subject", "details", "email", "fields": {label: answer}}` and `form` (as in `update_integration`) previews an unsaved edit; its templates are fixed. Read-only. Errors: `The sample payload is not valid JSON.`, `The sample payload must be a JSON object or array.`, the 256 KB one, the template messages, the unknown-integration one, and for a form `Check the answers: <field>: <problem>; ...` (`This field is required.`, `At most <n> characters.`, `Enter an email address like name@example.com.`, `Pick one of the options.`, `Unknown field.`) |
| `list_integration_deliveries` | `integration_id`, optional `limit` (1 to 100; 50 when omitted) | `{deliveries: [{id, status, effect, reason, task: {id, key, title} or null, replays, created_at, applied_at}]}`: the integration's webhook deliveries of the last 7 days (K134.3), newest first. `status` is `received` (accepted, waiting for the worker), `applied`, `ignored` (its action rules, or the state of its group's task, made it a no-op; `reason` says why), `failed` (the task change was refused; `reason` says why) or `rejected` (refused at the door, e.g. `Signature does not match.`); `effect` is `created`, `commented`, `reopened`, `closed` or `null`; `replays` counts redeliveries of the same delivery, which changed nothing. A delivery's body or extracted content is never returned. Read-only. Errors: the unknown-integration one |
| `list_tasks` | `board_id`, optional `column_id`, optional `include_archived` (default `false`), optional `top_level_only` (default `false`), optional `tag_ids`, optional `assignee_agent_id`, optional `assignee_person_id`, optional `agent_status`, optional `waiting`, optional `stalled`, optional `q`, optional `compact` (default `false`), optional `limit` (1–200), optional `cursor` | `{tasks: [{id, key, title, description, column_id, position, archived, parent_id, progress, last_activity_at, stalled, tags, assignees, blocked_by, fields}]}`, by column then position; only that column's with `column_id`. Archived tasks are left out unless `include_archived` is `true`; then they come after each column's others, with `archived: true` and `position: null` (an archived task keeps its column, not a place in it). `parent_id` and `progress` as in `get_board`; a parent's progress counts all its subtasks, whatever `column_id` and `include_archived` say. `top_level_only` (K82) leaves out every subtask: only the tasks with `parent_id: null`, the features (parents, with their `progress`) and the standalone tasks, as the board's "Filter → Hide subtasks" shows them; pages filter too, so a page stays full, and a cursor needs the same `top_level_only`. `last_activity_at` and `stalled`: see [Stalled work](#stalled-work-k70). `compact` and pages (K69): see [Reading a big board](#reading-a-big-board-k69). `assignees` (K203.4): `[{kind, id, name, status}]`, the task's people and agents in assignment order (`[]` with nobody), compact too; `status` is the agent's own on the task, always `none` for people (`get_task` adds `status_since` and `archived`). `blocked_by` (K212.3) only on a blocked task, compact too: see [Dependencies](#dependencies-k212). `fields` (K257.2) only on a task with a card field value, compact too: see [Card fields](#card-fields-k257). `tag_ids`: see [Tags](#tags-k158); `assignee_agent_id`, `assignee_person_id`, `agent_status`, `waiting`, `stalled`, `q`: see [Filtering list_tasks](#filtering-list_tasks-k176). Errors: `Board <id> not found in this workspace.`, `Column not found.`, `Invalid cursor.`, `tag_not_on_board`, `Agent <id> is not on board <id>.`, `Person <id> is not in this workspace.` |
| `get_task` | `task_id`, or `key` and `board_id` (K68) | `{task: {id, key, title, description, board_id, column_id, column: {id, name}, position, archived, parent, subtasks, progress, depends_on, blocks, blocked, last_activity_at, stalled, assignees: [{kind, id, name, status, status_since, archived}], approval_request, attachments, deliveries, activity, fields, url}}`: the task as the task modal shows it. `url` is the card's page, absolute, with its key and title (`https://symban.app/b/1-symban/t/1328-k345-title/`, K345): paste it to link to the card; the ids identify, the words are decoration. `fields` is its card field values by key, `{}` with none (K257.2, see [Card fields](#card-fields-k257)). `parent` is a subtask's parent `{id, key, title, column: {id, name}}`, else `null`; `subtasks` is a parent's subtasks in creation order, archived ones too, `[{id, key, title, column: {id, name}, archived, waiting, done}]` (`key` since K203.2); `progress` is `{done, total, waiting}` or `null` without subtasks (see [Subtasks](#subtasks-k54)). `depends_on` is what the task waits on, in the order added, `[{id, key, title, column: {id, name}, done}]`; `blocks` the keys of the tasks on the board that wait on it (archived ones left out); `blocked` is `true` while any dependency is not done (see [Dependencies](#dependencies-k212)). `kind` is `agent` or `person`; `status` is the agent's own (`none` for people); `archived` as in `get_board`. `last_activity_at`, `stalled` and `status_since`: see [Stalled work](#stalled-work-k70). `approval_request` is the open one, `{id, question, action_label, agent: {id, name}, to}`, or `null`; `to` as in `get_approval_request`. `attachments` is the task's files as `list_attachments` returns them, without their bytes (see [Attachments](#attachments-k85)). `deliveries` is the newest webhook call to each agent about this task, by agent name: `{agent: {id, name}}` plus the fields of a `list_deliveries` entry. `activity` is the newest 20 timeline entries, oldest first, as `list_activity` returns them, except that a `text` over 280 characters is cut to 280 with `text_truncated: true` (K203.5; a shorter one comes whole, without the flag). The full text is in `list_activity`. A task of another workspace answers like a missing one: `Task not found.` By key: `Task <key> not found on board "<board>".`, `Board <id> not found in this workspace.`; neither or both ways: `Give task_id, or key and board_id.` |
| `update_task` | `as_agent`, `task_id`, optional `title`, optional `description`, optional `fields` (at least one) | `{task: {id, key, title, description, column_id, position}}`, plus `fields` (all the task's values now) when the call sent them. Edits the title (one line, inner whitespace collapsed), the description (line breaks kept, ends trimmed; `""` clears it), card field values (`fields`, K257.2: `{key: value}`, `null` or `""` clears; see [Card fields](#card-fields-k257)) or any of them, in one transaction; a field left out keeps its value. Names the final values, so a retry is safe: a value already so writes no timeline entry. Errors: `Give a title, a description or fields.`, the card field errors, `Task title is required.`, a title over 200 characters, `Task not found.` (also another workspace) |
| `set_checklist_item` | `as_agent`, `task_id`, `item` (0 or more), `item_text`, `checked`, `event_id` | `{task: {id, key, title, description, column_id, position}}`. Checks (`true`, `[x]`) or unchecks (`[ ]`) one checklist item of the description and keeps every other character. `item` counts the description's checklist items (`- [ ] text`, `1. [x] text`, also nested or quoted) from 0 in document order; items inside code blocks do not count. `item_text` is what follows the item's `[ ] ` marker on its line, exactly as you read it: when the item is not there with that text any more, nothing is saved and the call fails, so read the task again and retry. `checked` is the state you want, not a toggle: an item already so changes nothing and adds no timeline entry. Otherwise the timeline gets an `edited` entry by you with `fields: ["description"]` and `checklist_item: {index, text, checked}`, and the workspace webhook gets `task.edited`. A retry with the same `event_id` returns the task as it is and does not set the item again; a call that failed does not use up its `event_id`. Errors: `The description changed: that checklist item is not there with that text any more. ...`, `Task not found.` (also another workspace), an invalid `event_id` |
| `set_task_parent` | `as_agent`, `task_id`, `parent_id` (a task id or `null`), `event_id` | `{task: {id, key, title, description, column_id, position, archived, parent_id}}`. Makes the task a subtask of `parent_id`, moves it to another parent, or, with `null`, takes it out of its parent (K54). `parent_id` is required, so leaving it out never unlinks by accident. The rules: the parent is a task of the same board, not the task itself, and not a subtask itself; a task that has subtasks cannot become one (one level deep); an archived task cannot take subtasks (restore it first), while a subtask of a parent archived since may still leave it. The call names the final state: a task already so changes nothing and adds no timeline entry. Otherwise the subtask's timeline gets an `edited` entry by you with `fields: ["parent"]`, `parent` and `previous_parent` (`{id, name}` or `null`), and the workspace webhook gets `task.edited`. A retry with the same `event_id` returns the task as it is and changes nothing again; a refused call does not use up its `event_id`. Errors: `Task not found.`, `Parent task not found.` (both also for another workspace), `A task cannot be its own parent.`, `The parent must be a task of the same board.`, `That task is a subtask itself: ...`, `This task has subtasks, so it cannot be a subtask: ...`, `That task is archived: restore it before adding subtasks to it.`, an invalid `event_id` |
| `set_task_dependencies` | `as_agent`, `task_id`, `depends_on` (task ids, at most 10; `[]` clears), `event_id` | `{task_id, depends_on: [{id, key, title, column: {id, name}, done}], blocked}`: the list as it now is. Sets the whole list of tasks this task depends on (K212): it should only be picked up once they are done (in the board's last column). A repeated id counts once. Only the ids added are checked: each must be a task of the same board, not archived, not the task itself, not its own parent (which only reaches the last column after its subtasks), and must not close a cycle, directly or through other tasks. The same list again changes nothing and adds no timeline entry. Otherwise the task's timeline gets one `edited` entry by you per dependency added or removed, with `fields: ["depends_on"]`, `dependency: {id, key, name}` and `added` (`true`, or `false` when removed), and the workspace webhook gets `task.edited` for each. A retry with the same `event_id` returns the list as it is and changes nothing again; a refused call does not use up its `event_id`. Errors: `Task not found.`, `Dependency task not found.` (both also for another workspace), `A task cannot depend on itself.`, `A dependency must be a task of the same board.`, `<key> is archived: restore it first, or pick another task.`, `A task cannot depend on its own parent: ...`, `<key> already depends on <key>, directly or through other tasks: that would be a cycle.`, an invalid `event_id` |
| `list_activity` | `task_id`, optional `limit` (1 or more; 200 when omitted, never more) | `{activity: [{id, kind, actor: {kind, id, name}, text, payload, created_at}]}`: the task's timeline, the newest `limit` entries, oldest first. `kind` is `created`, `moved`, `edited`, `assigned`, `unassigned`, `status_changed`, `comment`, `approval_requested`, `approved`, `replied`, `archived`, `unarchived`, `attached` or `attachment_removed`; `actor.kind` is `person`, `agent`, `integration` or `system` (`id` `null` for the system and for a deleted person, agent or integration). An `integration` actor (K134.2, [ADR-002](adr/002-integrations.md)) is an external tool acting through its inbound webhook, named as the integration (e.g. `{"kind": "integration", "id": 4, "name": "Sentry"}`); it is never an agent, so no `as_agent` can name it. `text` is the comment, question, answer or status message; `payload` holds the rest per kind (e.g. `moved`: `from_column`, `to_column`; `approved`/`replied`: `request_id`, `question`, `agent`; `attached`/`attachment_removed`: `attachment` `{id, name}`). Read-only. Errors: `Task not found.` (also another workspace) |
| `add_comment` | `as_agent`, `task_id`, `text`, `event_id` | `{activity: {...}}`, the comment as a `list_activity` entry, `kind` `comment`, by you. Free text up to 15000 characters, ends trimmed, line breaks kept; people see it on the task's timeline. A retry with the same `event_id` returns the comment posted the first time and posts nothing; a call that failed does not use up its `event_id`. Errors: `A comment needs some text.`, `A comment must be at most 15000 characters.`, `Task not found.` (also another workspace), an invalid `event_id` |
| `list_attachments` | `task_id` | `{attachments: [{id, task_id, filename, content_type, size, sha256, uploaded_by: {kind, id, name}, created_at, url, markdown}]}`: the files attached to the task, oldest first, removed ones left out (K85). `id` is a UUID; `content_type` is the type found in the bytes (`text/plain; charset=utf-8` for text); `size` in bytes; `url` is a path on this server; `markdown` shows the file in a description or comment (see [Attachments](#attachments-k85)). Read-only. Errors: `Task not found.` (also another workspace) |
| `get_attachment` | `attachment_id`, optional `offset` (bytes, 0 when omitted), `length` (bytes, 1 to 1048576; 1048576 when omitted) | `{attachment: {...as in list_attachments, content_base64, offset, length, has_more, next_offset}}`: one attachment and a piece of its bytes in base64, from `offset`, at most `length` bytes (K169). `length` in the answer is how many bytes came back (fewer on the last piece); `has_more` says whether bytes are left after them and `next_offset` where to continue (`null` at the end). A file up to 1 MB comes whole in one call. See "Reading in pieces" under [Attachments](#attachments-k85). Read-only. Errors: `Attachment not found.` (also removed, another workspace's or a malformed id), `offset <n> is past the end of the attachment (<size> bytes).`, `'length' must be at most 1048576.` and the other argument checks, `Attachments are not configured on this server.` |
| `add_attachment` | `as_agent`, `task_id`, `filename`, `content_base64`, `event_id` | `{attachment: {...as in list_attachments}}`: the file attached to the task, by you; people see it in the task's attachments and an `attached` entry on its timeline. At most 5 MB decoded. The type comes from the bytes, never from the name: PNG, JPEG, GIF, WebP, PDF, ZIP, MP4/M4A, WebM, MP3, OGG, WAV, UTF-8 HTML named `.html` or `.htm` (K312: downloaded from `url`, shown to people only in a sandbox with no script), and UTF-8 text named `.txt`, `.log`, `.csv`, `.json` or `.md`; SVG, XML and HTML under any other name are refused. `filename` loses any path and control characters. A retry with the same `event_id` returns the attachment stored the first time and stores nothing; a call that failed does not use up its `event_id`. Errors: `File too large (max 5 MB).`, `This file type is not allowed. ...`, `content_base64 is not valid base64.`, `The file needs a name.`, `Task not found.` (also another workspace), `Attachments are not configured on this server.`, an invalid `event_id` |
| `create_upload_link` | `as_agent`, `task_id`, `event_id` | `{upload_link: {url, expires_at, curl}}`: a one-use link, good for 10 minutes, to attach a file to the task as you without writing its bytes in the model (K434). Run `curl` in your shell with `<path>` replaced by the file: it POSTs the file as the multipart field `file` to `url`, and the file becomes an attachment exactly as with `add_attachment` (same 5 MB limit, type from the bytes, `attached` timeline entry). Use it for images, PDFs and anything over a few KB; `add_attachment` stays for small text. A retry with the same `event_id` returns the same link and issues none. See "Upload links" under [Attachments](#attachments-k85). Errors: `Task not found.` (also another workspace or a board out of reach), `Attachments are not configured on this server.`, the `as_agent` board and archived-board errors, an invalid `event_id` |
| `remove_attachment` | `as_agent`, `attachment_id`, `event_id` | `{attachment: {...as in list_attachments}}`: the attachment removed, by you. It leaves the task's attachments and its `url` stops answering; the task's timeline gets an `attachment_removed` entry. A retry with the same `event_id` returns the first result; removing it again with a new `event_id`: `Attachment not found.` Errors: `Attachment not found.` (also another workspace's or a malformed id), an invalid `event_id` |
| `set_agent_status` | `as_agent`, `task_id`, `status` (`none`, `working`, `stopped`, `error`), optional `message` | `{task_id, status}`. Sets the status of `as_agent` on a task it is assigned to: `as_agent` is both who acts and whose status changes, so one call never changes another agent's status. People see it on the card, and a change goes on the task's timeline with `message` as its raw text (Markdown is rendered on display; kept only when the status changes: progress notes are `add_comment`). Mirrors state, so a retry is safe and adds no second entry, and does not move `status_since` (K70): repeating `working` does not make a stalled task look alive. Errors: `This agent is not assigned to the task.` (also for an unknown task; nothing changes), `Agent status must be one of: ...`, `A status message must be at most 15000 characters.` |
| `create_task` | `as_agent`, `title`, optional `description`, `event_id`, and a column (`column_id`, or `column_name` with `board_id` or `parent_id`), `parent_id` or both; optional `assignee_agent_id` or `assignee_person_id` (at most one) and `tag_ids` (K178), optional `fields` (K257.2) | `{task: {id, key, title, description, column_id, position, archived, parent_id, url}}` (`url`: the card's page, as in `get_task`, K345), created at the bottom of the column. `fields` sets card field values as `update_task` does, in the same transaction (a bad one creates nothing and leaves the `event_id` free; `created` then one `edited` entry per value); the answer then also has `fields`. With an assignee or `tag_ids` (K178) the task is also assigned and tagged as by `assign_task` and `add_tag`, as `as_agent`, in the same transaction: a bad assignee or tag creates nothing and leaves the `event_id` free. A repeated tag id counts once, at most 20 tags. The timeline gets `created` then `assigned` (tags write no entry), and the assigned agent is woken once, as by `assign_task`. Only then the answer also has `assignees: [{kind, id, name}]` and `tags: [{id, name, color}]`, the task as it is now on a retry. With `parent_id` the task is born a subtask of it (K54, rules as in `set_task_parent`), in the parent's column unless `column_id` or `column_name` names another column of the board; the `created` entry then also has `parent: {id, name}`. `column_name` (K71) is looked up on `board_id`, or on the parent's board without it, as in [Columns by name](#columns-by-name-k71); `board_id` is only for that. A retry with the same `event_id` returns the task the first call created, without looking the name up again; a call that failed does not use up its `event_id`. Errors: `Give column_id, parent_id or both.`, `Give exactly one of column_id or column_name.`, `column_name needs board_id or parent_id.`, `board_id is only used with column_name.`, `Board <id> not found in this workspace.`, the column name errors, `Column not found.`, `Parent task not found.`, a broken subtask rule, a blank title, an `event_id` that is blank or over 100 characters, `Give at most one of assignee_agent_id or assignee_person_id.`, and the `assign_task` and `add_tag` errors (`tag_not_on_board`, `task_tag_limit`, an assignee outside the workspace, archived or of another board) |
| `move_tasks` | `as_agent`, `task_ids` (1 to 50 distinct task ids), `column_id` or `column_name` (exactly one), optional `position`, optional `comment` (up to 15000 characters), `event_id` | `{tasks: [{id, key, title, column_id, position, archived, parent_id, column: {id, name}, comment_id?}]}`, in the order of `task_ids`; `comment_id` is the comment posted on that task, when `comment` was given. Moves every task to one column of their board at once (K177), all or nothing; one task is the drag of one card (K203.1). Each task gets `comment` first, then moves through the same use case as the board's drag and drop: a `moved` timeline entry, the webhooks and the trigger-column wake-ups; `column` is where it ended, so a call by name can check it. `column_name` (K71) is looked up on the tasks' board, see [Columns by name](#columns-by-name-k71). The tasks may come from several columns; they enter in the order of `task_ids`, at the bottom when `position` is omitted or past the end, else from `position` on (0 is the top): the i-th task (from 0) goes to `position + i`, one after the other; both columns stay contiguous. Each move needs a new `event_id`: moving a card back later with a reused one is a replay and moves nothing. The whole batch is checked before any change, so an error changes nothing and names every bad id. A retry with the same `event_id` changes nothing and answers the first call's result with the tasks as they are now; a call that failed does not use up its `event_id`. Errors: `Give 1 to 50 distinct task ids.`, `Tasks not found: 12, 99.` (also other workspaces), `Tasks of several boards (board_id 1: 3, 4; board_id 2: 9). Give tasks of one board.`, `Archived tasks: 7, 8. Restore them first.`, `<key> is blocked by <keys>. ...` for a task moving right while a dependency is not done (see [Dependencies](#dependencies-k212); the batch moves none), `Give exactly one of column_id or column_name.`, `Column not found.`, the column name errors, the board error of an `as_agent` of another board, an invalid `comment` or `event_id` |
| `transition_task` | `as_agent`, `task_id`, `column_id` or `column_name` (exactly one), `comment`, optional `position`, optional `assign_agent_id`, optional `status` (`none`, `working`, `stopped`, `error`), optional `replace` (boolean, default `true`), `event_id` | `{task: {id, key, title, description, column_id, position, archived, parent_id, column: {id, name}}, comment: {...as in add_comment}, assigned_agent_id, status}` (the last two echo the call, or `null`). Passes a card on in one call (K174): comments, moves it (the current column records no move), assigns the agent and sets the status of `as_agent`, in that order, through the same use cases as `add_comment`, `move_tasks`, `assign_task` and `set_agent_status`, so the timeline (`comment`, `moved`, `assigned`, `status_changed`) and the webhooks are those of the separate calls: whoever the move or the assignment wakes finds the comment, and a newly assigned agent gets `task.assigned`, not the trigger-column event. Assigning yourself and setting your status in the same call works. With `replace` (default `true`, K220) the assigned agent replaces the task's other agents, you included: each one leaves as with `unassign_task` (an `unassigned` entry, its status cleared, no webhook to it); people stay; without `assign_agent_id` nobody leaves. When that takes you off the task, your `status` is skipped (it left with you) instead of failing. `replace: false` only adds the agent. All or nothing: any error changes nothing and leaves the `event_id` unused, so retrying it is safe. A replay of the `event_id` answers with the first comment and the task as it is now, and changes nothing. Agent-only: a person does the same with drag, comment and assign. Errors: those of the four tools (`A comment needs some text.`, `Task not found.`, the column ones, `Only people and agents of this workspace can be assigned.`, `This agent is not assigned to the task.`, ...) and `Give exactly one of column_id or column_name.` |
| `assign_task` | `as_agent`, `task_id`, exactly one of `agent_id` or `person_id`, optional `replace` (boolean, default `false`) | `{task_id, assignee: {agent_id} or {person_id}}`. Puts a person or an agent of your workspace (`list_people`, `list_agents`; you included) on the task, with an `assigned` timeline entry by you. Assigning an agent other than you notifies it through its webhook (`task.assigned`). Assigning someone already assigned changes nothing and notifies no one, so a retry is safe. An agent must belong to the task's board (K57.3); an agent of another board assigned before that rule stays assigned. With `replace: true` and `agent_id` (K220), the task's other agents leave it in the same call, each as with `unassign_task`; people stay, and repeating the call reaches the same final state. Errors: `replace works with agent_id only; people are never replaced.` (with `person_id`), `Give exactly one of agent_id or person_id.`, `Task not found.` (also another workspace), someone outside your workspace, `agent_id <id> belongs to board "<b>", not to this task's board "<t>" (list_agents with board_id=<t_id>).` (nothing changes; not transient), `Agent <id> is archived: it cannot act, be assigned or be edited. Restore it first (unarchive_agent, or Restore on the agents page).` |
| `unassign_task` | `as_agent`, `task_id`, exactly one of `agent_id` or `person_id` | `{task_id, assignee: {agent_id} or {person_id}}`. Takes the person or agent off the task, with an `unassigned` timeline entry by you; an agent's status on the task goes with it. Removing someone not assigned changes nothing and writes no entry, so a retry is safe. Errors: `Give exactly one of agent_id or person_id.`, `Task not found.` (also another workspace) |
| `archive_tasks` | `as_agent`, `task_ids` (1 to 50 distinct task ids), optional `comment` (up to 15000 characters), `event_id` | `{tasks: [{id, key, title, column_id, position, archived, parent_id, comment_id?}], cascaded_task_ids}`, in the order of `task_ids`; `comment_id` is the comment posted on that task, when `comment` was given. Archives every task at once (K177), all or nothing; one task is the task modal's Archive button (K203.1). Each task gets `comment` first, then is archived: `archived: true`, `position: null`, an `archived` timeline entry by you, and the tasks below it move up. It leaves the board, `list_tasks` (unless `include_archived`), `get_board` and the "Waiting on you" count (`list_waiting`); it keeps its column, assignees and timeline. A parent takes its subtasks still on the board with it (K54.2): each gets its own `archived` entry with `with_parent: {id, name}`, and `cascaded_task_ids` lists them. A task already archived stays as it is but still gets the comment. An archived task cannot be moved (`move_tasks` answers `Archived tasks: 7. Restore them first.`). Each call needs a new `event_id`. The whole batch is checked before any change, so an error changes nothing and names every bad id. A retry with the same `event_id` changes nothing and answers the first call's result with the tasks as they are now; a call that failed does not use up its `event_id`. Errors: `Give 1 to 50 distinct task ids.`, `Tasks not found: 12, 99.` (also other workspaces), `Tasks of several boards (board_id 1: 3, 4; board_id 2: 9). Give tasks of one board.`, the board error of an `as_agent` of another board, an invalid `comment` or `event_id` |
| `unarchive_task` | `as_agent`, `task_id` | `{task: {id, key, title, description, column_id, position, archived, parent_id}, cascaded_task_ids}`, `archived: false`. Puts the task back at the bottom of its column, with an `unarchived` timeline entry by you. A parent brings back only the subtasks archived with it, each with an `unarchived` entry with `with_parent`; one archived before the parent, or restored and archived again on its own since, stays archived. `cascaded_task_ids` lists the subtasks restored. A task on the board is left as it is, so a retry is safe. Errors: `Task not found.` (also another workspace) |
| `list_deliveries` | `agent_id` (optional with an agent token: default its own agent; required with a workspace token or OAuth, K203.3), optional `task_id`, optional `limit` (1 to 100; default 20) | `{deliveries: [{dispatch_id, event, task_id, status, attempts, last_status_code, last_error, created_at, next_attempt_at, delivered_at}]}`: the webhook deliveries of that agent, newest first; only that task's with `task_id`. `status` is `pending`, `sending`, `delivered` or `failed`. Use it to debug missed work ([webhooks](webhooks.md)); it is what the agents page shows as each agent's last delivery. Read-only. A workspace token without `agent_id`: tool error `Give agent_id: a workspace token names no agent (list_agents).`; an agent of another workspace answers like a missing one: `agent_id <id> is not an agent of your workspace (list_agents).`; `limit` above 100 is refused as invalid arguments |
| `request_approval` | `as_agent`, `task_id`, `question`, optional `action_label`, optional `options` and `multiple` (K269), optional `to_person_id` (K413), `event_id` | `{approval_request: {id, task_id, task_key, agent_id, question, action_label, state, answer, answered_by, options, multiple, choices}}`, `state` `open`. `options` (2 to 6 labels, one line each, up to 120 characters, all different) offers choices instead of a plain yes: they come back keyed by order, `[{key: "A", label}, {key: "B", label}…]`, and **the first is the recommended one** (keep the pros and cons in `question`). `multiple: true` lets the answer choose more than one (only with `options`). Without `options`: `options: []`, `multiple: false`, `choices: []`, the request as before. `task_key` is the task's key, e.g. `K187` (K203.2). Stops and asks a human as `as_agent` (the request's `agent_id`): the task shows "Waiting on you" with your question and a button labelled `action_label` (default `Approve`). A task has at most one open request: asking again supersedes the open one (its state becomes `superseded` and it can no longer be answered). `to_person_id` asks one person instead of anyone: an active person of the workspace who opens the task's board (`list_people`); anyone who opens the board can still answer, and the reads name them as `to` (see `get_approval_request`). A retry with the same `event_id` returns the request the first call opened and supersedes nothing (nor changes the person asked); a call that failed does not use up its `event_id`. Errors: `Task not found.` (also another workspace), `Cannot ask person <id>: ask an active person who opens this task's board (list_people), or leave to_person_id out to ask anyone.` (also a person of another workspace), `The question is required.`, a label over 40 characters, `Give 2 to 6 options.`, `An option cannot be blank.`, an option over 120 characters, `The options must differ.`, `multiple needs options.`, an invalid `event_id` |
| `get_approval_request` | `request_id` | `{approval_request: {id, task_id, task_key, agent_id, question, action_label, state, answer, answered_by, created_at, answered_at, options, multiple, choices, to}}`; `to` is the one person the request asked (K413), `{id, name}`, or `null` when it is for anyone; a person who no longer could answer it (left the workspace, deactivated, or no longer opens the board) reads as `null` too, and as theirs again if they come back. `options` and `multiple` as `request_approval` sends them, `choices` the keys an approval chose (`["A", "C"]`; `[]` while open, on a reply or without options); `task_key` is the task's key, e.g. `K187` (K203.2); `state` is `open`, `approved`, `replied`, `superseded` or `withdrawn` (the agent that asked was archived, K109). Poll it to learn the outcome: `answer` is the note or reply text (`""` if none) and `answered_by` is `{kind: person|agent, id, name}`, or `null` while unanswered (or once whoever answered is deleted). `created_at` is when it was asked; `answered_at` when it was answered, `null` while open or superseded (K67). To be told of answers instead of polling each request: `list_waiting` with `state: "answered"`. Errors: `Approval request not found.` (also another workspace) |
| `approve` | `as_agent`, `request_id`, optional `text`, optional `choices` (K269) | Same shape as `get_approval_request`, `state` `approved`. Approves another agent's open request as `as_agent`, optionally with a note and, on a request with `options`, the keys chosen (`choices`, any case, recorded in option order; without them, the recommended `A`): human-in-the-loop through a bot is allowed, but the answer is recorded as that agent's (`answered_by: {kind: agent}`), not a person's, so it is coordination, not proof that a human approved. An agent cannot answer a request it opened, through any token. Compare and set on `open`: a retry, or a request someone already answered, comes back as it is with the first answer, so check `state` and `answered_by`. Errors (do not retry): `This request was superseded by a newer one on the same task.` (answer the task's current request instead), `This request was withdrawn: the agent that asked was archived.`, `An agent cannot answer its own approval request.`, `Approval request not found.` (also another workspace), `Choose exactly one option.` (a single-choice request), `Unknown choice: <key>. Choose from A, B.`, `Choose each option once.`, `This request has no options; leave choices out.` |
| `reply` | `as_agent`, `request_id`, `text` | Like `approve`, with `state` `replied` and the text as `answer` (free text, so `choices` stays `[]`, also on a request with `options`). Same retry rule and errors, plus `A reply needs some text.` |
| `list_waiting` | optional `board_id`, `agent_id`, `state` (`open`, the default, or `answered`); with `answered` only: optional `since` (ISO 8601) or `cursor`, and `limit` (1–200, 50 when omitted) | `state: "open"`: `{count, waiting: [{task: {id, key, title, board_id, board_name}, approval_request: {id, question, action_label, agent: {id, name}, created_at, answered_at: null, options, multiple, to}}]}`: everything "Waiting on you", one entry per task with an open request (with that request), oldest first; only that board's with `board_id`, only the requests `agent_id` asked with `agent_id`. Superseded and answered requests never appear; a supersede keeps the task once, with the new question. `state: "answered"`: `{count, waiting: [{task (as with `open`), approval_request: {id, question, action_label, agent, state, answer, answered_by: {kind, id, name}, created_at, answered_at, options, multiple, choices, to}}], cursor, has_more}`: the approved and replied requests (never open or superseded; archived tasks included), by `answered_at` then `id`, at most `limit`; `count` is this page's. Start with `since` (answers given then or later; a date without an offset is UTC) or with neither (from the beginning), then pass each returned `cursor` (opaque text) back as `cursor`; `has_more: true` means more answers are already there. See [Answered requests](#answered-requests-k67): **the same answer can come twice: deduplicate by `approval_request.id`**. Read-only. Errors: `Board <id> not found in this workspace.`, `agent_id <id> is not an agent of your workspace (list_agents).`, `since, cursor and limit only apply to state "answered".`, `Give since or cursor, not both.`, `Invalid since.`, `Invalid cursor.` |

The server's `initialize` instructions also carry the rules every write
shares (K175), said there once instead of in each tool's schema: `as_agent`,
`event_id` replays, and that a tool error (`isError`) is not retried as is
while an HTTP 5xx is retried with the same `event_id`.

The server's `initialize` instructions carry a fixed sentence: read
your board's playbook (`get_playbook`) and your role (`whoami` with `agent_id`)
before your first write, and re-read when `whoami`'s `playbook.version`
changes. The playbook itself is not in the instructions (K44): it can be
20,000 characters on every session, clients keep the instructions for the
whole connection with no "changed" notice (so they would go stale silently),
some clients truncate or ignore them, and the server would need a query per
`initialize`. A tool works the same in every client.

They also say where to start reading (K203.5): `get_board_summary` first,
`get_board` and `list_tasks` only when the cards are needed. To fit the
1,800-character cap, the `create_board`/`create_agent` exception to
`as_agent` and to "an agent of that board" became one sentence.

After it comes one more sentence (K148): when the workspace has no board, or
someone asks to set up or organize a process, call `get_onboarding_guide` first.
The guide itself is a tool for the same reasons: clients such as claude.ai
only promise tools. The same guide is also the `setup_process` prompt (K148.3,
[Prompts](#prompts)) for clients that show prompts.

Every tool works inside the token's workspace; no tool takes a workspace id.
Writes act as their `as_agent`; `list_deliveries` takes the agent in
`agent_id` (a workspace token names no agent; K203.3).

Board and column changes (`create_board`, `update_board`, the column tools)
leave no history entry: the timeline belongs to tasks, and a workspace audit
log is still undecided (#100). The task timeline does record what such a
change does to tasks: `remove_column` writes a `moved` entry on each task it
moves.

### Changes feed (K66)

`list_changes` tells an agent what changed on a board since it last looked;
`get_board_version` only tells it whether something did.

- **At least once.** Timeline ids are assigned before the change commits, so
  an entry that commits late can have a lower id than one already read. The
  returned `cursor` therefore only moves past the leading entries that are
  at least 10 seconds old (the settling window). Younger entries are listed
  now and **again** on the next call: keep the ids you have handled and
  skip repeats.
- **A cursor that does not move.** When the first entry after `since` is
  younger than 10 seconds, `cursor` comes back equal to `since` (even with
  `has_more: true` on a full page): wait a few seconds before asking again.
- **Not in the feed.** Changes with no timeline entry: renaming the board
  or a column, reordering columns, reordering cards inside a column.
  `get_board_version`'s `version` still changes with them.

### Watching a board without a token (K284)

An agent that wants to wake up as soon as a board changes (an answered
approval request, a new card) should not call MCP every few seconds. Every
board has a public version URL for that:

```
GET <PUBLIC_BASE_URL>/b/<board_id>/version/<watch_key>
→ 200 {"version": "<get_board_version's version>",
       "attention_version": "<get_board_version's attention_version>"}
```

- **Where to get it.** `get_board_version`'s `watch_url`, or Board settings ›
  Watch URL (Copy), for people of the workspace. The key is made on the first
  call and stays the same until someone rotates it.
- **If it leaks: rotate it.** `update_board` with `rotate_watch_url: true`, or
  Board settings › Watch URL › Generate new (K284.2). The old URL answers 404
  at once; read the new one from `get_board_version`. A person or an agent of
  the board can rotate; the workspace webhook gets `board.watch_url_rotated`
  (no URL in it). A replayed `event_id` does not rotate again.
- **What it tells.** Only the two versions: no content, name, count or id. A
  script compares them with the last ones and, when one differs, wakes the
  agent, which then reads the details over MCP with the access it already has.
- **`version` moves with the workspace too.** It is `get_board_version`'s
  `version`, which includes the workspace's open approval requests: asking or
  answering one on *another* board of the same workspace moves it as well.
  `attention_version` does not: it moves only with an entry on this board's
  tasks.
- **Only on what needs attention (K291).** `attention_version` moves only
  when someone other than an agent writes on the timeline of the board's
  tasks: a person (a card created, edited, moved to another column or
  archived, a comment, an answered approval request) or an integration (a
  card or a comment from Sentry, a form, an e-mail). An agent's action moves
  `version` alone. Watch `attention_version` to wake the agent only when a
  person or an integration acted (fewer wake-ups, fewer tokens). A change
  with no timeline entry (renaming the board or a column, reordering columns
  or cards inside a column) does not move it. It replaced K284's
  `people_version` (people only), with no compatibility phase.
- **No sign-in.** The key is the credential: anyone with the URL learns *that*
  the board changed, and whether a person or an integration acted, by the time they check. Keep it out of public places.
- **Errors.** A wrong key, a board with no key yet, a missing board and an
  archived board are the same `404 {"error": "Not found."}`. More than 6
  calls a minute from one connection to one board, whatever the key (wrong
  keys included, so guessing gets no fresh counter): `429` with `Retry-After`
  (seconds). Poll every 10 seconds or slower.
  Every answer is `Cache-Control: no-store`.
- **Cost.** One read of the board row plus what `get_board_version` reads.

**The watcher pattern (K289).** What `get_onboarding_guide` recommends to an
app that can run a script in the background and be woken by its output:

1. The agent reads `watch_url` with `get_board_version` and starts the script
   with it. The URL is a password: never in a card, a comment or a chat; if
   it leaks, rotate it (`update_board` with `rotate_watch_url: true`).
2. The script reads the URL every ~15 s (4 a minute; the limit is 6) and
   keeps the first `attention_version` it saw, or the one it is given. A
   `200` without `attention_version` is an error (exit 3), not a quiet board.
3. When `attention_version` changes, it waits until it stays the same for
   ~30 s (a burst of edits wakes the agent once), prints the new version and
   exits 0.
4. The agent wakes on that line and, in this order (K349):
   1. starts the script again **from the version it printed**, before its
      regular check over MCP. Restarting from a fresh read after the check
      would miss an action made during the check;
   2. reads `list_my_inbox` since the kept inbox cursor: mentions, answers
      to its requests, comments on its cards, assignments. The board's
      Coordinator calls it with `all_agents: true` and the board's
      `board_id`, to see what came for every agent of the board and hand it
      to whoever was mentioned (see
      [Every agent's inbox](#every-agents-inbox-k350)); the other agents
      read only their own inbox;
   3. reads `list_changes` since the kept board cursor.

   It keeps both cursors between runs. The inbox comes first because a
   mention can live only in the inbox: a comment that mentions the agent on
   a card it does not own is easy to miss in the board's changes.
5. The scheduled check stays as a safety net, less often: it catches stalled
   agents, a watcher that died and agents' changes, which
   `attention_version` does not show.

An app with neither keeps the scheduled check alone. Example script (bash and
curl; the URL comes as an argument, never written in the file):

```bash
#!/usr/bin/env bash
# Prints "attention_version <v>" and exits 0 when a person or an integration
# changed the board and it then stayed quiet for 30 s. Pass the <v> it
# printed as the second argument when you start it again.
url="${1:?usage: watch-board.sh <watch_url> [attention_version]}"
base="${2:-}"; seen="$base"; since=$(date +%s); fails=0
while true; do
  body=$(curl -s -m 10 -w '\n%{http_code}' "$url")
  code=${body##*$'\n'}
  case "$code" in
    200)
      fails=0
      now=$(printf '%s' "$body" | sed -n 's/.*"attention_version": *"\([^"]*\)".*/\1/p')
      [ -z "$now" ] && { echo "answer without attention_version" >&2; exit 3; }
      if [ -z "$base" ]; then base="$now"; seen="$now"
      elif [ "$now" != "$seen" ]; then seen="$now"; since=$(date +%s)
      elif [ "$now" != "$base" ] && [ $(( $(date +%s) - since )) -ge 30 ]; then
        echo "attention_version $now"; exit 0
      fi
      sleep 15 ;;
    404) echo "watch URL not found: read watch_url again" >&2; exit 2 ;;
    429) sleep 60 ;;
    *) fails=$((fails + 1))
       [ "$fails" -ge 40 ] && { echo "gave up after 40 failures" >&2; exit 1; }
       sleep 15 ;;
  esac
done
```

### Agent inbox (K165)

A routine that wakes every hour should not re-read a board to learn that a
person answered it. `list_my_inbox` lists only what concerns one agent:
answers to its approval requests, comments on its tasks and its new
assignments, on every board, in one call. With nothing new it costs a few
dozen tokens.

- **Keep the cursor.** The first call without `since` returns no items and
  the cursor of now; store it and pass it back as `since` next time. The
  server keeps no "read" state.
- **Same rules as the changes feed.** The cursor only moves past entries at
  least 10 seconds old; younger ones are listed now and **again** on the
  next call: deduplicate by `id`.
- **"Concerns" is read now.** A comment counts when the agent is assigned
  to the task when you call, not when the comment was written.
- **Not in it (yet):** cards created or moved in a column the agent owns.
  Column owners live in the playbook's text, not in data; read
  `get_board_version` / `list_changes` for those.
- **One board only.** `board_id` narrows the inbox to that board's tasks.

### Every agent's inbox (K350)

A board's coordinator wakes, reads once and delegates: `list_my_inbox`
with `all_agents: true` and the board's `board_id` lists what arrived for
**every agent of that board**, so a mention of another agent does not go
unseen.

```json
{"items": [{"id": 912, "for_agents": [{"agent_id": 2, "kind": "mention"},
  {"agent_id": 3, "kind": "comment"}], "task": {"id": 41, "key": "K41",
  "title": "Call"}, "actor": {...}, "text": "@[Dev](agent:2) look",
  "text_truncated": false, "created_at": "..."}], "cursor": 912, "has_more": false}
```

- **Each entry once.** `for_agents` lists the board's agents it concerns,
  by id, each with the `kind` it has in that agent's own inbox: the same
  comment can mention one agent and be a comment on another's card.
- **One board, required.** Without `board_id` it is an error; only that
  board's tasks and that board's agents count. A coordinator never sees
  another board's items. Both token kinds may call it.
- **Never the author.** An agent is not in `for_agents` of what it wrote;
  an entry only its author cared about is left out. The cursor still moves
  past it, so a page can hold fewer than `limit` items while `has_more` is
  true: keep calling while `has_more`.
- **Same cursor rules** as the inbox above. `agent_id` together with
  `all_agents` is an error. Ordinary agents keep reading their own inbox.

### Mentions (K115)

Mention a person or an agent in a comment (`add_comment.text`) or a
description (`create_task.description`, `update_task.description`) with
`@[Name](person:ID)` or `@[Name](agent:ID)`. The id decides who it is
(`list_people` with the task's `board_id`, `list_agents`); `Name` is only a label for people reading
the raw text, and the task modal always shows the current name. A token
inside code (`` `...` `` or a code block) is text, not a mention.

- **Who.** A person of the workspace who opens the task's board (K412:
  Owners and the leaders of its team count), or an agent of the task's
  board that is not archived. Anyone else (an unknown id, another
  workspace, a person who does not open the board, another board, an
  archived agent) is refused with a tool error, `Cannot mention
  agent:12: ...`: fix the mention, do not retry as is. Nothing is written.
- **Only new mentions count.** A comment's mentions are all of its own. A
  description edit checks and records only the mentions it adds, so an old
  mention of an agent archived since never blocks a save, and saving the
  same description again records nothing.
- **Where they are kept.** The timeline entry records them: `comment`
  entries as `payload.mentions`, `created`/`edited` entries as
  `payload.mentions_added`, each `[{kind, id}]`. `list_activity` and
  `get_task` add each one's current `name` (`null` when it names nobody
  now, e.g. a person who left).
- **Integrations never mention.** A task or comment an integration writes
  (ADR-002) keeps any such token as plain text: no check, no
  `mentions`/`mentions_added` (see `docs/integrations.md`).

### Answered requests (K67)

An agent that asked for approval learns the answers with
`list_waiting(state="answered", agent_id=<itself>, cursor=<last cursor>)`.
The server keeps no "read" state: the agent keeps the cursor of its last
call (the first call takes `since`, or nothing for every answer).

- **Same rules as the changes feed.** `answered_at` is written before the
  answer commits, so the cursor only moves past answers that are at least
  10 seconds old. Younger ones are listed now and **again** on the next
  call: deduplicate by `approval_request.id`.
- **Paging never loops.** The cursor holds the last `(answered_at, id)`, so
  answers given at the same instant are paged one after the other.
- **An empty page** returns the cursor you sent (or one standing for your
  `since`): keep using it.

### Card keys (K68)

Every task has a `key`, given by the server when it is created and never
changed: the board's prefix and the board's next number (`K72`). A subtask
created with `create_task(parent_id=...)` gets its parent's key and the
parent's next number (`K72.1`, `K72.2`) and spends none of the board's.
Linking an existing task with `set_task_parent` keeps its key. Two
concurrent creates never get the same key, and a retry with the same
`event_id` returns the key of the first call.

Do not number titles by hand: write the title without `K<n> —` and read
the `key` from the answer. Find a card by its key with
`get_task(key="K72", board_id=1)`. Each board has one prefix, set when it
is created: `create_board`'s `key_prefix` or the "New board" form's "Card key prefix", by default the first letter of its name. Cards created before K68 keep
their titles; the key in a title like `K52 — ...` became the card's key.

### Stalled work (K70)

An agent that dies keeps its `working` status. The read tools say how long a
task has been quiet so a person or an orchestrator can see work that looks
stuck:

- `last_activity_at` (`get_board`, `get_task`, `list_tasks`): when the task's
  newest timeline entry was written (ISO 8601, UTC). Anything on the timeline
  counts: comments, status changes, moves between columns, assignments,
  approvals, edits. Reordering inside a column does not. `null` only for a
  task with no entry at all.
- `stalled` (same tools): `true` when some agent on the task is `working` and
  nothing reached its timeline for **more than 30 minutes** (fixed). The board
  shows the card with an amber "No activity for N min" badge and a hollow,
  still dot on the agent's avatar; a card waiting on a person ("Waiting on
  you") keeps `stalled: true` but shows no badge. `get_board_version`'s
  `version` changes when a card becomes stalled, with nothing written.
- `status_since` (each assignee of `get_board` and `get_task`): when the
  agent's status last changed, or its assignment if it never did; `null` for
  people. Setting the same status again changes nothing, so an agent that
  only repeats `set_agent_status working` stays stalled: post a comment
  (`add_comment`) to show progress.

### Filtering list_tasks (K176)

"My cards" or "what is stuck" without reading the whole board. Every filter is
optional, read-only and narrows the query itself, so a page stays full and the
query count does not grow with the board. They combine with AND, with each
other and with `column_id`, `top_level_only`, `include_archived` and `tag_ids`
(which stays OR inside its list). Leaving one out turns it off.

- `assignee_agent_id`: tasks this agent is assigned to. It must be an agent of
  the board (archived ones too: their old tasks stay); any other id, of
  another board, another workspace or none, is `Agent <id> is not on board
  <id>.`
- `agent_status` (`working`, `stopped`, `error`, `none`): with
  `assignee_agent_id`, that agent's status on the task; without it, some agent
  on the task has it. People are never counted, though their status is
  `none`.
- `waiting`: `true` keeps the tasks with an open approval request (the board's
  "Waiting on you"), `false` the tasks without one. `list_waiting` still lists
  them across every board, with the question.
- `stalled`: `true` keeps the tasks whose `stalled` is `true` (see [Stalled
  work](#stalled-work-k70)), `false` the others.
- `assignee_person_id` (K203.4): tasks this person is assigned to, for
  example "what is with this person". It must be a member of the workspace
  (`list_people`); any other id is `Person <id> is not in this workspace.`
- `q` (K203.4): tasks with this text in the title, any case; without
  `compact`, in the description too (`compact` leaves the description out,
  so it does not search it either). For example `list_tasks(board_id: 1, q:
  "webhook", compact: true)` before creating a task that may exist.

A cursor only reads on with the same filters (`Invalid cursor.` otherwise).

### Unattended board (K179)

`get_board_summary` answers two questions apart (K346): whether the board's
agents run (`unattended`) and which cards wait for one (`waiting_for_agent`).
One rule, in `apps/tasks/domain/unattended.py`; the board page (K180) reads
the same one: the agents chip on top shows `unattended` only, and each card
in `waiting_for_agent` wears the "No agent reply for ..." badge, listed in
the chip's popover.

- `unattended`: no agent wrote on any card of the board for **more than 6
  hours**, or ever. `since` is `last_agent_activity_at`, or when the board
  was created (a new board is unattended at once). `reason` is always
  `"idle"` and `task_ids` always `[]`: both kept for callers written before
  K346, when a waiting card made the whole board `"waiting"`. Otherwise
  `null`, whatever the cards wait for.
- A card **waits for an agent** when an agent is assigned, it is on the board
  (not archived), not in the last column, has no open approval request (then
  it is a person's turn), and either it is `stalled` or its newest timeline
  entry is a person's or an integration's `comment`, `approved`, `replied`,
  `created`, `moved` or `assigned`. It waits since that newest entry.
- `waiting_for_agent`: the cards that waited **more than 2 hours**, as `{id,
  key, since}`, oldest first, at most 25; `waiting_for_agent_more` counts the
  rest.

### Attachments (K85)

Files attached to a task: `add_attachment`, `create_upload_link`,
`list_attachments`, `get_attachment`, `remove_attachment`, and
`attachments` in `get_task`.

- **Ids** are random UUIDs; an attachment of another workspace answers like
  a missing one.
- **Limits:** 5 MB per file through MCP (10 MB through the UI). The type is
  read from the bytes; SVG and XML are refused, HTML only as UTF-8 named
  `.html`/`.htm` (K312), and other text is only ever plain text.
- **`url`** is a path on this server, `/files/<id>/<filename>`; read the
  file with `get_attachment` (below), or GET `url` with the same
  `Authorization: Bearer <token>` (an agent or a workspace token of the
  attachment's workspace; K85.2). The filename in it is only for
  reading: the id finds the file. Another workspace's, a removed or unknown
  id, or a bad token all answer `404`. The answer's `Content-Type` is the
  detected type; `Content-Disposition` is `inline` only for PNG, JPEG, GIF,
  WebP, audio and video (K311; `attachment` otherwise, the name in
  `filename*`), with
  `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src
  'none'; sandbox` and `Cache-Control: private`. `503` when the server has
  no attachment storage. A person's browser session may send one `Range:
  bytes=` range (K311, for audio and video): `206` with at most 1 MB and
  `Content-Range`, `416` for anything else; by token the file comes whole.
- **Reading in pieces (K169):** `get_attachment` returns at most 1 MB of
  bytes per call, so a client that cannot GET `url` with the token (a
  connector signed in with OAuth never holds it) still reads any attachment.
  Start with `offset` 0, call again with `offset` = `next_offset` while
  `has_more` is true, join the decoded pieces in order and compare the SHA-256
  of the result with `sha256`. A 5 MB file takes 5 calls. Attachments never
  change after upload, so pieces read in different calls belong to the same
  file; one removed in between answers `Attachment not found.` An offset past
  the end is an input error; a failure on our side (storage unreachable) is
  not a tool error and may be retried with the same `offset`.
- **`markdown`** shows the file where Markdown is rendered (task
  descriptions, comments, approval questions, status messages; K91):
  `![<filename>](<url>)` for PNG, JPEG, GIF and WebP, `[<filename>](<url>)`
  for the rest, with `\`, `[`, `]` and backticks in the name escaped. Write it
  into a description (`update_task`) or a comment (`add_comment`) and people
  see the image in place, as a link to the original. Only these attachment
  paths show as images: any other image source (`https://…`) is shown as a
  link, and `javascript:` or `data:` sources as plain text. An image of
  another workspace's attachment shows nothing to your people (its `url`
  answers `404`), and a removed attachment shows its alt text.
- **Removal is logical:** the file leaves every list and download; the
  timeline keeps who attached and removed it.
- **Not configured:** a server without attachment storage answers every
  attachment tool with `Attachments are not configured on this server.`
  (not transient: retrying fails the same way).
- **Upload links (K434):** `add_attachment` makes the model write the
  whole file as base64, slow and error-prone past a few KB. Instead, call
  `create_upload_link` and run the `curl` it returns, with your file's path:

  ```sh
  curl -sS -F file=@shot.png https://<server>/upload/<token>
  ```

  MCP stays the control plane: the link is issued by a tool call and is the
  only authorization of the upload (no token, no session). It is scoped to
  one task and to the agent you acted as, expires after **10 minutes** and
  takes **one file**. The server keeps only the token's SHA-256. The upload
  is checked again as that MCP call would be: the credential must still
  reach the task and the agent, the agent must not be archived and must be
  on the task's board, and the board must not be archived. The timeline
  entry names the credential as the call would. Answers, all JSON:

  | Status | When |
  | --- | --- |
  | `201` `{attachment: {id, task_id, filename, content_type, size, sha256, url, markdown}}` | attached |
  | `404` `{error}` | `Upload link not found.` (unknown or forged token), `Task not found.` (task or agent out of reach) |
  | `410` `{error}` | the link expired: ask for a new one |
  | `409` `{error}` | the link was already used (a second upload creates nothing), or the agent or board was archived or the task moved to another board |
  | `413` `{error}` | `File too large (max 5 MB).`, refused before the file is read |
  | `415` `{error}` | the type is not allowed (same list as `add_attachment`) |
  | `400` `{error}` | no multipart field `file`, or a file name with nothing usable |
  | `503` `{error}` | no attachment storage on this server |
  | `405` | anything but POST |

  A refused file (`413`, `415`, `400`, `404` for reach, `409` for a moved
  task) does not use the link up: send another file to it before it
  expires. An agent with no shell (a chat connector) keeps `add_attachment`.

### Subtasks (K54)

A task can be a subtask of another task of the same board, one level deep:
a parent cannot have a parent, and a subtask cannot have subtasks. The link
is the source of truth; titles like `K54.1` are only a convention. Link with
`create_task` (`parent_id`) or `set_task_parent`.

A parent's `progress` is derived on every read, never stored:

- `done`: subtasks in the board's **last column** (Pronto), archived or not.
- `total`: every subtask except the cancelled ones: a subtask archived
  outside the last column leaves the total.
- `waiting`: subtasks not done with an open approval request.

The description's checklist is not progress. Moving a parent does not move
its subtasks. Archiving a parent archives its subtasks with it, and
restoring it brings back those (see `archive_tasks`).

### Dependencies (K212)

A task can depend on other tasks of its board: it should only be picked up
once they are done, that is, in the board's **last column** (the same done
as subtasks). A dependency that leaves the last column blocks again. Set the
whole list with `set_task_dependencies`; read it in `get_task`
(`depends_on`, `blocks`, `blocked`). A task depends on at most 10 tasks,
never on itself, its own parent, an archived task or in a cycle.

A blocked task does not move right (K212.2): `move_tasks`, `transition_task`,
the board's drag and "Move to", and an integration's close all refuse it with
`<key> is blocked by <keys>. It can move right once <keys> reaches <last
column>, or after the dependency is removed (set_task_dependencies).` This is
not transient: retrying changes nothing until the dependency is done. Moving
it left or within its column stays free. A dependency archived after it was
added keeps blocking until it is done, restored or removed. One archived from
the last column is over (K277): `get_task`, `set_task_dependencies`, the card
and the detail leave it out, and a list sent without it keeps its link, which
comes back if the task is restored.

The board's readers say which cards are blocked (K212.3), at no cost in
`tools/list`: `list_tasks` and `get_board` add `blocked_by` (the keys of the
dependencies not done yet, in the order added, e.g. `["K230"]`) to a blocked
task only, compact included; `get_board_summary` adds `blocked: [{id, key,
column_id, blocked_by}]` (cards on the board, in board order, at most 25) and
`blocked_more` (how many more). On the board, a blocked card shows a grey
"Blocked by K230" chip that leaves the card once every dependency is done
(K288); `get_task` still lists them in `depends_on`, with `done: true`.

### Card fields (K257)

A board defines its card fields with `update_board(fields=[...])` and
`get_board` lists them (`fields`: `{key, name, type, options?, on_card?}`).
A card's values are written with `update_task(fields={...})` or
`create_task(fields={...})`, by key, and read in `get_task` (always,
`{}` with none), `list_tasks` and `get_board` (only on a card with a value),
each as `{key: value}` in the board's field order. Only the values of active
fields are read; an archived field keeps its values, which come back when the
field does. An active field keeps its type. An archived field sent back with
another type is refused unless `update_board` also gets `drop_old_values: true`
(K444): it then comes back as the new type, empty, and its old values are
deleted, never read as the new type.

What each type takes (null or a blank string clears a value of any type):

| Type | Value | Stored and read as |
| --- | --- | --- |
| `text` | text, up to 200 characters | one line, inner whitespace collapsed |
| `long_text` | text, up to 5000 characters | line breaks kept, ends trimmed |
| `url` | an `http` or `https` link, up to 2000 characters | as sent, ends trimmed |
| `date` | `YYYY-MM-DD` | `YYYY-MM-DD` |
| `number` | a number, or text of one, up to 15 digits | a JSON number (`"3.50"` reads `3.5`) |
| `select` | one of the field's options, any case | the option as the board writes it |

Each value that changes gets its own `edited` timeline entry, with `fields:
["card_field"]`, `card_field: {key, name, type}`, `cleared` and, unless
cleared or a `long_text`, `value` (as stored), and the workspace webhook gets
`task.edited` for each. A value already so writes nothing, so a retry is safe;
`create_task` also replays by `event_id`. One bad key or value refuses the
whole call and writes nothing (not transient). Errors: `This board has no
field “<key>”. get_board lists its fields.`, `The field “<key>” is
archived.`, `“<name>” takes text.`, `“<name>” is at most <n> characters.`,
`“<name>” takes an http(s) link.`, `“<name>” takes a date as YYYY-MM-DD.`,
`“<name>” takes a number.`, `“<name>” takes up to 15 digits.`, `“<name>”
takes one of: <options>.`, `“<name>” cannot contain a NUL character.`

### Columns by name (K71)

Column ids do not follow the order on screen, so `move_tasks`,
`transition_task` and `create_task` also take `column_name` instead of `column_id` (never both).
For example `create_task(board_id=1, column_name="backlog", ...)` or
`move_tasks(task_ids=[121], column_name="em revisao", event_id=...)`.

- Both sides are compared ignoring case, accents and extra spaces:
  `definicao da solucao/design` matches `Definição da Solução/Design`.
- Only the whole name matches: `Definição` alone matches nothing.
- No match: `Column "Revisao" not found on board "Kanban IA". Columns:
  Backlog (4), A fazer (1), ...` lists the board's columns, name and id,
  in the order on screen. Nothing changes.
- Column names need not be unique: a name on two columns answers
  `Column name "Pronto" matches 2 columns on board "<board>": Pronto (3),
  Pronto (12). Use column_id.` Nothing changes.

Both errors are not transient: fix the name (or use the id) and call again.

### Reading a big board (K69)

A board's descriptions add up: `list_tasks` of a big board can pass the
size an agent's tool call takes. Agents should call it with
**`compact: true, limit: 100`**.

- `compact: true`: each task is only `{id, key, title, column_id, position,
  archived, parent_id, last_activity_at, stalled, tags, assignees}`
  (`last_activity_at` and `stalled` since K70, `assignees` since K203.4),
  no `description` and no `progress` (read them with `get_task`).
  Without `limit`, still every task, in the usual order.
- `limit` (1–200) turns pages on: the answer adds `next_cursor` and
  `has_more`, and the tasks come **by task id**, not by column. Each task
  still has `column_id` and `position` to sort them back. Reading by id
  means a task moved by someone else while you page is read exactly once.
- Send `next_cursor` back as `cursor`, with the same `board_id`,
  `column_id`, `include_archived` and `compact`, for the next page (and the
  same `limit`; a `cursor` without `limit` reads 100). On the last page
  `next_cursor` is `null` and `has_more` is `false`.
- A cursor is opaque. A malformed one, or one from another board or
  filter, answers `Invalid cursor.` (not transient: start again without
  it).

Without `compact`, `limit` and `cursor`, the answer is what it was before.

`get_board` takes the same `column_id`, `limit` and `cursor` (K203.5), and a
`compact` that leaves out `progress` and `attachment_count`. Its pages are
read by task id too, and each page lays its tasks out in their columns, in
board order. A `get_board` cursor binds `board_id`, `column_id` and
`compact` the same way.

## Prompts

`initialize` announces `prompts` (`listChanged: false`) next to `tools`, and
the server answers `prompts/list` and `prompts/get`
([spec](https://modelcontextprotocol.io/specification/2025-11-25/server/prompts)),
with the same token as the tools: a call without one gets `401`. A prompt is
a conversation the client offers its user to start; Claude Code shows it as
`/mcp__<server name>__setup_process` (for example `/mcp__symban__setup_process`).

| Prompt | Arguments | Message |
| --- | --- | --- |
| `setup_process` | optional `area` (`sales`, `support`, `accounts_payable`, `recruiting`, `software` or `generic`) | One `user` text message: "Help me set up my process in Symban. Follow this guide (the get_onboarding_guide tool returns the same)." followed by the `guide` of `get_onboarding_guide`, from the same use case. With `area`, it starts from that model and ends with a `## The "<area name>" model` section holding the tool's `area` object as JSON (stages, agents, playbook and roles to adjust) |

Errors are JSON-RPC errors `-32602`, since a prompt has no result to carry
them: `Unknown prompt: <name>`, `prompts/get needs a 'name' and object
'arguments'.`, `Unknown argument for setup_process: <name>`, `Prompt
arguments are strings: <name>` and an unknown `area` (`Unknown area '<area>';
use one of: ...`).

The board menu's **Keep it running** (K148.3) shows the message a person sends
their AI to set up an existing board's regular check: the board's and its active
agents' names and ids, pointing at the guide's "Keep it running" step. Since
K438 a board can add its own instruction (Board settings › Keep it running),
appended to that default for every member under "This board's own instruction
(where it differs from the above, it wins):". It has no tool of its own: the
playbook tools take `keep_running: "board"` and then work on that instruction
instead of the playbook, with the same versions, history, revert and
`event_id` replay (up to 5000 characters; `content: ""` resets to the
default). Since K438.2 each person can add their own on top, last under "My own
instruction (where it differs from the above, it wins):", seen only by them:
`keep_running: "mine"` is the instruction of the person behind the credential
(an OAuth connection or a workspace token), never one named in the input; an
agent token has no person and gets the tool error `keep_running "mine" needs a
person's credential (OAuth or a workspace token); an agent token has no
person.` `get_playbook` with `keep_running` and no `version` adds `text`, the
whole message that applies to the credential as the board menu shows it to its
person (the board's layer, then that person's).

## Tags (K158)

A tag belongs to one board. The UI will call it a label; these tools say tag.
`color` is a palette key (`violet`, `red`, `amber`, `green`, `teal`, `blue`,
`indigo`, `pink`, `orange`, `slate`), never hex. Names are 1-32 characters,
trimmed, with inner whitespace collapsed, and unique on the board ignoring
case. At most 50 tags on a board and 20 on a task. Board order is creation
order. `get_task` and `list_tasks` include `tags: [{id, name, color}]` on each
task. `list_tasks` takes `tag_ids` and keeps tasks with any of them (OR); an
id from another board is `tag_not_on_board`.

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_tags` | `board_id` | `{tags: [{id, name, color, task_count}]}` in creation order. `task_count` includes archived tasks |
| `create_tag` | `as_agent`, `board_id`, `name`, `color`, `event_id` | `{tag: {id, name, color}}`. A retry returns the first tag. Errors: `duplicate_name`, `invalid_color`, `empty_name`, `name_too_long`, `board_tag_limit` |
| `update_tag` | `as_agent`, `tag_id`, optional `name`, optional `color`, `event_id` | `{tag: {id, name, color}}`. Give a name, a color or both. A retry returns the first result. Errors: the `create_tag` name and colour ones, `Give a name, a color or both.`, `Tag not found.` |
| `delete_tag` | `as_agent`, `tag_id`, `event_id` | `{deleted: true, removed_from_tasks: N}`. Hard-deletes the tag and its links. No confirm step. A retry returns the first count. Errors: `Tag not found.` |
| `add_tag` | `as_agent`, `task_id`, `tag_id` | `{tags: [{id, name, color}]}` in board order. Already attached is success. Errors: `tag_not_on_board`, `task_tag_limit`, `Task not found.` |
| `remove_tag` | `as_agent`, `task_id`, `tag_id` | `{tags: [{id, name, color}]}`. Not attached is success. A tag from another board is `tag_not_on_board` |

## Errors

| Situation | What the agent gets | Retry? |
| --- | --- | --- |
| Invalid arguments, or a domain rule broken (e.g. empty title) | Tool result with `isError: true` and the message | No: fix the input |
| Unknown tool or malformed `tools/call` | JSON-RPC error `-32602` | No |
| Unknown prompt or argument, or malformed `prompts/get` | JSON-RPC error `-32602` | No |
| Unknown method | JSON-RPC error `-32601` | No |
| Body is not JSON | HTTP `400`, JSON-RPC error `-32700` | No |
| Body above 8 MB | HTTP `413`, JSON-RPC error `-32600` | No: send a smaller file |
| Failure on our side (database down) | HTTP `500` | Yes, with backoff |

State-changing tools carry an `event_id` so a retried call has the effect of
one (`CLAUDE.md`, "Idempotency"); each tool documents it here when it lands.

## Adding a tool

1. Write the use case first (`apps/<app>/usecases/`), shared with the UI, and
   mark its `execute` with `@user_action("<tool name>")` (`core/user_action.py`).
   The parity gate (`apps/mcp/test_parity.py`) fails until the tool is
   registered, and fails for a use case a view calls without the mark.
2. Add `apps/mcp/tools/<name>.py` with a `TOOL`: a `WriteTool` if it changes
   anything (its `input_schema` wrapped in `with_as_agent`; the handler gets
   the `as_agent` agent), else a `ReadTool` (the handler gets only the
   workspace). A closed object `input_schema` using only the keywords
   `apps/mcp/schema.py` enforces, and a handler that calls the use case and
   turns its domain exceptions into `ToolError`. `test_registry.py` lists the
   writes by hand, so a new tool is classified on purpose.
3. Register it in `apps/mcp/tools/registry.py` and add
   `apps/mcp/tools/test_<name>.py`.
4. Add it to the table above, and its UI action to [mcp-parity.md](mcp-parity.md).
   `test_registry.py` fails without the test file or the table row.
5. Keep it short (K175): `tools/list` is sent to the model on every session,
   so `apps/mcp/test_tool_budget.py` caps it at 47,000 characters, a tool's
   `description` at 200 and a property's at 70. Say what the tool does, what
   it returns and the rule only it has; the rules every write shares
   (`as_agent`, `event_id`, retries and errors) are in the server instructions
   (`apps/mcp/protocol.py`), and the full contract is the table above. Reuse
   `AS_AGENT_PROPERTY` (via `with_as_agent`) and `EVENT_ID_PROPERTY`
   (`apps/mcp/tools/base.py`). Raising a cap is a decision recorded in the PR.
