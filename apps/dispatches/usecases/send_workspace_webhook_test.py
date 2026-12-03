import uuid

from django.db import transaction
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import require_person
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.domain.exceptions import NoWorkspaceWebhook
from apps.dispatches.domain.payloads import AgentRef, WorkspaceRef, build_workspace_test_payload
from apps.dispatches.gateways import delivery_gateway, queue_gateway, workspace_webhook_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, *, actor: Actor) -> uuid.UUID:
    """Queue a `test` delivery to the workspace webhook ("Send test" on the
    agents page, K31.6), on or off: testing before turning it on is the
    point. Same signing, SSRF checks, retries and health as real events;
    its outcome shows in the webhook's health only.

    Not idempotent by design, like an agent's Send test: every click is a
    new test, with its own dispatch_id and event_id. UI-only (ADR-001,
    Exceptions).

    Raises CredentialsNeedAPerson or NoWorkspaceWebhook.
    """
    require_person(actor)
    with transaction.atomic():
        subscription = workspace_webhook_gateway.find(workspace_id)
        if subscription is None:
            raise NoWorkspaceWebhook()
        manager = subscription.manager_agent
        dispatch_id = uuid.uuid4()
        # A test is no business event: its own id, so no click is ever
        # taken for a replay of another.
        test_event_id = str(uuid.uuid4())
        payload = build_workspace_test_payload(
            test_event_id,
            str(dispatch_id),
            timezone.now().isoformat(),
            WorkspaceRef(id=workspace_id, name=subscription.workspace.name),
            AgentRef(id=manager.pk, name=manager.name),
        )
        delivery_gateway.create_for_subscription(
            dispatch_id,
            subscription.pk,
            manager.pk,
            None,
            DispatchEvent.TEST.value,
            test_event_id,
            payload,
        )
        queue_gateway.enqueue_delivery(dispatch_id)
    return dispatch_id
