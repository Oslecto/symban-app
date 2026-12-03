# Integrations: the inbound webhook

An *integration* lets an external tool (Sentry, GitHub, a form, any JSON
sender) create tasks on a board by posting to a URL
([ADR-002](adr/002-integrations.md)). Agents never use it: they talk to
Symban through MCP ([mcp.md](mcp.md)). This page is the contract of the
endpoint (K134.3) and of its presets (K134.4).

## The integrations page

A board's settings → Integrations (`/b/<id>/settings/integrations/`, K134.5,
K418) lists the board's integrations with their status (On, Needs secret,
Off), last delivery and a one-click Turn on/off. "New integration" picks a
preset, a name (the author on the timeline) and the board's column new
tasks go to. Each integration has its page (`.../integrations/<id>/`) with
four tabs. The old `/integrations/<id>/` answers 301; `/integrations/`
answers 302 to the board asked for (`?board=`), else the last opened, else
the first one the person opens; someone who opens no board goes to My
boards (302).

- **Connect**: the URL, and the secret. Sentry's Client Secret is pasted;
  the other presets generate one, shown once (the response is `no-store`)
  and never again. Rotating or replacing it asks first, and the old one
  stops working at once.
- **Mapping**: the templates, the agent new tasks go to, and a live preview
  on an example delivery (`preview_integration`; the example is not stored).
- **Rules**: what each action value does (generic JSON: the Event field and
  a row to add a rule; "Move to column" on any rule, K326.4), the closing
  column and what a delivery does when its group's task is done.
- **Deliveries**: the last 7 days (`list_integration_deliveries`), without
  bodies.

Everything but the secret is also an MCP tool (docs/mcp-parity.md).

## Endpoint

```
POST /hooks/<public_id>/
Content-Type: application/json
```

`public_id` (`ig_…`) is random and is the integration's only identifier in
the URL. A person sets the secret on the integrations page (UI-only:
ADR-001, "Integration secrets"); until then the integration accepts nothing.

### Authentication

One of, as the integration's secret was set:

- **HMAC** (the default): the HMAC-SHA256 of the raw body, keyed with the
  secret, in the preset's header and encoding (see [Presets](#presets)). For
  the generic JSON preset: `X-Symban-Signature: sha256=<hex>`.
- **Bearer token**: `Authorization: Bearer symh_…`.

Both are compared in constant time. A wrong or missing signature is `401`
and shows in the delivery log as `rejected`.

### Answers

Checked in this order; nothing is applied unless the answer is `202`.

| Status | Body | When |
| --- | --- | --- |
| `202` | `{"status": "accepted"}` | Recorded; a worker applies it right after. |
| `200` | `{"status": "duplicate"}` | The same delivery again: nothing happens (see Idempotency). |
| `404` | `{"error": "No integration at this URL."}` | Unknown `public_id`. |
| `410` | `{"error": "This integration is off or has no secret yet."}` | Turned off, or no secret set. |
| `413` | `{"error": "The body must be at most 256 KB."}` | `Content-Length` over 256 KB (refused before the body is read), or a body longer than that. |
| `415` | `{"error": "Send a JSON object or array as application/json."}` | Another content type (checked before the body is read). |
| `401` | `{"error": "Signature does not match."}` | Bad signature or token. |
| `429` | `{"error": "Too many deliveries in the last minute; retry later."}` | 60 accepted deliveries in the last minute. Only deliveries that passed the signature count, and it is checked after the signature, so a sender without the secret can never block the provider. `Retry-After: 60`. |
| `415` | (same as above) | A signed body that is not a JSON object or array. |
| `405` | | Not a `POST`. |

Messages are always Symban's own text, never echoed from the request.

A `401` and a signed body that is not JSON are logged as `rejected`
deliveries, at most 60 a minute per integration: past that the request is
still refused, just not logged, so a flood of forged requests writes a
bounded number of rows and never affects signed deliveries.

### Idempotency

