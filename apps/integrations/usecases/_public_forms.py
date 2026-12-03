"""What open_form and send_form share: the public form at a URL and
whether it takes requests now (K135.2)."""

from typing import TYPE_CHECKING

from apps.integrations.domain.entities import Preset, integration_status
from apps.integrations.domain.exceptions import FormNotFound
from apps.integrations.domain.form_sending import FormState, form_state
from apps.integrations.gateways import integration_gateway
from apps.integrations.usecases._switched_on import switched_on
from core import spam_check

if TYPE_CHECKING:
    from apps.integrations.models import Integration


def find_form(public_id: str) -> tuple["Integration", FormState]:
    """The public form at `public_id`, in any workspace (the link is all a
    sender has), and its state. Raises FormNotFound, also for an
    integration that is not a form."""
    integration = integration_gateway.find_by_public_id(public_id)
    if integration is None or integration.preset != Preset.FORM:
        raise FormNotFound()
    status = integration_status(
        enabled=switched_on(integration),
        preset=Preset.FORM,
        has_secret=False,
        spam_check_ready=spam_check.ready(),
    )
    return integration, form_state(status)
