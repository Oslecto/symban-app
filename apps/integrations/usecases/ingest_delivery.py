from collections.abc import Callable
from typing import TYPE_CHECKING, NoReturn

from django.db import transaction
from django.utils.timezone import now

from apps.integrations.domain.deliveries import (
    MAX_BODY_BYTES,
    MAX_DELIVERIES_PER_WINDOW,
    MAX_REJECTED_PER_WINDOW,
    RATE_WINDOW,
    RETRY_AFTER_SECONDS,
    Extracted,
    IncomingDelivery,
    IngestOutcome,
    delivery_key,
    is_json_content_type,
    parse_delivery_body,
    provided_delivery_id,
)
from apps.integrations.domain.entities import (
    IntegrationStatus,
    Preset,
    Verification,
    integration_status,
    preview,
)
from apps.integrations.domain.exceptions import (
    DeliveryNotJson,
    DeliveryTooLarge,
    HookNotFound,
    HookOff,
    SignatureMismatch,
    TooManyDeliveries,
)
from apps.integrations.domain.rules import events_of, triggered_action
from apps.integrations.domain.verification import (
    PRESET_SIGNING,
    Signing,
    bearer_matches,
    signature_matches,
)
from apps.integrations.gateways import delivery_gateway, integration_gateway, queue_gateway
from apps.integrations.usecases._switched_on import switched_on
from core import spam_check
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.integrations.models import Integration


_NOT_WEBHOOKS = (Preset.FORM, Preset.EMAIL, Preset.SIGNUPS)


# Not a capability of a person or an agent: the inbound webhook protocol
# itself (ADR-002, "Parity"), like admit_client_registration. UI-only marks
# it as having no MCP tool on purpose; the parity gate lists it.
@user_action(ui_only=True)
def execute(
    public_id: str, incoming: IncomingDelivery, read_body: Callable[[], bytes]
) -> IngestOutcome:
    """Take one delivery for the integration at `public_id` (ADR-002).

    Checked in order, and refused with nothing applied: an unknown URL or
    a public form's, an email integration's or a sign-ups one's (HookNotFound), an integration off or without a secret (HookOff), a body
    declared over 256 KB (DeliveryTooLarge, before the body is read), a type
    other than JSON (DeliveryNotJson), the body read (DeliveryTooLarge again
    when it runs past the limit), a signature or token that does not match
    (SignatureMismatch), 60 accepted deliveries in the last minute
    (TooManyDeliveries: only authenticated deliveries count, so a sender
    without the secret cannot block the provider), then a body that is not
    a JSON object or array (DeliveryNotJson). A bad signature and a signed
    body that is not JSON are logged as rejected deliveries, with our reason
    only, up to MAX_REJECTED_PER_WINDOW a minute.

    An accepted delivery keeps only what the mapping extracts and the
    action its preset's rules give it (K134.4: a delivery about another
    resource, or with an action without a rule, is accepted and the worker
    marks it ignored), under its key (the provider's delivery id, from the
    header or body path the preset names, else the body's hash), and its
    job is queued on commit. A key already recorded is a redelivery: its replay
    count goes up and nothing else happens (DUPLICATE). The body is never
    stored nor logged.
    """
    integration = integration_gateway.find_by_public_id(public_id)
    # A public form (K135) is sent from Symban's own page, an email (K136)
    # through /hooks/email/resend/ and a sign-up (K321) by Symban itself,
    # never here.
    if integration is None or integration.preset in _NOT_WEBHOOKS:
        raise HookNotFound()
    _admit(integration, incoming)
    body = read_body()
    if len(body) > MAX_BODY_BYTES:
        raise DeliveryTooLarge()
    preset = Preset(integration.preset)
    signing = PRESET_SIGNING[preset]
    if not _verified(integration, signing, incoming, body):
        _reject(integration.pk, SignatureMismatch())
    _check_rate(integration.pk)
    try:
        payload = parse_delivery_body(body)
    except DeliveryNotJson as refused:
        _reject(integration.pk, refused)
    triggered = triggered_action(
        events_of(preset, integration.action_path),
        integration_gateway.action_rules_of(integration),
        incoming.headers,
        payload,
    )
    extracted = Extracted.of(
        preview(integration_gateway.mapping_of(integration), payload), triggered
    )
    key = delivery_key(provided_delivery_id(signing, incoming.headers, payload), body)
    with transaction.atomic():
        delivery = delivery_gateway.insert_received(integration.pk, key, extracted)
        if delivery is None:
            delivery_gateway.count_replay(integration.pk, key)
            return IngestOutcome.DUPLICATE
        queue_gateway.enqueue_apply(delivery.pk)
    return IngestOutcome.ACCEPTED


def _admit(integration: "Integration", incoming: IncomingDelivery) -> None:
    """The checks that need no body."""
    status = integration_status(
        enabled=switched_on(integration),
        preset=Preset(integration.preset),
        has_secret=integration.verification != "",
        spam_check_ready=spam_check.ready(),
    )
    if status is not IntegrationStatus.ON:
        raise HookOff()
    if incoming.content_length is not None and incoming.content_length > MAX_BODY_BYTES:
        raise DeliveryTooLarge()
    if not is_json_content_type(incoming.content_type):
        raise DeliveryNotJson()


def _check_rate(integration_id: int) -> None:
    """ADR-002, item 5, on authenticated deliveries only: checked after the
    signature, so a sender without the secret never spends the provider's
    budget (review of #222)."""
    since = now() - RATE_WINDOW
    recent = delivery_gateway.count_since(
        integration_id, since, limit=MAX_DELIVERIES_PER_WINDOW, rejected=False
    )
    if recent >= MAX_DELIVERIES_PER_WINDOW:
        raise TooManyDeliveries(RETRY_AFTER_SECONDS)


def _verified(
    integration: "Integration", signing: Signing, incoming: IncomingDelivery, body: bytes
) -> bool:
    if integration.verification == Verification.HMAC:
        given = incoming.headers.get(signing.header, "")
        return signature_matches(integration.secret, body, given, signing)
    return bearer_matches(integration.token_hash, incoming.headers.get("Authorization", ""))


def _reject(integration_id: int, refusal: SignatureMismatch | DeliveryNotJson) -> NoReturn:
    """Log the refusal (our message, never the request's) and raise it.
    Past MAX_REJECTED_PER_WINDOW in the last minute the refusal is no longer
    logged, only answered: a flood writes a bounded number of rows."""
    since = now() - RATE_WINDOW
    logged = delivery_gateway.count_since(
        integration_id, since, limit=MAX_REJECTED_PER_WINDOW, rejected=True
    )
    if logged < MAX_REJECTED_PER_WINDOW:
        delivery_gateway.record_rejected(integration_id, str(refusal))
    raise refusal
