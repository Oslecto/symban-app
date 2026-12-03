import uuid
from datetime import timedelta
from typing import TYPE_CHECKING

from django.db import transaction
from django.utils import timezone

from apps.agents.domain.exceptions import InvalidWebhookUrl, WebhookHostUnresolvable
from apps.agents.usecases import resolve_webhook_address
from apps.dispatches.domain.exceptions import DispatchNotFound
from apps.dispatches.domain.outcomes import (
    Delivered,
    Failed,
    NoResponse,
    NoWebhook,
    Outcome,
    Retry,
    judge,
)
from apps.dispatches.domain.payloads import encode
from apps.dispatches.domain.receivers import Receiver
from apps.dispatches.domain.redaction import redact
from apps.dispatches.domain.signing import signature_header
from apps.dispatches.domain.statuses import BOARD_ARCHIVED, DeliveryStatus
from apps.dispatches.gateways import (
    delivery_gateway,
    queue_gateway,
    webhook_gateway,
    workspace_webhook_gateway,
)
from apps.dispatches.usecases._snapshots import board_is_archived
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases._agent_status import change_agent_status

if TYPE_CHECKING:
    from apps.dispatches.models import WebhookDelivery

USER_AGENT = "symban-webhooks/1"
# An attempt in "sending" for longer than this lost its worker: no POST
# outlives the HTTP timeout, and the margin covers DNS and the database.
STALE_SENDING_AFTER = timedelta(seconds=webhook_gateway.TIMEOUT_SECONDS + 50)


def _receiver(delivery: "WebhookDelivery") -> Receiver:
    subscription = delivery.subscription
    if subscription is not None:
        return Receiver(subscription.url, subscription.secret, subscription.authorization)
    agent = delivery.agent
    return Receiver(agent.webhook_url, agent.webhook_secret, agent.webhook_authorization)


def _headers(delivery: "WebhookDelivery", receiver: Receiver, body: bytes) -> dict[str, str]:
    timestamp = int(timezone.now().timestamp())
    headers = {
        "Content-Type": "application/json",
        "User-Agent": USER_AGENT,
        "X-Symban-Event": delivery.event,
        "X-Symban-Dispatch-Id": str(delivery.dispatch_id),
        "X-Symban-Timestamp": str(timestamp),
        "X-Symban-Signature": signature_header(receiver.secret, timestamp, body),
    }
    # The receiver's own credential (#118), sent as stored and left out of
    # the signature: the HMAC still proves the body came from Symban.
    if receiver.authorization:
        headers["Authorization"] = receiver.authorization
    return headers


def _attempt(delivery: "WebhookDelivery", receiver: Receiver) -> Outcome:
    attempt = delivery.attempts + 1
    if not receiver.url or not receiver.secret:
        return NoWebhook(error="The agent has no webhook URL.")
    # Checked again on every send, not only when the URL was saved: the name
    # can be pointed at our network later (SSRF). The POST then goes to this
    # very address, so DNS cannot change between the check and the connect.
    try:
        address = resolve_webhook_address.execute(receiver.url)
    except WebhookHostUnresolvable as exc:
        # A DNS failure may be ours or passing: retried like no response.
        return judge(NoResponse(str(exc)), attempt=attempt)
    except InvalidWebhookUrl as exc:
        return Failed(status_code=None, error=f"Not sent: {exc}")
    body = encode(delivery.payload)
    response = webhook_gateway.post(receiver.url, address, body, _headers(delivery, receiver, body))
    return judge(response, attempt=attempt)


