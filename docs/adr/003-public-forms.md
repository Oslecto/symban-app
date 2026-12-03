# ADR-003: Public forms

- **Status:** Accepted
- **Date:** 2026-11-09
- **Card:** K135 (approvals #53 and #55, answered by the owner on 2026-11-09); built in K135.1 and K135.2
- **Builds on:** [ADR-002](002-integrations.md) (the integration, its actor, its deliveries and worker)

## Context

ADR-002 lets an external tool create tasks by signing its deliveries with a
secret. A public form has no such tool: anyone with a link fills a page
Symban hosts, often inside another site's iframe. There is no secret to
check and no session to protect, so the trust model is different and needs
its own record: who may send, how spam is kept out, what a stranger's text
can do on a private board, and what a third party (Cloudflare) sees.

## Decision

A public form is an Integration with preset `form` (K135.1). Its page is
`GET/POST /f/<public_id>/` (K135.2); `?embed=1` hides the Symban brand for an
iframe. Everything ADR-002 says about the actor (the integration is the
author), deliveries (dedupe and log), the worker and "no raw body kept"
holds. On top of it:

1. **Destination is triage, never an agent.** Tasks land in the form's
   column (Backlog by default) and the database refuses an assignee on a
   form (`integration_form_matches_preset`), so nothing a stranger sends
   starts an agent or fires an outgoing webhook.
2. **Answers are literal text.** The domain escapes Markdown in every
   answer before it reaches the description (`escape_markdown`), so no
   image (tracking pixel), heading, link syntax or HTML renders.
3. **Cloudflare Turnstile, checked on the server.** The page shows the
   widget (action `public-form`); `captcha_gateway` asks `siteverify` with
   our secret and checks `success`, `hostname` and `action`, in at most 3 s.
   No answer, or one it cannot read, **fails closed**: the sending is
   refused ("our error") and nothing is recorded. The keys are per instance
   (`TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY`). Without both, every form
   has status `needs_spam_check` and its page answers 503: production never
   takes unchecked requests. Development defaults to Cloudflare's
   always-pass test keys; production refuses to boot with any of
   Cloudflare's test secrets (`prod.py`, `test_prod`): with one, every
   check passes and the hostname and action are not checked.
4. **Two caps, both checked before Cloudflare is asked.**
   - **Per connection, in the Redis that already exists:** 5 sendings per
     10 minutes per connection and form, in a fixed window of the
     `ratelimit` cache (Django's `RedisCache` on `REDIS_URL`; per-process
     memory without it). Every POST counts, refused or not, so one sender
     cannot flood the spam check. A connection is
     `HMAC(SECRET_KEY, public_id + IP)`, an IPv6 address taken as its /64
     (anyone with IPv6 owns a whole /64 to rotate through): the IP is never
     stored in clear, in the cache, the database or a log.
   - **Per form, in the database:** 100 accepted deliveries an hour. Only
     sendings that passed the spam check count, so junk from any number of
     connections can never close the form to real people (review of #228:
     counting every POST let 4 IPv4 addresses, or one IPv6 machine, close a
     form for an hour). Spam good enough to pass Turnstile can still fill
     the hour: it is also spam in triage, and switching the form off and on
     does not reset it.
   - With Redis down the per-connection cap is skipped (a warning is
     logged); the per-form cap still holds.
5. **A refused sending writes no row.** Unknown link (404), switched off
   (410), not ready (503), body declared over 64 KB (413, never read),
   another site's `Origin` (403), too many (429), an expired or forged page
   (422), wrong answers (422) and a failed spam check (422) only answer the
   page. Spam checks failed and "too many" bump a counter (hourly buckets
   kept a day) that `list_integration_deliveries` shows as
   `blocked_last_24h`.
6. **No CSRF cookie; a signed page token instead.** In a third-party
   iframe Safari blocks the CSRF cookie, and there is no session to ride
   on, so the view is `csrf_exempt`. What stands in for it: the GET signs a
   random nonce with the form's id and a timestamp (`TimestampSigner`, valid
   2 h) without writing anything; the POST must carry it, its `Origin`
   header, when present, must be this site's, and Turnstile must vouch for
   it. A POST with no `Origin` (not a browser) still needs the other two.
