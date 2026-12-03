from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.integrations.domain.edits import IntegrationEdit
from apps.integrations.domain.email import allowing, sender_to_allow
from apps.integrations.domain.exceptions import NoSenderToAllow, NotAnEmailIntegration
from apps.integrations.gateways import delivery_gateway, integration_gateway
from apps.integrations.usecases import update_integration
from core.user_action import user_action


# An agent does the same with update_integration (`email.allowed_senders`).
@user_action("update_integration")
def execute(workspace_id: int, integration_id: int, delivery_id: int, *, actor: Actor) -> str:
    """Deliveries' "Allow sender" (K136.3): add the sender of an email this
    integration turned away for its sender to its allowed senders, so their
    next email becomes a task. Returns the sender.

    The list is read and saved under the integration's row lock: two
    clicks at once keep both senders. Mirror state: a sender already listed
    changes nothing, so a replay is a no-op.

    Raises IntegrationNotFound (also another workspace's),
    NotAnEmailIntegration, NoSenderToAllow (not one of its deliveries
    refused for the sender), InvalidEmailSettings (the list is full) or
    ActingAgentOnAnotherBoard.
    """
    with transaction.atomic():
        integration = integration_gateway.lock_integration(workspace_id, integration_id)
        settings = integration_gateway.email_of(integration)
        if settings is None:
            raise NotAnEmailIntegration()
        delivery = delivery_gateway.find_rejected(integration_id, delivery_id)
        if delivery is None:
            raise NoSenderToAllow()
        sender = sender_to_allow(delivery.reason, str(delivery.extracted.get("sender", "")))
        edit = IntegrationEdit(email=allowing(sender, settings))
        update_integration.execute(workspace_id, integration_id, edit, actor=actor)
    return sender
