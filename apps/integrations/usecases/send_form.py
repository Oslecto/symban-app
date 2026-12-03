import logging
from datetime import datetime
from typing import TYPE_CHECKING

from django.conf import settings
from django.db import transaction
from django.utils.timezone import now

from apps.integrations.domain.deliveries import Extracted
from apps.integrations.domain.exceptions import (
    FormClosed,
    FormFromAnotherSite,
    FormNotReady,
    FormTooLarge,
    RateLimitUnavailable,
    SpamCheckFailed,
    TooManySendings,
)
from apps.integrations.domain.form_sending import (
    FORM_LIMIT,
    MAX_FORM_BODY_BYTES,
    SENDER_LIMIT,
    BlockedReason,
    FormSending,
    FormSent,
    FormState,
    answers_from_post,
    same_origin,
    sender_key,
    submission_key,
)
from apps.integrations.domain.public_form import form_preview, parse_form, read_answers
from apps.integrations.domain.rules import Action, Triggered
from apps.integrations.gateways import (
    captcha_gateway,
    delivery_gateway,
    form_token_gateway,
    queue_gateway,
    ratelimit_gateway,
)
from apps.integrations.usecases._public_forms import find_form
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import Integration

logger = logging.getLogger(__name__)


# Not a capability of a person or an agent: sending the public form is a
# protocol anyone with the link speaks (ADR-003), like the inbound webhook.
# UI-only marks it as having no MCP tool on purpose; the parity gate lists
# it. An agent creates tasks with create_task.
@user_action(ui_only=True)
def execute(public_id: str, sending: FormSending) -> FormSent:
    """Take one sending of the public form at `public_id` (K135.2, ADR-003).

    Checked in order, and refused with no row written: an unknown link
    (FormNotFound), a form switched off (FormClosed) or without the spam
    check (FormNotReady), a body declared over 64 KB (FormTooLarge, never
    read), an Origin that is not this site (FormFromAnotherSite), the rate
    limit (TooManySendings: 5 per 10 minutes per connection and form, then
    100 accepted sendings an hour per form), a submission token too old, forged or of another
    form (FormPageExpired), the answers (InvalidFormAnswers), then
    Cloudflare Turnstile (SpamCheckFailed, or SpamCheckUnavailable: it
    fails closed). A turned-away sending only bumps a counter.

    The same page sent twice (a double click, a reload) is one delivery:
    its key is the hash of the page's token nonce, unique per integration,
    checked before the spam check (the Turnstile token is single-use) and
    again by the insert (DUPLICATE). An accepted sending is a delivery the
    K134 worker turns into a task in the form's column, with no agent.
    """
    integration, state = find_form(public_id)
    if state is FormState.CLOSED:
        raise FormClosed()
    if state is FormState.NOT_READY:
        raise FormNotReady()
    if sending.content_length is not None and sending.content_length > MAX_FORM_BODY_BYTES:
        raise FormTooLarge()
    if not same_origin(sending.origin, sending.own_origin):
        raise FormFromAnotherSite()
    at = now()
    _check_rate(integration, sending.client_ip, at)
    post = sending.read()
    key = submission_key(form_token_gateway.read(post.token, public_id))
    if delivery_gateway.has_key(integration.pk, key):
        delivery_gateway.count_replay(integration.pk, key)
        return FormSent.DUPLICATE
    form = parse_form(integration.form)
    answers = read_answers(form, answers_from_post(form, post.values))
    try:
        captcha_gateway.verify(post.captcha, sending.client_ip, sending.hostname)
    except SpamCheckFailed:
        _count_blocked(public_id, BlockedReason.SPAM_CHECK, at)
        raise
    extracted = Extracted.of(form_preview(form, answers), Triggered(Action.CREATE, ""))
    with transaction.atomic():
        delivery = delivery_gateway.insert_received(integration.pk, key, extracted)
        if delivery is None:
            delivery_gateway.count_replay(integration.pk, key)
            return FormSent.DUPLICATE
        queue_gateway.enqueue_apply(delivery.pk)
    return FormSent.SENT


def _check_rate(integration: "Integration", client_ip: str, at: datetime) -> None:
    """Two caps, both before Cloudflare is asked (ADR-003, item 4).

    Per connection (Redis): every POST counts, refused or not, so one
    sender cannot flood the spam check. Per form: only sendings that passed
    it, the accepted deliveries of the last hour (database), so junk from
    any number of connections can never close the form to real people
    (review of #228). With Redis down only the per-form cap holds."""
    public_id = integration.public_id
    try:
        sender = sender_key(settings.SECRET_KEY, client_ip, public_id)
        over = ratelimit_gateway.hit(SENDER_LIMIT, sender, at) > SENDER_LIMIT.limit
    except RateLimitUnavailable:
        logger.warning("Public form rate limit: Redis unreachable, per-sender limit skipped.")
        over = False
    if not over:
        accepted = delivery_gateway.count_since(
            integration.pk, at - FORM_LIMIT.window, limit=FORM_LIMIT.limit, rejected=False
        )
        over = accepted >= FORM_LIMIT.limit
    if over:
        _count_blocked(public_id, BlockedReason.TOO_MANY, at)
        raise TooManySendings()


def _count_blocked(public_id: str, reason: BlockedReason, at: datetime) -> None:
    """Best effort: a counter lost while Redis is down loses no request."""
    try:
        ratelimit_gateway.count_blocked(public_id, reason, at)
    except RateLimitUnavailable:
        logger.warning("Public form rate limit: Redis unreachable, blocked sending not counted.")
