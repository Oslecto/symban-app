from typing import Any

from django.db import IntegrityError, transaction

from apps.agents.domain.events import AgentEvent, KeyedEvent
from apps.agents.domain.exceptions import EventIdUsedByAnotherAction
from apps.agents.models import ProcessedEvent

# The result is whatever JSON the use case stored; each use case reads back
# its own keys, so the gateway cannot narrow the value type.
EventResult = dict[str, Any]


def claim(event: KeyedEvent, action: str) -> bool:
    """Record the event as spent by `action` (the tool's name). False when
    it was already recorded by the same action (a replay).

    Call inside the use case's transaction, before the effect. A concurrent
    replay blocks on the unique index until the first commits (then gets
    False) or rolls back (then claims it).

    Raises EventIdUsedByAnotherAction when another action spent the id
    (K431): its stored result answers that action, not this one.
    """
    try:
        with transaction.atomic():
            ProcessedEvent.objects.create(**_key(event), action=action)
    except IntegrityError:
        first = ProcessedEvent.objects.values_list("action", flat=True).get(**_key(event))
        # Blank: a row from before K431, whose action is unknown.
        if first and first != action:
            raise EventIdUsedByAnotherAction(event.event_id, first) from None
        return False
    return True


def save_result(event: KeyedEvent, result: EventResult) -> None:
    ProcessedEvent.objects.filter(**_key(event)).update(result=result)


def get_result(event: KeyedEvent) -> EventResult:
    return ProcessedEvent.objects.get(**_key(event)).result


def _key(event: KeyedEvent) -> dict[str, int | str]:
    """The row's owner column and event_id (K65): the agent, or the
    workspace token of a write made without one."""
    if isinstance(event, AgentEvent):
        return {"agent_id": event.agent_id, "event_id": event.event_id}
    return {"workspace_token_id": event.workspace_token_id, "event_id": event.event_id}
