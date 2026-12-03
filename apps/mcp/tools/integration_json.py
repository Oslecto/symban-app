"""How the integration tools (K134.1) send an integration and report their
errors."""

from typing import TYPE_CHECKING

from apps.agents.domain.exceptions import AgentError
from apps.boards.domain.exceptions import BoardError
from apps.integrations.domain.email import masked_email_address
from apps.integrations.domain.entities import Preset, integration_status
from apps.integrations.domain.exceptions import IntegrationError
from apps.integrations.usecases import email_receiving_on
from apps.mcp.tools.base import JSONObject
from core import spam_check

if TYPE_CHECKING:
    from apps.integrations.models import Integration

INTEGRATION_ERRORS = (IntegrationError, BoardError, AgentError)
INTEGRATION_ID_PROPERTY: JSONObject = {
    "type": "integer",
    "minimum": 1,
    "description": "The integration (list_integrations).",
}
TEMPLATE_HELP = (
    "{json.path} placeholders from the delivery, e.g. {data.issue.title} or "
    "{answers.0.text}; a missing path renders empty, {{ and }} are literal braces, no "
    "expressions."
)


FORM_PROPERTY: JSONObject = {
    "type": "object",
    "description": (
        "Preset form only; omitted parts keep their value. title (<=100), intro (<=500), "
        "success (<=500); subject, details, email: {label (<=60), required}; fields "
        "(replace all, <=8): [{label, kind: short_text|long_text|email|choice, required, "
        "options: 1-20, choice only}]; embed_origins (<=10 https origins); group_repeats "
        "(same email and subject comments on the open task). Labels differ, ignoring case."
    ),
}


EMAIL_PROPERTY: JSONObject = {
    "type": "object",
    "description": (
        "Preset email only; omitted parts keep their value. allowed_senders (replace all, "
        '<=50: "ana@example.com" or "@example.com", no subdomains), accept_any (anyone with '
        "the address), replies (comment: a thread reply comments on its task; new: always a "
        "new task), keep_attachments. The address is set in the UI only."
    ),
}


def _email_json(integration: "Integration") -> JSONObject | None:
    """An email integration's settings, its address masked: the token in it
    is the credential (ADR-001, "Integration secrets"; K136)."""
    if integration.preset != Preset.EMAIL:
        return None
    address = masked_email_address(integration.name) if integration.address_token else None
    # receiving: false while this server has no Resend Inbound keys, so no
    # email reaches any address (the page shows the same notice).
    return {"address": address, **integration.email, "receiving": email_receiving_on.execute()}


def integration_json(integration: "Integration") -> JSONObject:
    """Never the secret, the token or its hash, nor an email address's token
    (ADR-001, "Integration secrets"): `verification` only says which kind
    is set, if any."""
    return {
        "id": integration.id,
        "name": integration.name,
        "preset": integration.preset,
        # on, needs_spam_check (a public form while the instance has no
        # Turnstile keys), needs_secret (no delivery accepted until a person
        # sets the secret in the UI), needs_address (an email integration
        # whose address a person has not created yet) or off.
        "status": integration_status(
            enabled=integration.enabled,
            preset=Preset(integration.preset),
            has_secret=bool(integration.verification or integration.address_token),
            spam_check_ready=spam_check.ready(),
        ).value,
        "enabled": integration.enabled,
        "verification": integration.verification or None,
        "public_id": integration.public_id,
        "board": {"id": integration.board_id, "name": integration.board.name},
        "column": {"id": integration.column_id, "name": integration.column.name},
        "title_template": integration.title_template,
        "description_template": integration.description_template,
        "group_by_template": integration.group_by_template,
        "assignee": (
            None
            if integration.assignee_agent is None
            else {"id": integration.assignee_agent.id, "name": integration.assignee_agent.name}
        ),
        "on_grouped_done": integration.on_grouped_done,
        # Generic JSON's event field (K326.4); empty for none.
        "action_path": integration.action_path,
        # {action value: create|comment|close|reopen|ignore|{"move_to": id}};
        # empty for deliveries that carry no action (K134.4, K326.4).
        "action_rules": integration.action_rules,
        # Where `close` moves the group's task; null is the last column.
        "close_column": (
            None
            if integration.close_column is None
            else {"id": integration.close_column.id, "name": integration.close_column.name}
        ),
        # A public form's page and fields (K135, FORM_PROPERTY); null for
        # every other preset.
        "form": integration.form or None,
        # An email integration's address (masked) and settings (K136,
        # EMAIL_PROPERTY); null for every other preset.
        "email": _email_json(integration),
        "created_at": integration.created_at.isoformat(),
    }
