from django.db import transaction

from apps.tasks.gateways import activity_gateway
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "A person's mentions read receipt"): an agent keeps its
# own cursor in list_my_inbox's `since`, and a person does not use MCP.
@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int, until: int) -> None:
    """Opening the Mentions panel (K115.5): the person's cursor moves to
    the newest mention of them with an id of `until` or below, `until`
    being the newest one the panel showed, so a mention that arrived
    meanwhile stays new. Compare-and-set, only forward: a replay or an
    older `until` changes nothing.

    No timeline entry: it changes no task, only what the person has seen
    (like the board's "seen" cursor, K40)."""
    with transaction.atomic():
        newest = activity_gateway.newest_mentioning_person(workspace_id, person_id, at_most=until)
        if newest is not None:
            membership_gateway.advance_mentions_seen(workspace_id, person_id, newest)
