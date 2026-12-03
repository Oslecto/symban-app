from collections.abc import Sequence

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.boards.domain.column_names import ColumnName
from apps.tasks.domain.activity import normalize_comment
from apps.tasks.domain.batches import BatchResult, TaskIdBatch
from apps.tasks.domain.exceptions import TasksArchived
from apps.tasks.gateways import task_gateway
from apps.tasks.usecases import add_comment, move_task
from apps.tasks.usecases._batch import BatchAnswer, finish, lock_board, replayed

__all__ = ["BatchAnswer", "execute"]


def execute(
    workspace_id: int,
    task_ids: Sequence[int],
    column: int | ColumnName,
    position: int | None,
    comment: str | None,
    *,
    actor: Actor,
    event: AgentEvent,
) -> BatchAnswer:
    """Move up to 50 tasks of one board to one of its columns at once
    (K177), each with `comment` posted on it first when given: the MCP
    `move_tasks` tool.

    The tasks may come from several columns. They enter in the order given,
    from `position` on (position, position + 1, ...), or at the bottom when
    None, each as move_task places one.

    All or nothing, in one transaction: the whole batch is checked before
    any effect (archived tasks included, all named at once), and then each
    task goes through add_comment and move_task, so its timeline, webhooks
    and trigger-column dispatch are those of the single calls.

    `event` is claimed first, as in archive_tasks: a replay answers with
    the first call's result and the tasks as they are now, and changes
    nothing; a refusal or a failure rolls the claim back.

    Raises InvalidTaskBatch, InvalidComment, TasksNotFound (also for ids of
    another workspace), TasksOnSeveralBoards, ActingAgentOnAnotherBoard,
    TasksArchived, and move_task's column and position errors.
    """
    batch = TaskIdBatch(tuple(task_ids))
    text = normalize_comment(comment) if comment is not None else None
    with transaction.atomic():
        replay = replayed(event, "move_tasks")
        if replay is not None:
            return replay
        lock_board(workspace_id, batch, actor)
        archived = tuple(t.pk for t in task_gateway.get_tasks(batch.ids) if t.archived_at)
        if archived:
            raise TasksArchived(archived)
        comment_ids: list[tuple[int, int]] = []
        for index, task_id in enumerate(batch.ids):
            if text is not None:
                entry = add_comment.execute(workspace_id, task_id, text, actor=actor)
                comment_ids.append((task_id, entry.id))
            at = None if position is None else position + index
            move_task.execute(workspace_id, task_id, column, at, actor=actor)
        return finish(event, BatchResult(batch.ids, tuple(comment_ids), ()))
