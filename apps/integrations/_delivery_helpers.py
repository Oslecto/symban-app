"""Test helpers for inbound deliveries (K134.3): an integration that takes
deliveries, and the headers that sign a body for it."""

import base64
import hashlib
import hmac
import json

from django.utils import timezone

from apps.integrations.domain.deliveries import DeliveryStatus, Extracted
from apps.integrations.domain.email_content import SENDER_NOT_ALLOWED
from apps.integrations.domain.entities import PRESET_MAPPINGS, Preset
from apps.integrations.domain.rules import PRESET_EVENTS
from apps.integrations.factories import IntegrationFactory
from apps.integrations.models import Integration, IntegrationDelivery

SECRET = "symh_" + "h" * 43  # pragma: allowlist secret
TOKEN = "symh_" + "t" * 43  # pragma: allowlist secret


def on_integration(**fields: object) -> Integration:
    """An integration that is on and has an HMAC secret; `fields` override."""
    return IntegrationFactory.create(
        **{"verification": "hmac", "secret": SECRET, "secret_set_at": timezone.now(), **fields}
    )


def token_integration(**fields: object) -> Integration:
    """An integration that is on and checks a bearer token."""
    return IntegrationFactory.create(
        verification="token",
        token_hash=hashlib.sha256(TOKEN.encode()).hexdigest(),
        secret_set_at=timezone.now(),
        **fields,
    )


def body_of(payload: object) -> bytes:
    return json.dumps(payload).encode()


def signature(body: bytes, secret: str = SECRET) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def signed_headers(body: bytes, request_id: str | None = None) -> dict[str, str]:
    headers = {"X-Symban-Signature": signature(body)}
    if request_id is not None:
        headers["X-Request-Id"] = request_id
    return headers


def preset_integration(preset: str, **fields: object) -> Integration:
    """An integration of a provider preset, on and with an HMAC secret, as
    create_integration makes it: the preset's mapping and action rules."""
    chosen = Preset(preset)
    mapping = PRESET_MAPPINGS[chosen]
    return on_integration(
        **{
            "preset": chosen.value,
            "title_template": mapping.title_template,
            "description_template": mapping.description_template,
            "group_by_template": mapping.group_by_template,
            "action_rules": {k: v.value for k, v in PRESET_EVENTS[chosen].default_rules.items()},
            **fields,
        }
    )


def provider_headers(preset: str, body: bytes, **headers: str) -> dict[str, str]:
    """The headers the provider sends, signed the way its documentation
    says (written out here, apart from domain/verification.py)."""
    digest = hmac.new(SECRET.encode(), body, hashlib.sha256)
    signed = {
        "sentry": {"Sentry-Hook-Signature": digest.hexdigest()},
        "github_issues": {"X-Hub-Signature-256": "sha256=" + digest.hexdigest()},
        "typeform": {"Typeform-Signature": "sha256=" + base64.b64encode(digest.digest()).decode()},
        "tally": {"Tally-Signature": base64.b64encode(digest.digest()).decode()},
    }[preset]
    return {**signed, **headers}


def rejected_email(
    integration: Integration,
    sender: str,
    *,
    reason: str = SENDER_NOT_ALLOWED,
    subject: str = "Hello",
) -> IntegrationDelivery:
    """An email turned away (K136), with the sender and the subject its log
    keeps for "Allow sender"."""
    extracted = Extracted(subject, "", "", sender=sender, email_id="56761188-7520-42d8")
    return IntegrationDelivery.objects.create(
        integration=integration,
        status=DeliveryStatus.REJECTED.value,
        reason=reason,
        extracted=extracted.to_json(),
    )
