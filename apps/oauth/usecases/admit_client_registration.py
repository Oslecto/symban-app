from datetime import timedelta
from typing import Any

from django.conf import settings
from django.utils import timezone

from apps.oauth.domain.clients import check_registration
from apps.oauth.domain.exceptions import RegistrationQuotaExceeded
from apps.oauth.gateways import oauth_client_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(metadata: dict[str, Any]) -> None:
    """Whether a dynamic client registration (RFC 7591) may go ahead; the
    toolkit then stores the client. Any: the client's JSON body.

    Registration is open (an MCP client has no session yet), so two limits
    stand in for an account (D14, D16): redirect URIs only https or
    loopback, and a global ceiling of OAUTH_DCR_MAX_PER_HOUR registrations.
    The ceiling is soft: two registrations racing at the limit may both
    pass. Exhausting it delays new clients by up to an hour; existing
    connections never depend on it.

    UI-only (ADR-001, Exceptions): the OAuth protocol itself, served to
    clients, never an MCP tool. Raises InvalidClientMetadata,
    RegistrationQuotaExceeded.
    """
    check_registration(metadata)
    hour_ago = timezone.now() - timedelta(hours=1)
    if oauth_client_gateway.count_registered_since(hour_ago) >= settings.OAUTH_DCR_MAX_PER_HOUR:
        raise RegistrationQuotaExceeded()