7. **The same page sent twice is one task.** The delivery key is
   `sha256(nonce)`, unique per integration (ADR-002, item 3). It is checked
   before Turnstile (whose token is single-use, so a double click would
   otherwise fail its second check) and again by the insert; a replay
   answers "Request sent" like the first and changes nothing.
8. **Framing only where allowed.** Every response of the page carries
   `Content-Security-Policy: frame-ancestors <the form's embed_origins>`,
   or `'none'` when it lists none (and on the 404). `X-Frame-Options` is
   dropped on this view (`xframe_options_exempt`): it cannot name a list of
   sites.
9. **Nothing personal in logs.** No log line or Sentry event carries an
   answer, an email or an IP (tested); Cloudflare gets the token, our secret
   and the sender's IP, which its widget already saw in the browser.

### Client IP

Railway documents one header for the client's address: "`X-Real-IP` for
identifying client's remote IP" ([Railway: public networking, specs and
limits](https://docs.railway.com/networking/public-networking/specs-and-limits));
staff answers on the Railway Help Station add that the edge overwrites any
copy the client sent. Its `X-Forwarded-For`
handling is not documented and staff answers contradict each other, so the
app does not read it. Production reads `HTTP_X_REAL_IP`
(`CLIENT_IP_HEADER`, overridable); with no header configured, or the header
absent, the socket's peer (`REMOTE_ADDR`). If the header ever holds a list,
the last hop (the one the proxy added) is used. If a CDN is put in front of
Railway, `X-Real-IP` becomes the CDN's address: every sender would share one
connection limit (5 per 10 minutes per form) until `CLIENT_IP_HEADER` points
at the CDN's client header.

### Parity (ADR-001)

Opening and sending a form (`integrations.open_form`,
`integrations.send_form`) are not capabilities of a person or an agent: they
are a page served to anyone with the link, like the inbound webhook
(`ingest_delivery`). They are listed in ADR-001's Exceptions and in the
parity gate; an agent creates tasks with `create_task`. Configuring a form
has its tools (`create_integration`, `update_integration`,
`set_integration_enabled`, `list_integration_deliveries`).

## Risks accepted

- **Spam that passes Turnstile lands in triage.** It is a task in Backlog
  with no agent: a person deletes it. Limits cap the volume.
- **The link is public.** Anyone who has it can send; switching the form
  off answers 410 at once.
- **A bare URL in an answer is still a link.** Escaping stops Markdown link
  syntax, but the renderer's linkify still turns `https://…` or `www.…`
  into a link, as it does in every description and comment. Kept on
  purpose: the link opens in a new tab with `rel="noopener noreferrer"`
  (nh3), never loads anything by itself (no image, no preview), and only the
  board's members see it, who also see the "From:" line. Turning linkify
  off only for form tasks needs the task to remember where its description
  came from, in every place that renders it, for little gain: the same
  stranger can write the URL with spaces and a member would still copy it.
  Revisit if forms become a phishing channel.
- **A dependency on Cloudflare.** If it is down, forms refuse requests
  (fail closed) until it is back; the rest of Symban is unaffected.

## Alternatives considered

- **A separate `forms` app and table**: duplicates the actor, dedupe and
  log of ADR-002.
- **The form posting to `/hooks/` with a secret in the page**: the secret
  is public the moment the page is.
- **hCaptcha**: its no-challenge mode is paid and its image challenges hurt
  accessibility. **reCAPTCHA**: Google tracking and a paid quota. **Rate
  limit and a honeypot only**: distributed spam passes.
- **Counting per IP in the database**: every spam attempt becomes an
  INSERT. **django-ratelimit**: a new library for twenty lines.
- **The content's hash as the delivery key**: two people sending "it does
  not work" would become one task.
- **Reading `X-Forwarded-For`**: Railway does not document how it treats a
  client's own value; `X-Real-IP` is the documented header.

## Consequences

- (+) A form works on a link or inside a customer's site with no code to
  host, and lands in the same triage, log and worker as any integration.
- (−) Production needs two more variables (`TURNSTILE_SITE_KEY`,
  `TURNSTILE_SECRET_KEY`) before any form takes requests.
- (−) The Redis that only carried live-board signals now also holds the
  per-connection limit; without it that limit is per process (and skipped
  when Redis is down), while the per-form cap stays in the database.
