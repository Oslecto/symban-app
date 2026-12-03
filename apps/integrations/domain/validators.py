import json

from apps.integrations.domain.entities import GroupedDone, Mapping, Preset, Verification
from apps.integrations.domain.exceptions import (
    InvalidGroupedDone,
    InvalidIntegrationName,
    InvalidIntegrationSecret,
    InvalidSamplePayload,
    InvalidTemplate,
    InvalidVerification,
    UnknownPreset,
)
from apps.integrations.domain.templates import check_template

# Mirrors Integration.name: it is the author shown on the timeline, so as
# short as an agent's name.
MAX_NAME_LENGTH = 40
MAX_TITLE_TEMPLATE_LENGTH = 500
MAX_DESCRIPTION_TEMPLATE_LENGTH = 5000
MAX_GROUP_BY_TEMPLATE_LENGTH = 500
# The body limit of a delivery (ADR-002, item 5): a sample bigger than any
# delivery could be previews nothing real.
MAX_SAMPLE_PAYLOAD_BYTES = 256 * 1024
# Mirrors Integration.secret.
MAX_PASTED_SECRET_LENGTH = 200


def normalize_integration_name(name: str) -> str:
    """Raises InvalidIntegrationName for a blank or long name."""
    normalized = " ".join(name.split())
    if not normalized:
        raise InvalidIntegrationName("Integration name is required.")
    if len(normalized) > MAX_NAME_LENGTH:
        raise InvalidIntegrationName(
            f"Integration name must be at most {MAX_NAME_LENGTH} characters."
        )
    return normalized


# The presets a new integration may take: `signups` is retired (K326.5,
# deploy 1 of its removal; existing rows keep it until K331).
CREATABLE_PRESETS = tuple(preset for preset in Preset if preset is not Preset.SIGNUPS)


def parse_preset(value: str) -> Preset:
    """A preset a new integration may take. Raises UnknownPreset."""
    if value not in CREATABLE_PRESETS:
        presets = ", ".join(preset.value for preset in CREATABLE_PRESETS)
        raise UnknownPreset(f"Pick one of the presets: {presets}.")
    return Preset(value)


def parse_grouped_done(value: str) -> GroupedDone:
    try:
        return GroupedDone(value)
    except ValueError as exc:
        raise InvalidGroupedDone("on_grouped_done must be reopen or new.") from exc


def normalize_pasted_secret(secret: str) -> str:
    """A provider's own signing secret (Sentry's Client Secret), as pasted.
    Raises InvalidIntegrationSecret."""
    secret = secret.strip()
    if not secret:
        raise InvalidIntegrationSecret("Paste the provider's secret.")
    if len(secret) > MAX_PASTED_SECRET_LENGTH:
        raise InvalidIntegrationSecret(
            f"The secret must be at most {MAX_PASTED_SECRET_LENGTH} characters."
        )
    if len(secret.split()) > 1:
        raise InvalidIntegrationSecret("The secret cannot contain spaces or line breaks.")
    return secret


def parse_verification(value: str) -> Verification:
    try:
        return Verification(value)
    except ValueError as exc:
        raise InvalidVerification() from exc


def validate_mapping(mapping: Mapping) -> Mapping:
    """Raises InvalidTemplate, naming the template, for a blank title, a
    template over its limit or one that cannot be rendered."""
    if not mapping.title_template.strip():
        raise InvalidTemplate("Title template is required.")
    _check("Title template", mapping.title_template, MAX_TITLE_TEMPLATE_LENGTH)
    _check("Description template", mapping.description_template, MAX_DESCRIPTION_TEMPLATE_LENGTH)
    _check("Group by template", mapping.group_by_template, MAX_GROUP_BY_TEMPLATE_LENGTH)
    return mapping


def parse_sample_payload(text: str) -> object:
    """The JSON object or array a preview renders. Raises
    InvalidSamplePayload for anything a provider could not deliver."""
    if len(text.encode()) > MAX_SAMPLE_PAYLOAD_BYTES:
        raise InvalidSamplePayload("The sample payload must be at most 256 KB, like a delivery.")
    try:
        payload = json.loads(text, parse_constant=_refuse_constant)
    # RecursionError: the parser recurses per nesting level, so 100,000
    # opening brackets (well under 256 KB) escaped as a 500 (K134.1 review).
    # Delivery bodies go through this same guard (deliveries.parse_delivery_body).
    except (ValueError, RecursionError) as exc:
        raise InvalidSamplePayload("The sample payload is not valid JSON.") from exc
    if not isinstance(payload, dict | list):
        raise InvalidSamplePayload("The sample payload must be a JSON object or array.")
    return payload


def _check(label: str, template: str, limit: int) -> None:
    if len(template) > limit:
        raise InvalidTemplate(f"{label} must be at most {limit} characters.")
    try:
        check_template(template)
    except InvalidTemplate as exc:
        raise InvalidTemplate(f"{label}: {exc}") from exc


def _refuse_constant(name: str) -> object:
    # NaN and Infinity are not JSON; Python's parser accepts them unless told.
    raise ValueError(name)