def _mark(delivery: "WebhookDelivery", outcome: Outcome, error: str) -> None:
    """The delivery row: delivered, pending again (retry) or failed."""
    attempt = delivery.attempts + 1
    if isinstance(outcome, Delivered):
        delivery_gateway.mark_delivered(delivery.pk, attempt, outcome.status_code)
    elif isinstance(outcome, Retry):
        run_at = timezone.now() + timedelta(seconds=outcome.delay_seconds)
        delivery_gateway.mark_retry(delivery.pk, attempt, outcome.status_code, error, run_at)
        queue_gateway.schedule_delivery(delivery.dispatch_id, run_at)
    elif isinstance(outcome, NoWebhook):
        delivery_gateway.mark_failed(delivery.pk, attempt, None, error)
    else:
        delivery_gateway.mark_failed(delivery.pk, attempt, outcome.status_code, error)


def _report_health(subscription_id: int, outcome: Outcome, error: str) -> None:
    """A workspace webhook's health: the only place its failures show. The
    manager and the agents keep their status on the task."""
    if isinstance(outcome, Delivered):
        workspace_webhook_gateway.record_success(subscription_id, outcome.status_code)
    else:
        status_code = None if isinstance(outcome, NoWebhook) else outcome.status_code
        workspace_webhook_gateway.record_failure(subscription_id, status_code, error)


def _record(delivery: "WebhookDelivery", outcome: Outcome, receiver: Receiver) -> None:
    error = "" if isinstance(outcome, Delivered) else redact(outcome.error, receiver.secrets)
    with transaction.atomic():
        _mark(delivery, outcome, error)
        if delivery.subscription_id is not None:
            _report_health(delivery.subscription_id, outcome, error)
        elif isinstance(outcome, Failed) and delivery.task_id is not None:
            # The card shows the agent in error and the timeline says why,
            # by the system: nobody did it.
            change_agent_status(
                delivery.task_id, delivery.agent_id, AgentStatus.ERROR, actor=None, text=error
            )


def execute(dispatch_id: uuid.UUID) -> None:
    """Make one delivery attempt of a pending dispatch (the worker's job).

    Idempotent: the attempt is claimed by compare-and-set before the POST,
    so a duplicated or replayed job finds nothing pending and returns
    without sending; a delivered dispatch is never sent again. 2xx is
    delivered; 5xx, 429, no response and an unresolvable host are retried
    later with backoff; 4xx, 3xx, a host that is not public (SSRF) and the
    last attempt fail, and a task dispatch then puts the agent in error on
    that task. An agent whose webhook was removed since fails the delivery
    without posting and is not put in error: no webhook is normal.

    A workspace webhook delivery (K31.5.1) goes to that webhook, signed with
    its secret, through the same checks and backoff; its outcome only
    updates the webhook's health, never an agent's status on the task.
    Errors are stored redacted of the receiver's secrets.

    A delivery for a task of an archived board is closed as failed, "board
    archived", without a POST and without touching the agent's status
    (K157.3): it covers a job that was queued before the board was archived.

    A worker killed between the claim and the record (SIGKILL mid-POST)
    leaves the row in "sending". Once that attempt is older than any POST
    can last (STALE_SENDING_AFTER), reprocessing the job puts it back to
    pending and sends again with the same dispatch_id; the agent may have
    received the lost attempt, so it dedupes by that id (docs/webhooks.md).
    A younger "sending" row belongs to a worker still waiting on the POST.

    Raises DispatchNotFound.
    """
    delivery = delivery_gateway.find(dispatch_id)
    if delivery is None:
        raise DispatchNotFound()
    if delivery.status == DeliveryStatus.SENDING.value:
        if not delivery_gateway.reclaim_stale(delivery.pk, timezone.now() - STALE_SENDING_AFTER):
            return
    elif delivery.status != DeliveryStatus.PENDING.value:
        return
    if delivery.task_id is not None and board_is_archived(delivery.task_id):
        delivery_gateway.fail_pending(delivery.pk, BOARD_ARCHIVED)
        return
    if not delivery_gateway.claim_attempt(delivery.pk, delivery.attempts):
        return
    receiver = _receiver(delivery)
    _record(delivery, _attempt(delivery, receiver), receiver)