Each delivery has a key: the provider's delivery id, from the header or
body field the preset names (generic JSON: the `X-Request-Id` header; see
[Presets](#presets)), or, without one, the sha256 of the body. The key is unique per integration and recorded before anything is
applied, so a redelivery answers `200 duplicate` and only counts a replay.
Deliveries are kept 7 days, so the body-hash window is 7 days: send
`X-Request-Id` when two identical bodies are two events.

**Limit: the signature covers the body only.** The delivery id header and
the time are not signed, as with GitHub's webhooks. Someone who captures one
valid body and its signature can replay it with a new `X-Request-Id` (a new
task each time), or replay it unchanged after the 7 days. Keep the secret,
the signatures and the bodies out of logs on the sending side, and rotate
the secret if one leaks.

**No timestamp window (K134.4 decision).** None of the provider presets
signs a time: Sentry, GitHub, Typeform and Tally sign the body only.
Sentry sends `Sentry-Hook-Timestamp`, but it is not part of the signed
content, so anyone replaying a body can set it to now: checking it would
add no protection. For those presets the replay guard is the provider's
own delivery id, deduplicated for 7 days. A signed timestamp
(`t=<unix>,v1=<hmac(t.body)>`) for the generic preset would change its
contract for every sender; it is tracked as its own card (K138).

If the integration is turned off after a delivery was accepted but before
the worker applied it, the delivery is marked `failed` ("The integration was
turned off before this delivery was applied.") and nothing changes.

### What happens

A delivery about a resource its preset does not act on (a GitHub `ping`,
a Sentry `installation`) or whose action has no rule is accepted (`202`, so
the provider does not retry it) and logged as `ignored`. Otherwise its
action (see [Action rules](#action-rules)) decides. For `create`, the only
action of presets without rules, the worker creates a task in the integration's column, authored by the
integration (its name on the timeline, with the "Integration" tag), and
assigns the integration's agent if it has one (that agent's webhook is
notified as for any assignment). With "Group by", a delivery whose group
already has an open task comments on it instead ("New occurrence: …"); a
closed task (in the integration's closing column or the board's last one)
is reopened (moved back, with a comment) or, if the integration says `new`,
replaced by a new task; an archived or deleted task is always replaced.

Text from an integration (every preset, email included) never mentions
anyone (K115.2): a token like `@[Name](agent:ID)` in a title, description
or comment stays plain text. It is neither checked nor recorded as a
mention, so a token that names nobody never fails the delivery.

### What is kept

Never the body, the headers or the signature. A delivery keeps only the
title, description and group the mapping extracts, and the action with
the action value it carried, and drops them once applied. The log (`list_integration_deliveries`, and the integration's page
in K134.5) shows each delivery's status, what it did and why it was refused.
A daily sweep deletes deliveries older than 7 days and each integration's
rejected deliveries beyond the 50 newest.

## Presets

A preset fixes how deliveries are signed and keyed, which deliveries are
acted on, and the starting mapping and action rules (the mapping and the
rules can be edited afterwards). Every field below was checked against the
provider's own documentation (links), and the tests run each provider's
documented example payload with a real signature
(`apps/integrations/payloads/`).

| Preset | Signature header | Value | Secret | Delivery id | Acts on |
| --- | --- | --- | --- | --- | --- |
| `generic_json` | `X-Symban-Signature` | `sha256=<hex>` | Symban-generated (`symh_…`) | header `X-Request-Id` | every delivery |
| `sentry` | `Sentry-Hook-Signature` | `<hex>` (no prefix) | the integration's Client Secret, pasted | header `Request-ID` | `Sentry-Hook-Resource: issue` |
| `github_issues` | `X-Hub-Signature-256` | `sha256=<hex>` | the webhook's secret | header `X-GitHub-Delivery` | `X-GitHub-Event: issues` |
| `typeform` | `Typeform-Signature` | `sha256=<base64>` | the webhook's secret | body `event_id` | every delivery |
| `tally` | `Tally-Signature` | `<base64>` (no prefix) | the webhook's signing secret | body `eventId` | every delivery |

All are an HMAC-SHA256 of the raw body. Sources:
[Sentry webhooks](https://docs.sentry.io/organization/integrations/integration-platform/webhooks/)
and [issue webhooks](https://docs.sentry.io/organization/integrations/integration-platform/webhooks/issues/),
[GitHub: validating deliveries](https://docs.github.com/en/webhooks/using-webhooks/validating-webhook-deliveries)
and [issues event](https://docs.github.com/en/webhooks/webhook-events-and-payloads#issues),
[Typeform: secure your webhooks](https://www.typeform.com/developers/webhooks/secure-your-webhooks/)
and [example payload](https://www.typeform.com/developers/webhooks/example-payload/),
[Tally webhooks](https://tally.so/help/webhooks).

Tally is the weakest: its documentation describes the header as "a SHA256
hash of the payload" and its sample computes the HMAC over
`JSON.stringify` of the parsed body, not over the raw bytes; we check the
raw body, which is the same bytes as long as Tally posts that compact
JSON. None of the four signs a time (see [Idempotency](#idempotency)).

| Preset | Title | Description | Group by |
| --- | --- | --- | --- |
| `sentry` | `{data.issue.shortId}: {data.issue.title}` | `{data.issue.culprit}` and `{data.issue.web_url}` | `{data.issue.id}` |
| `github_issues` | `{repository.name}#{issue.number}: {issue.title}` | `{issue.body}` and `{issue.html_url}` | `{repository.full_name}#{issue.number}` |
| `typeform` | `{form_response.definition.title}: new response` | `{@answers}` and `{form_response.response_url}` | none |
| `tally` | `{data.formName}: new response` | `{@answers}` | none |

`{@answers}` is the one template helper: a form response as one
`Question: answer` line per answer (Typeform: the question titles of
`definition.fields`; Tally: each field's label, chosen options by their
text, yes/no for checkboxes, files by name and link). Unanswered fields
are left out.

### Public form (`form`, K135)

A public form is not a webhook: anyone with its link fills a form Symban
hosts at `/f/<public_id>/` (`?embed=1` for an iframe, without the Symban
brand) and each request becomes a task. It has no secret (status `on` as
soon as it is created, or `needs_spam_check` while the instance has no
Cloudflare Turnstile keys) and its URL under `/hooks/` answers 404. How it
keeps spam out (Turnstile, rate limit, a signed page token instead of CSRF,
frame-ancestors) is [ADR-003](adr/003-public-forms.md).

It starts as a generic request form, every text editable with
`update_integration`'s `form`:

| Part | Default |
| --- | --- |
| `title` | Send us a request |
| `intro` | Tell us what you need. The team reads every request and replies by email. |
| `success` | Thanks! The team will reply by email. |
| `subject` | Subject: always required; it becomes the task's title (one line, at most 200 characters) |
| `details` | Details: long text (at most 5000), optional |
| `email` | Your email: required |
| `fields` | one extra: What is it about? (choice: A question, A change or new feature, Access or account, Something else), optional |
| `embed_origins` | none: only the link works |
| `group_repeats` | false: each request is a task |

Extra fields (at most 8) are `short_text` (200), `long_text` (5000),
`email` (254) or `choice` (1 to 20 options); labels are at most 60
characters and must differ, ignoring case. A site allowed to embed the
page is `https://host[:port]` (`http` only for `localhost`/`127.0.0.1`).

Its mapping is fixed, not templates: the subject is the title; the
description is the details, one `Label: answer` paragraph per answered
extra and `From: <email>`. Strangers write it, so every answer is escaped
and shows as typed: Markdown and HTML never render (a bare URL is still
linked, as anywhere in Symban). With `group_repeats`, a request with the
same email and subject as an open one comments on it. Its tasks are never
assigned to an agent (the database refuses it), so nothing starts on its
own: point it at a triage column such as Backlog.

### Email (`email`, K136)

An address on `in.symban.app` whose emails become tasks, without mapping
anything. Resend receives the email (the same account as password reset;
[ADR-002](adr/002-integrations.md#email-k136)) and posts its metadata to
`POST /hooks/email/resend/`; the worker reads the body (K136.2).

- **Address:** `<slug>-<token>@in.symban.app`, e.g.
  `grafana-alerts-k7m2q9xd4r@in.symban.app`. The slug is the name, for
  people to read, built from the current name (it is not stored). After a
  rename, the address the page shows and the one MCP shows masked
  (`<slug>-••••@in.symban.app`) start with the new name, and an address
  with an earlier name keeps working: only the token after the last hyphen
  is looked up (K153). The token is the integration's credential: a person
  creates it, and changes it on the Address tab ("Change address": every
  copy of the old token, under any name, stops working at once). Until
  then the status is "Needs address".
- **Senders:** `allowed_senders` lists full addresses and `@domain`s (a
  domain does not cover its subdomains); empty means nobody, unless
  `accept_any` says anyone with the address. An email from anyone else is
  logged as rejected ("The sender is not allowed.") with its sender and
  subject, and never answered.
- **Deduplication:** by the email's Message-ID (else Resend's email id); a
  message sent again, or a webhook Resend delivers twice, counts as a replay.
  An email to two integrations is one delivery for each.
- **Answers:** 200 with `{accepted, duplicates, rejected, unmatched}` once
  recorded (refusals too, so Resend does not retry); 401 for a Svix
  signature that does not match or is more than five minutes off, 400 for
  a malformed event, 413 over 256 KB, 404 when receiving is off (no
  `RESEND_INBOUND_API_KEY` and `RESEND_INBOUND_WEBHOOK_SECRET`).
- Its tasks are never assigned: no agent is started by email.

**Setting it up (once, in the Resend account that sends password reset):**
add the domain `in.symban.app` with Receiving on and Sending off; in the
DNS, an MX record for `in` and the DKIM TXT record `resend._domainkey.in`,
both from Resend's panel; a webhook to `https://symban.app/hooks/email/resend/`
for `email.received` (its signing secret is `RESEND_INBOUND_WEBHOOK_SECRET`);
and a Full access API key (`RESEND_INBOUND_API_KEY`: reading received email
is not "Sending access"). Both variables go on the web and the worker
service.

### Action rules

Sentry and GitHub send one delivery per change of an issue, with the change
in `action`. A generic JSON integration reads its action from the payload
path in its **Event field** (`action_path`, K326.4), like `event`; with the
field empty every delivery creates, as before. The integration's rules map
each value to what it does:

| Action | What it does to the group's task |
| --- | --- |
| `create` | A new task; with a live group task, a "New occurrence" comment, or reopens it if closed (`on_grouped_done`) |
| `comment` | A comment naming the event (`Assigned: <title>`) on the open task |
| `close` | Moves the open task to the closing column (`close_column`, by default the board's last column), with a comment (`Resolved: <title>`) |
| `reopen` | Moves a closed task back to the integration's column, with a comment (`Unresolved: <title>`) |
| `{"move_to": <column id>}` | **Move to column** (K326.4): moves the task to that column of the board, only forward, with a comment (`agent_connected on 2026-11-22 16:00 UTC`); needs Group by |
| `ignore` | Nothing |

A move goes forward by the columns' current order on the board (a renamed or
new column needs no change to the rules):

- a task in an earlier column moves, logged as `moved`;
- a task already in that column or past it stays (`ignored`, "Already at or
  past <column>"), so events arriving out of order end in the furthest
  column, and a person's own move forward is never undone;
- a group without a task (never created, or deleted) gets one created
  directly in that column, with the integration's mapping and assignee;
- an archived task stays archived (`ignored`): archiving is the board's
  decision;
- a column removed from the board fails the delivery ("The rule's column
  no longer exists.").

The "closed" of Group by does not apply to a move. A redelivery with the
same `X-Request-Id` is a `duplicate`, so a task moved back by hand is only
moved again by a new event.

A value without a rule is ignored. An action the task's state makes moot
(close a closed task, comment with no open task) is logged as `ignored`
with the reason; nothing changes.

| Preset | Default rules |
| --- | --- |
| `sentry` | `created` → create, `resolved` → close, `unresolved` → reopen, `assigned` → comment, `archived` → comment |
| `github_issues` | `opened` → create, `edited` → comment, `closed` → close, `reopened` → reopen (others, like `labeled`, are ignored; comments are the separate `issue_comment` event, not acted on) |

Edit them on the Rules tab or with `update_integration` (`action_path`,
`action_rules`, `close_column_id`); `preview_integration` says which rule a
sample triggers (`rule`: action, event, `move_to`). The
closing column cannot be the integration's own column: a task closed into
the column it starts in would still read as open.

## Example

```sh
SECRET='symh_…'  # shown once when generated  # pragma: allowlist secret
URL='https://symban.example/hooks/ig_…/'
BODY='{"title": "Disk full on db-1", "description": "92% used"}'
SIG="sha256=$(printf '%s' "$BODY" | openssl dgst -sha256 -hmac "$SECRET" -hex | sed 's/^.* //')"

curl -sS -X POST "$URL" \
  -H 'Content-Type: application/json' \
  -H "X-Symban-Signature: $SIG" \
  -H 'X-Request-Id: alert-4711' \
  --data-binary "$BODY"
# {"status": "accepted"}  (202); the same command again: {"status": "duplicate"} (200)
```

Sign exactly the bytes you send (`--data-binary`, not `--data`, which may
change them).

## Symban's own onboarding events (K326)

Symban sends its own onboarding events to an integration the same way any
outside system would (K326, option D): a signed POST to the public URL of a
generic JSON integration. It has no internal privilege. The integration
creates the card and moves it with its own rules.

- **Configuration** (web and worker services): `ONBOARDING_EVENTS_URL`, the
  integration's URL (`https://<host>/hooks/<public_id>/`; plain http is
  accepted only for localhost), and `ONBOARDING_EVENTS_SECRET`, the
  integration's HMAC secret. Set both or neither. With neither, nothing is
  recorded, so turning the events on later does not send old ones.
  `check --deploy` warns when only one is set (`lifecycle.W001`) or when
  the URL is plain http (`lifecycle.W002`). `INTERNAL_USER_IDS` lists the
  team's own people. Their sign-ups, and anyone who joins a workspace one
  of them owns, send nothing.
- **Events:**
  - `signup`: an external sign-up, recorded in the transaction that creates
    the account.
  - `agent_connected`: the workspace's first agent made its first MCP call
    (K326.6).
  - `first_card`: an agent of the workspace wrote on a card for the first
    time (K326.6).

  The two workspace milestones go to each person whose `signup` into that
  workspace was sent: the owner and the external people who joined it.
  Someone who joins a workspace that already reached a milestone gets it
  right after their `signup`, at the time of the sign-up. Each person gets
  each event at most once (`UNIQUE(person, kind)` in `apps/lifecycle`'s
  outbox). People who signed up before the events were turned on get none.
- **Request:** `POST`, `Content-Type: application/json`,
  `X-Symban-Signature: sha256=<HMAC-SHA256 of the body>`,
  `X-Request-Id: onb-<event>-<user_id>`. The request id is the dedupe key,
  so a retry is answered `duplicate`. Body:

  ```json
  {"event": "signup", "user_id": 42, "workspace": {"id": 7, "name": "Acme"},
   "email": "ana@example.com", "method": "public", "at": "2026-11-22T16:00:00+00:00"}
  ```

  `method` is `public` or `invite`. `at` is when the event happened, in UTC.
  Every event carries the same block about the person, so whichever event
  arrives first can create the card.
- **Sending:** the worker posts each event with a 5-second timeout.
  - `202` (accepted) or `200` (duplicate): the event is sent.
  - No answer, `429` or `5xx`: the event is tried again by the 10-minute
    sweep, which gives up after 8 attempts or 24 hours.
  - Any other status (`401`, `404`, `410`, `413`, `415`, and a `3xx`,
    which is never followed): the integration is misconfigured, so the
    event is marked `failed` and a warning is logged.

  Neither the body nor the email is ever logged. A `failed` event is not
  sent again; the person's later events carry the same block about them.
- **Onboarding board setup:** a generic JSON integration with:
  - Group by `{user_id}`;
  - Event field `event`;
  - rules `signup`, `agent_connected` and `first_card`, each set to
    **Move to column** on its stage (see [Action rules](#action-rules)).
    `signup` should also be a move, to the first column, rather than
    `create`: then the order in which events arrive does not matter.

The `signups` preset (K321) is retired: `create_integration` refuses it.
Existing rows keep it until deploy 2 (K331) removes them.
