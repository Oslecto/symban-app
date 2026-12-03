# Outbound webhooks: the contract for agents

> **Hidden from the app since K64.** The screens no longer show webhooks or
> trigger columns: no webhook settings, signing secret, Send test or last
> delivery on the agents page, no workspace webhook, no trigger mark or
> toggle on the board and no Webhook section in the task modal. The backend
> is unchanged: webhooks and trigger columns set before (or through MCP, like
> `set_column_trigger`) keep firing, unseen, until K72 decides what to do with
> them.

Symban notifies an agent of new work by POSTing JSON to the agent's
**webhook URL** (set on the Agents page). This is the only direction:
agents report back (started, blocked, done, comments, approvals) by calling
MCP tools on `/mcp` — there is no inbound webhook (ADR-001).

## Request

`POST <webhook URL>` with a JSON body and these headers:

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `User-Agent` | `symban-webhooks/1` |
| `X-Symban-Event` | why you are called, e.g. `task.assigned`, `test` |
| `X-Symban-Dispatch-Id` | UUID of this dispatch; the same on every retry |
| `X-Symban-Timestamp` | Unix seconds when this attempt was signed |
| `X-Symban-Signature` | `sha256=<hex>`: HMAC-SHA256 of `<timestamp>.<raw body>` with your signing secret |
| `Authorization` | only when the agent has one set, sent as is ([below](#optional-authorization-header)) |

> **Renamed in K116 (kanban.ia → Symban).** The headers were `X-Kanban-*`
> and the User-Agent `kanban.ia-webhooks/1`; there are no aliases. A
> receiver reads `X-Symban-Event`, `X-Symban-Dispatch-Id`,
> `X-Symban-Timestamp` and `X-Symban-Signature`. The signing secret
> (`whsec_…`) and the signature format did not change.

Body:

```json
{
  "event": "task.assigned",
  "dispatch_id": "6f1c…",
  "created_at": "2026-11-04T10:00:00-03:00",
  "agent": {"id": 3, "name": "Code Agent"},
  "board": {"id": 1, "name": "Launch", "url": "https://symban.app/b/1-launch/"},
  "task": {
    "id": 7, "title": "Write tests", "description": "…",
    "column": {"id": 2, "name": "Doing"}, "position": 0,
    "url": "https://symban.app/b/1-launch/t/7-l3-write-tests/"
  },
  "activity": {
    "id": 41, "kind": "assigned",
    "actor": {"kind": "person", "id": 2, "name": "Ana Lima"},
    "text": "", "payload": {"assignee": {"kind": "agent", "id": 3, "name": "Code Agent"}},
    "created_at": "2026-11-04T13:00:00+00:00"
  },
  "mcp": {"tool": "get_task", "arguments": {"task_id": 7}}
}
```

`activity.actor` names who did it as `list_activity` does: `kind` is
`person`, `agent`, `integration` (an external tool's inbound webhook,
K134.2) or `system`.

`task` is a snapshot taken when the dispatch was created. Call the tool in
`mcp` for the current state before you act. `board.url` and `task.url`
(K345) are the pages a person opens, with the name, key and title in
them: paste them to link to the board or the card. The ids identify; the
words after them are decoration, and an older spelling still lands on the
current page. `position` is `null` for an
archived task (#20): it keeps its column but has no place in it. `board`, `task` and `mcp` are
`null` for a `test` dispatch (the **Send test** button). `activity` is
the task timeline entry that caused the dispatch (`assigned`, `moved`,
`approved`, `replied`, or for a mention `comment`, `edited` or `created`), in the shape `list_activity` returns
([`docs/mcp.md`](mcp.md)); it is `null` for a `test` dispatch.

## Events

You are never called for your own action: if you assign yourself, move
your own task or the like, no dispatch is sent to you.

| `event` | Sent when | `mcp` hint |
|---|---|---|
| `task.assigned` | someone assigns you to a task | `get_task` |
| `task.entered_trigger_column` | a task you are assigned to enters a trigger column (not on reorders inside it) | `get_task` |
| `approval.answered` | someone approves or replies to your approval request | `get_approval_request` with its `request_id` |
| `task.mentioned` | someone mentions you in a comment or a task description (only a new mention: editing a description that already mentioned you sends nothing) | `get_task` |
| `test` | a person clicks **Send test** on the Agents page | none |

### `task.mentioned`

A mention is written `@[Name](agent:12)` in the raw text (K115). It wakes
the mentioned agent, it does **not** assign it: read the task and decide
whether to act. `activity` is the entry that brought the mention: a
`comment` (its `text` is the comment exactly as written, tokens included,
and `payload.mentions` lists who it mentions), or an `edited` / `created`
entry whose `payload.mentions_added` lists the mentions the description
gained (the description itself is in `task.description`). Each mention is
`{"kind": "agent" | "person", "id": 12, "name": "Code Agent"}`, named as
it is now (`name` is `null` for one that names nobody any more).

```json
"activity": {
  "id": 52,
  "kind": "comment",
  "actor": {"kind": "person", "id": 2, "name": "Ana Lima"},
  "text": "@[Code Agent](agent:3) can you check the logs?",
  "payload": {"mentions": [{"kind": "agent", "id": 3, "name": "Code Agent"}]},
  "created_at": "2026-11-17T10:00:00+00:00"
}
```

Several agents mentioned in one comment each get their own dispatch.
Mentioning a person sends nothing, and neither does mentioning yourself.
A comment's mentions are sent once: an MCP `add_comment` replayed with the
same `event_id` sends nothing again. As for every event, the same
`X-Symban-Dispatch-Id` twice is a duplicate (below).

## Verify the signature

Reject the request unless the signature matches and the timestamp is
recent. Compare in constant time. Use the **raw** body bytes, before any
JSON parsing.

```python
import hashlib
import hmac
import time

TOLERANCE_SECONDS = 300


def is_from_kanban(secret: str, headers: dict[str, str], raw_body: bytes) -> bool:
    timestamp = headers.get("X-Symban-Timestamp", "")
    # isascii(): "²".isdigit() is True, but int("²") raises.
    if not (timestamp.isascii() and timestamp.isdigit()):
        return False
    if abs(time.time() - int(timestamp)) > TOLERANCE_SECONDS:
        return False
    signed = timestamp.encode() + b"." + raw_body
    expected = "sha256=" + hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers.get("X-Symban-Signature", ""), expected)
```

(`apps/dispatches/domain/test_docs_snippet.py` runs this exact snippet
against Symban's signer, so it cannot drift.)

## Optional Authorization header

Some receivers demand their own credential (a hosted routine's webhook,
for instance, answers 401 without one). An agent can be given an
**Authorization value** next to its webhook URL, in the **Authorization
(optional)** field of its card on the Agents page (saved with the same
Save button as the URL). Symban then adds
`Authorization: <value>` to every request, exactly as stored: paste the
whole value, scheme included (`Bearer abc123`). Surrounding whitespace is
stripped on save. Without one, no `Authorization` header is sent.

- It is **not signed**: the signature still covers only
  `<timestamp>.<raw body>`. The header proves you configured it, not that
  Symban sent the request; **verify the signature anyway**.
- It is write-only: never shown back, in the UI or through MCP; the card
  only says a value is saved. Saving a new value replaces it, saving the
  field blank removes it, and removing the webhook URL removes it too.
- Stored in plain text, like the signing secret (sending needs the raw
  value); encryption at rest is a separate change.
- Printable ASCII only, at most 1000 characters (no line breaks).

## Answer, retries and duplicates

- **2xx**: delivered. Answer fast and do the work afterwards; the request
  times out after 10 seconds.
- **5xx, 429, timeout or no connection**: retried with backoff — after
  30 s, 2 min, 10 min and 30 min (5 attempts in total). Then it fails.
- **4xx and 3xx**: failed at once, no retry. Redirects are not followed.
- **A host that resolves to a non-public address** (loopback, private,
  link-local): never sent, failed at once. The host is resolved again
  before every attempt and the request goes to the address that was checked;
  a host that does not resolve is retried like no connection.
- A failed dispatch for a task puts you in `error` on that task's card.
  An agent **without** a webhook is never sent a dispatch and never put in
  `error` for it: no webhook is normal (the agent reads its work over MCP).

**Treat `X-Symban-Dispatch-Id` as an idempotency key.** Every retry of a
dispatch carries the same id and the same body; Symban never sends a
dispatch again once you answered 2xx, but a retry can still reach you if
your 2xx was lost on the way back. If you already handled that id, answer
2xx and do nothing.

## Workspace webhook (opt-in, payload version 2)

A workspace can have one **workspace webhook**: a URL (`https://` only),
its own signing secret and optional `Authorization`, and a **manager
agent**. It is **off by default**. People set it up on the Agents page
(`/agents/`, section **Workspace webhook**, K31.6); there is no MCP tool
for it ([ADR-001, Exceptions](adr/001-botfirst.md#exceptions)). While it is **on**, every event in the table above except
`test` is sent **once, to the workspace webhook**, and no agent gets a
direct dispatch: the manager routes the work (acting for other agents
over MCP with `as_agent`). It also receives every committed business
change of the workspace (see [Business events](#business-events) below).
Nothing is sent when the manager itself did the action. Turning it off
returns to direct dispatches; the agents' webhook settings are never
changed by it. An agent's **Send test** still goes to the agent under
test.

The workspace webhook has its own **Send test**, sent on or off (test
before you turn it on). Its body is version 2 with `event: "test"`, a
fresh `event_id` per click, `recipient` set to the manager and every
other key `null` or empty (`actor`, `board`, `task`, `activity`,
`change`, `mcp`; `assignees`, `target_agents`). Its result shows only in
the webhook's health.

**Setting it up** (Agents page): choose the manager agent, enter the
`https://` URL and, optionally, the `Authorization` value your receiver
expects, then **Save**. The first save shows the signing secret **once**
(afterwards only its prefix) and leaves the webhook **off**. **Send
test**, check the health, then **Turn on**. **Turn off** at any time is
the rollback. **Rotate secret** issues a new secret, shown once; the
old one stops verifying right away. The `Authorization` field is
write-only, as on an agent's webhook: it is never shown again, leaving
the field out keeps the saved value and saving it blank removes it.
Changing the URL resets the health to "not checked yet".

Same headers, signature, retries, SSRF checks and `X-Symban-Dispatch-Id`
rule as above. The body is **version 2** (direct dispatches stay the
version 1 shape above, which has no `version` field):

```json
{
  "version": 2,
  "event": "task.assigned",
  "event_id": "c41508f6-8862-5949-966a-572f75811e80",
  "dispatch_id": "6f1c…",
  "created_at": "2026-11-06T10:00:00+00:00",
  "workspace": {"id": 4, "name": "Acme"},
  "recipient": {"id": 9, "name": "Manager"},
  "actor": {"kind": "person", "id": 2, "name": "Ana Lima"},
  "board": {"id": 1, "name": "Launch", "url": "https://symban.app/b/1-launch/"},
  "task": {"id": 7, "title": "…", "description": "…", "column": {"id": 2, "name": "Doing"}, "position": 0, "url": "https://symban.app/b/1-launch/t/7-l3-write-tests/"},
  "assignees": [
    {"kind": "agent", "id": 3, "name": "Code Agent", "status": "none"},
    {"kind": "person", "id": 2, "name": "Ana Lima", "status": null}
  ],
  "target_agents": [{"id": 3, "name": "Code Agent"}],
  "activity": {"id": 41, "kind": "assigned", "…": "…"},
  "change": null,
  "mcp": {"tool": "get_task", "arguments": {"task_id": 7}}
}
```

- `event_id` identifies the business event and is stable: Symban
  queues one delivery per `event_id` per workspace webhook. Dedupe on it
  as well as on `dispatch_id`. For a task event it derives from the event
  and the timeline entry that caused it; for a change with no timeline
  entry, from the event, the subject and its `revision` (below).
- `recipient` is the manager agent; `actor` is who did it: `{kind, id,
  name}`, as the timeline entry names its author. `kind` is `person`,
  `agent`, `integration` or `system`; an `integration` (K134.2,
  [ADR-002](adr/002-integrations.md)) is an external tool whose inbound
  webhook did it, e.g. `{"kind": "integration", "id": 4, "name": "Sentry"}`.
  It is never the manager, so the event is always sent.
- `target_agents` are the agents a direct dispatch would have woken (the
  actor excluded); it can be empty, e.g. when an agent assigns itself.
  A `task.mentioned` event is sent only when it is not empty: its
  `target_agents` are the agents the comment or description newly
  mentions, so a comment mentioning three agents is one event naming all
  three, next to the `comment.added` event of the same comment.
- `assignees` lists everyone on the task, with each agent's status.
- The body never carries a secret, an `Authorization` value or a token.

A failed delivery to the workspace webhook only marks the webhook's
health (healthy / failing, last status and a redacted last error); it
never puts the manager or any other agent in `error` on a task.

### Business events

Besides the four wake-up events, the workspace webhook receives every
**committed business change** (K31.5.2), whoever made it (the UI and the
MCP tools share the same use cases, so both publish the same event). One
change, one event; a call that changes nothing (a replay, the same name
or order again, a status already set) sends nothing, and a change that
rolls back sends nothing. Reads (`list_*`, `get_*`, `whoami`) and
delivery results (including the `error` status Symban sets on an
agent after a failed direct delivery) are never events.

**Webhook off or absent:** none of these events is sent anywhere. They
never reached agents' own webhooks and still do not: only
`task.assigned`, `task.entered_trigger_column`, `approval.answered` and
`task.mentioned` are fanned out to agents, as before.

Task events have a timeline entry (`activity`), so `change` is null:

| `event` | Sent when | `mcp` hint |
|---|---|---|
| `task.created` | a task is created | `get_task` |
| `task.edited` | its title or description changes, or a card field value (K257.2: one event per value) | `get_task` |
| `task.moved` | it enters another column that is not a trigger column (a trigger column sends `task.entered_trigger_column` instead) | `get_task` |
| `task.archived` / `task.unarchived` | it is archived / restored | `get_task` |
| `task.assigned` | a **person** is assigned (an agent's assignment was already this event); `target_agents` is empty | `get_task` |
| `task.unassigned` | a person or an agent is removed from it | `get_task` |
| `comment.added` | a comment is posted | `get_task` |
| `agent.status_changed` | an agent sets its status on it | `get_task` |
| `approval.requested` | an agent asks for approval (superseding its open request, named in the entry) | `get_approval_request` |

Comments, status messages and questions travel in `activity.text`
exactly as written (Markdown and HTML-looking text included): render
them safely on your side.

Board, column, agent and credential changes have **no timeline entry
yet** (#100). Their body has the same keys, with `task` and `activity`
null, `assignees` and `target_agents` empty, `board` set for board and
column changes (null otherwise), and a `change`:

```json
{
  "version": 2,
  "event": "board.renamed",
  "actor": {"kind": "agent", "id": 3, "name": "Code Agent"},
  "board": {"id": 1, "name": "Launch v2", "url": "https://symban.app/b/1-launch-v2/"},
  "task": null,
  "assignees": [],
  "target_agents": [],
  "activity": null,
  "change": {
    "subject": {"kind": "board", "id": 1, "name": "Launch v2"},
    "revision": 3,
    "details": {"from": "Launch", "to": "Launch v2"}
  },
  "mcp": {"tool": "get_board", "arguments": {"board_id": 1}},
  "…": "…"
}
```

| `event` | Subject | `details` | `mcp` hint |
|---|---|---|---|
| `board.created` | board | `template`, `columns` (`id`, `name`) | `get_board` |
| `board.renamed` | board | `from`, `to` | `get_board` |
| `board.archived` | board | none (K157.5: the board fires nothing until restored; its pending deliveries are closed) | `get_board` |
| `board.unarchived` | board | none | `get_board` |
| `board.columns_reordered` | board | `column_ids`, the new order | `get_board` |
| `board.fields_changed` | board | `fields`, the keys of the board's card fields in their new order (K257) | `get_board` |
| `board.watch_url_rotated` | board | none: the new URL is not sent (K284.2); the old one answers 404 | `get_board_version` (its `watch_url`) |
| `board.access_changed` | board | `visibility` (`workspace`, `team` or `private`) with `team` (`{id, name}` of the board's team, or null; K398.4), or one of `added` or `removed` (`{id, name}` of the person); changed on the board's Access page only (K395.6, ADR-001) | `get_board` |
| `column.added` | column | `position` | `get_board` |
| `column.renamed` | column | `from`, `to` | `get_board` |
| `column.removed` | column | `target_column_id`, `moved_task_ids` (no `task.moved` per task) | `get_board` |
| `column.trigger_changed` | column | `is_trigger` | `get_board` |
| `agent.created` | agent | `color` | `list_agents` |
| `agent.updated` | agent (its new name) | each changed field, `name` and/or `color`, as `{from, to}` | `list_agents` |
| `agent.archived` | agent | `unassigned_tasks`, `withdrawn_approvals` (counts; each unassignment also sends its own `task.unassigned`) | `list_agents` with `include_archived` |
| `agent.unarchived` | agent | none | `list_agents` |
| `agent.webhook_changed` | agent | `has_url`, `url_changed`, `has_authorization`, `authorization_changed`, `secret_issued` | `list_agents` |
| `agent.webhook_secret_rotated` | agent | `has_url` | `list_agents` |
| `workspace_token.issued` | workspace_token (its label) | none | none |
| `workspace_token.rotated` | the new workspace_token | `replaced_token_id` | none |
| `workspace_token.revoked` | workspace_token | none | none |
| `member.role_changed` | member (the person's name; `id` is the membership's) | `person_id`, `from`, `to` (`owner` / `member`) | `list_people` |
| `member.removed` | member | `person_id`, `role` (the one they had), `revoked_connections` (OAuth connections they approved, each also sent as `workspace_token.revoked`) | `list_people` |
| `invitation.sent` | invitation (named by its role, e.g. `Member invitation`; never the email) | `role` | none |
| `invitation.resent` | invitation (a new link; also an address invited again) | `role` | none |
| `invitation.revoked` | invitation | `role` | none |
| `invitation.accepted` | invitation (the actor is the person who joined) | `role` (the one they joined with) | `list_people` |
| `team.changed` | team | one of `created` (`true`), `renamed` (`{from, to}`), `deleted` (`true`), `added` or `removed` (`{id, name}` of the person) or `leader` (`{id, name, is_leader}`); changed on the Teams page only (K398.3, ADR-001). A person removed from the workspace leaves its teams with `member.removed` alone | none |

- **Credentials are never in a body.** Webhook settings show only
  whether each is set and whether it changed: never the URL (its query
  may hold a credential), the `Authorization` value or the secret.
  Tokens show by label and id, never their value or prefix.
- `revision` counts the published changes of the subject (board, column,
  agent or member; for an invitation, the version of its link, which each
  resend moves on); it only grows, so a later change gets a new `event_id` even
  when it restores an earlier value. Events that happen once per subject
  (created, added, removed, issued, revoked) carry the subject's
  revision as it is.
- `actor` is null when Symban could not name who did it: a person or
  agent deleted since, or a caller that passes no actor (the demo seed,
  and a workspace token's `create_board` / `create_agent` without
  `as_agent`, below). The MCP `create_board` and `create_agent` tools name
  the acting agent (`as_agent`, or an agent token's own agent without it),
  and a replay of their `event_id` publishes nothing. A null actor is
  never the manager, so the event is sent.
- `change.credential` (K65), additive: only in `board.created` and
  `agent.created` made through a workspace token without `as_agent`, where
  no agent acts and `actor` is null. It names the token as task timeline
  entries do, `{"kind": "workspace_token", "id": <row id>}` (or
  `{"kind": "oauth", "id": <connection id>}` for an OAuth connection,
  K107), never its value or prefix. Every other change has no `credential`
  key. Approving an OAuth connection publishes `workspace_token.issued`, and
  revoking it `workspace_token.revoked`, with the client's name as the
  subject's name.
