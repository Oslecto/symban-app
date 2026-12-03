from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils.timezone import now

from apps.integrations.domain.deliveries import (
    MAX_BODY_BYTES,
    MAX_REJECTED_PER_WINDOW,
    RATE_WINDOW,
    Extracted,
    IncomingDelivery,
    parse_delivery_body,
)
from apps.integrations.domain.email import (
    DEFAULT_EMAIL,
    ReceivedEmail,
    address_token_of,
    email_key,
    logged_extract,
    parse_received_email,
    sender_allowed,
    svix_signature_matches,
)
from apps.integrations.domain.email_content import SENDER_NOT_ALLOWED
from apps.integrations.domain.exceptions import (
    DeliveryTooLarge,
    EmailReceivingOff,
    SignatureMismatch,
)
from apps.integrations.gateways import (
    delivery_gateway,
    inbound_email_gateway,
    integration_gateway,
    queue_gateway,
)
from apps.integrations.usecases._switched_on import switched_on
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import Integration

# Our reasons, never the email's text (ADR-002, item 4).
TURNED_OFF = "This integration is off."


class _Result(StrEnum):
    ACCEPTED = "accepted"
    DUPLICATE = "duplicate"
    REJECTED = "rejected"


@dataclass(frozen=True)
class EmailOutcome:
    """What one `email.received` event did: deliveries recorded, already
    recorded (the same Message-ID), refused, and recipients on our domain
    that are no integration's address (a changed or mistyped address)."""

    accepted: int = 0
    duplicates: int = 0
    rejected: int = 0
    unmatched: int = 0


# Not a capability of a person or an agent: Resend's inbound webhook
# (ADR-002, "Parity"), like ingest_delivery. UI-only marks it as having no
# MCP tool on purpose; the parity gate lists it.
@user_action(ui_only=True)
def execute(incoming: IncomingDelivery, read_body: Callable[[], bytes]) -> EmailOutcome:
    """Take one webhook of Resend Inbound (K136): the metadata of an email
    sent to `@in.symban.app`.

    Refused with nothing recorded: receiving email off on this deployment
    (EmailReceivingOff), a body over 256 KB (DeliveryTooLarge, before
    reading it when declared), a Svix signature that does not match or is
    more than five minutes off (SignatureMismatch), then a body that is not
    JSON (DeliveryNotJson) or not the documented event (InvalidInboundEmail).
    Any other event type is ignored.

    Each integration addressed (by the token of its address, in to, cc,
    bcc or forwarded-for) gets one delivery: rejected with our reason when
    it is off or the sender is not allowed (logged with the sender and the
    subject, up to MAX_REJECTED_PER_WINDOW a minute), else recorded as
    received under the Message-ID, or counted as a replay when that
    Message-ID is already there. A recorded delivery queues the worker
    (apply_email_delivery, once committed), which reads the email, checks
    its sender is authenticated and makes the task (K136.2). Nothing of the
    body is read here or logged.
    """
    if not inbound_email_gateway.is_configured():
        raise EmailReceivingOff()
    if incoming.content_length is not None and incoming.content_length > MAX_BODY_BYTES:
        raise DeliveryTooLarge()
    body = read_body()
    if len(body) > MAX_BODY_BYTES:
        raise DeliveryTooLarge()
    if not _signed(incoming, body):
        raise SignatureMismatch()
    received = parse_received_email(parse_delivery_body(body))
    if received is None:
        return EmailOutcome()
    addressed = (address_token_of(recipient) for recipient in received.recipients)
    tokens = {token for token in addressed if token is not None}
    found = integration_gateway.find_by_address_tokens(sorted(tokens))
    results = [_deliver(integration, received) for integration in found]
    return EmailOutcome(
        accepted=results.count(_Result.ACCEPTED),
        duplicates=results.count(_Result.DUPLICATE),
        rejected=results.count(_Result.REJECTED),
        unmatched=len(tokens) - len(found),
    )


def _signed(incoming: IncomingDelivery, body: bytes) -> bool:
    headers = incoming.headers
    return svix_signature_matches(
        inbound_email_gateway.webhook_secret(),
        msg_id=headers.get("svix-id", ""),
        timestamp=headers.get("svix-timestamp", ""),
        body=body,
        signatures=headers.get("svix-signature", ""),
        now=now(),
    )


def _deliver(integration: "Integration", received: ReceivedEmail) -> _Result:
    extracted = logged_extract(received)
    # Never None (only email integrations have an address); were it, the
    # default takes nobody's email.
    settings = integration_gateway.email_of(integration) or DEFAULT_EMAIL
    if not switched_on(integration):
        return _reject(integration.pk, TURNED_OFF, extracted)
    if not sender_allowed(received.sender, settings):
        return _reject(integration.pk, SENDER_NOT_ALLOWED, extracted)
    key = email_key(received.message_id, received.email_id)
    with transaction.atomic():
        delivery = delivery_gateway.insert_received(integration.pk, key, extracted)
        if delivery is None:
            delivery_gateway.count_replay(integration.pk, key)
            return _Result.DUPLICATE
        queue_gateway.enqueue_apply_email(delivery.pk)
    return _Result.ACCEPTED


def _reject(integration_id: int, reason: str, extracted: Extracted) -> _Result:
    """Log the refusal, up to MAX_REJECTED_PER_WINDOW a minute: a flood of
    email writes a bounded number of rows."""
    logged = delivery_gateway.count_since(
        integration_id, now() - RATE_WINDOW, limit=MAX_REJECTED_PER_WINDOW, rejected=True
    )
    if logged < MAX_REJECTED_PER_WINDOW:
        delivery_gateway.record_rejected(integration_id, reason, extracted)
    return _Result.REJECTED
