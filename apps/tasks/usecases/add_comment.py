from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.agents.gateways import event_gateway
from apps.agents.usecases import check_acting_board
from apps.analytics.domain.card_writes import CardAction
from apps.analytics.usecases import record_card_written
from apps.dispatches.domain.events import DispatchEvent
from apps.dispatches.usecases import publish_task_event
from apps.tasks.domain.activity import ActivityKind, normalize_comment
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.mentions import mentions_json
from apps.tasks.domain.timeline import ActivityEntry
from apps.tasks.gateways import activity_gateway, task_gateway
from apps.tasks.usecases._live import task_changed
from apps.tasks.usecases._mentions import check_new, wake_mentioned, written_mentions
from apps.tasks.usecases._timeline import activity_entry
from core.user_action import user_action


@user_action("add_comment")
def execute(
    workspace_id: int,
    task_id: int,
    text: str,
    *,
    actor: Actor,
    event: AgentEvent | None = None,
) -> ActivityEntry:
    """Comment on a task of the caller's workspace, as `actor` (#9, #18).
        Free text; line breaks are kept.

        A comment cannot be derived from state, so the MCP tool keys it by
        (agent, event_id), recorded before the comment in the same transaction
        (CLAUDE.md, "Idempotency"): a replay answers with the first call's
        comment and adds none. A call that fails rolls the record back, so the
        agent can retry with the same id. The UI passes no event. A new comment
        is published as `comment.added` to the workspace webhook (K31.5.2).

        Shared by the task modal's comment box and the MCP `add_comment` tool.

        Every mention in the comment (K115) must name a member of the workspace
        or an active agent of the task's board; the entry keeps them as
        `payload.mentions`. An integration's comment has none (K115.2). Each
    mentioned agent is woken with `task.mentioned` (K115.4).

        Raises InvalidComment, InvalidMention, or TaskNotFound (also for
        another workspace).
    """
    comment = normalize_comment(text)
    mentions = written_mentions(actor, "", comment)
    with transaction.atomic():
        if event is not None and not event_gateway.claim(event, "add_comment"):
            return activity_entry(
                activity_gateway.get(event_gateway.get_result(event)["activity_id"])
            )
        task = task_gateway.find_task(workspace_id, task_id)
        if task is None:
            raise TaskNotFound()
        check_acting_board.execute(actor, task.column.board_id)
        check_new(workspace_id, task.column.board_id, mentions)
        payload = {"mentions": mentions_json(mentions)} if mentions else None
        row = activity_gateway.record(
            task_id, ActivityKind.COMMENT, actor, text=comment, payload=payload
        )
        record_card_written.execute(
            workspace_id, task.column.board_id, task_id, CardAction.COMMENT, actor
        )
        if event is not None:
            event_gateway.save_result(event, {"activity_id": row.pk})
        entry = activity_entry(activity_gateway.get(row.pk))
        publish_task_event.execute(actor, DispatchEvent.COMMENT_ADDED, task_id, activity=entry)
        wake_mentioned(actor, workspace_id, task_id, mentions, entry)
        task_changed(task_id)
        return entry
