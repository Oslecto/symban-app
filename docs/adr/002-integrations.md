# ADR-002: Integrations (inbound webhooks that create work)

- **Status:** Accepted
- **Date:** 2026-11-09
- **Card:** K134 (approval request #52, approved by the owner on 2026-11-09)
- **Amends:** [ADR-001](001-botfirst.md), decision item 5

## Context

ADR-001 ruled out inbound webhooks so that agents would have exactly one
write path: MCP. External tools such as Sentry, GitHub or Typeform do not
speak MCP and do not run our code: all they do is send a signed `POST` to a
URL. Today, turning a Sentry issue into a task needs a bridge someone has to
host (a server holding an MCP token that translates the payload), which
almost nobody will build.

## Decision

Symban accepts inbound webhooks **only** as an *Integration*, a resource of
a board, with:

1. **Its own identity.** A new actor kind, `integration`, on the timeline.
   Never a person, never an agent, never the credential of whoever set it
   up. An integration is not assignable, gets no dispatch and cannot be named
   in `as_agent`, so no MCP token can pose as "Sentry".
2. **A secret per integration.** An HMAC-SHA256 of the raw body in a header
   the preset names (the default), or a `symh_` token in
   `Authorization: Bearer`. Compared in constant time. With no secret the
   integration accepts nothing ("Needs secret").
3. **Persisted idempotency.** Each delivery has a key (the provider's
   delivery id from a header or the body; failing that, the sha256 of the
   body), written with `UNIQUE(integration, key)` before the effect, in the
   same transaction (`CLAUDE.md`, "Idempotency"). A redelivery has no effect.
4. **No raw body kept or logged.** Only the fields the mapping extracts are
   stored, and they are cleared from the delivery once applied. The body,
   the signature, the secret and the token never reach a log or Sentry
   (`symh_` joins the scrubbing in `core/observability.py`).
5. **Limits.** A body of at most 256 KB (413), at most 60 deliveries a
   minute per integration (429 with `Retry-After`), `application/json` only.
   The 60 count only deliveries that passed the signature, checked after
   it, so a sender without the secret cannot block the provider; refused
   deliveries are logged up to their own cap of 60 a minute (K134.3 review).
6. **Closed scope.** An integration only creates tasks, comments, moves them
   between columns of its own board (closing, reopening and, from K326.4, a
   "Move to column" rule, forward only) and assigns them; an email integration
   also attaches the email's files to its task (K136.2). It reads nothing,
   deletes nothing and never touches agents, tokens or boards. Its effects
   go through the same use cases as the UI and MCP (`create_task`,
   `add_comment`, `move_task`, `assign_task`) with the integration as actor.
7. **Agents stay on MCP.** An agent that posts to an integration's URL
   creates a task authored by the integration ("Sentry"), not by itself, so
   it gains nothing over MCP.

The mapping from payload to task is a template made of JSON paths
(`{data.issue.title}`), rendered by a pure function: no expressions, no
filters, no `eval`, no template engine.

## Parity (ADR-001, item 3)

Configuring an integration (create, list, edit its mapping and rules, turn it
on or off, preview a mapping, list its deliveries) is a use case with an MCP
tool, like any other capability.

**New exception: integration secrets are UI-only.** Generating, pasting or
rotating an integration's secret or token has a use case but no MCP tool,
for the reason MCP tokens and webhook secrets are UI-only (ADR-001,
"Exceptions"): MCP never issues a credential. The exception is listed in
ADR-001 and in the parity gate.

Receiving a delivery is not a capability of a person or an agent: it is a
protocol, like `admit_client_registration` (ADR-001, K107), and has no tool.

## Consequences

- (+) Sentry, GitHub and forms create tasks with no bridge to host;
  deduplication and grouping ("Group by") come built in.
- (−) A new public surface with no session: it needs the rate limit, the
  body limit, scrubbing and a test proving the secret never reaches a log.
- (−) The new actor kind changes `Activity` (a migration on its constraint)
  and how the timeline renders an author.
- (−) The signature covers the body only, not the delivery id nor a time
  (GitHub's model): a captured body and signature can be replayed with a new
  delivery id, or unchanged after the 7-day dedupe window. None of the
  provider presets offers better (K134.4): Sentry, GitHub, Typeform and
  Tally sign the body only, and Sentry's `Sentry-Hook-Timestamp` header is
  not part of what it signs, so checking it adds nothing. A signed
  timestamp for the generic preset is a contract change of its own,
  tracked as K138.
- (−) The HMAC secret is stored in clear (it is needed to recompute the
  signature), as `whsec_` webhook secrets already are. A token is stored
  only as a hash.

## Alternatives considered

- **An agent plus a bridge over MCP** (what exists today): everyone hosts
  code to translate Sentry into MCP calls, with no deduplication. This is
  what the owner asked to remove.
- **Polling each vendor's API**: one OAuth connector per vendor, delay,
  quotas and third-party credentials stored here. Useless for forms and
  generic JSON.
- **Zapier / Make**: a paid third party in the middle. Out of scope.
- **One anonymous webhook per board** (Jira Automation style): the timeline
  would lie about the author, and there is no deduplication.
- **A dedicated Agent as the actor**: no migration, but any MCP token could
  act `as_agent` "Sentry", and it would be an assignable agent.

## Email (K136)

Email to a board is an integration preset, `email`, not a model of its own:
the same identity, deliveries (deduplication and log) and grouping.

- Resend receives on the subdomain `in.symban.app`, in the **same Resend
  account** as password reset (the owner, approval requests #54 and #55). Its
  quota is not handled in code nor shown to people: Resend warns the owner
  near the limit, and the plan is upgraded then.
- One endpoint, `POST /hooks/email/resend/`, takes Resend's `email.received`
  webhook (metadata only), signed the Svix way (`svix-id`, `svix-timestamp`,
  `svix-signature`: an HMAC-SHA256 of `id.timestamp.body` with the
  `whsec_` secret, at most five minutes off), checked with the standard
  library only. `RESEND_INBOUND_API_KEY` and `RESEND_INBOUND_WEBHOOK_SECRET`
  turn it on; without both, receiving is off (`check --deploy` says so).
- Each integration has its own address, `<slug>-<token>@in.symban.app`: the
  token (10 characters, about 50 bits) is its credential, looked up alone
  (the slug is cosmetic), created and changed from the UI only (ADR-001).
- Only allowed senders (addresses or `@domain`; none by default) are taken.
  The webhook's `from` is not authenticated, so the worker (K136.2) reads
  the email from Resend's Receiving API and requires its `authentication`
  to show **DKIM or DMARC `pass`** (Resend computes both on its receiving
  server; its DKIM `pass` means a signature by the From's own domain), then
  checks the From it read against the allowed senders again. SPF alone is
  not enough: it vouches for the envelope sender, which anyone sets to a
  domain of their own while the From names an allowed sender. No result
  (an older email) is refused. A refused email is logged with its sender
  and subject, never answered (no bounce).
- Deduplicated by the Message-ID; a reply in the thread (In-Reply-To, then
  References) comments on its task, or follows `on_grouped_done` when the
  task is done (K136.2). Subject and body go in as literal text (Markdown
  and HTML never render; an HTML-only email is read as text); up to five
  attached files of at most 5 MB, of the types tasks accept, become the
  task's, the rest is named in the text. Its tasks are never assigned: no
  agent is started by email.

## Delivery

Built in phases under K134: configuration and MCP tools (K134.1), the
`integration` actor (K134.2), the endpoint, deduplication and worker
(K134.3), the Sentry, GitHub Issues, Typeform and Tally presets (K134.4) and
the UI (K134.5). Email (K136) in three: the endpoint, its filters and its
configuration (K136.1), the worker that reads the email (K136.2) and the
UI (K136.3).
