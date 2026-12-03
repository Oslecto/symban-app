from collections.abc import Sequence

from django.db import transaction

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent
from apps.tasks.domain.activity import normalize_comment
from apps.tasks.domain.batches import BatchResult, TaskIdBatch
from apps.tasks.usecases import add_comment, archive_task
from apps.tasks.usecases._batch import BatchAnswer, finish, lock_board, replayed


def execute(
    workspace_id: int,
    task_ids: Sequence[int],
    comment: str | None,
    *,
    actor: Actor,
    event: AgentEvent,
) -> BatchAnswer:
    """Archive up to 50 tasks of one board at once (K177), each with
    `comment` posted on it first when given: the MCP `archive_tasks` tool,
    for an agent clearing a column.

    All or nothing, in one transaction: the whole batch is checked before
    any effect, and then each task goes through add_comment and
    archive_task, so its timeline, webhooks and subtask cascade are those
    of the single calls. An archived task stays as it is (mirror state) but
    still gets the comment.

    The comments cannot be derived from state, so `event` is claimed first
    (CLAUDE.md, "Idempotency"): a replay answers with the first call's
    result and the tasks as they are now, and changes nothing. A refusal or
    a failure rolls the claim back with everything else.

    Raises InvalidTaskBatch, InvalidComment, TasksNotFound (also for ids of
    another workspace), TasksOnSeveralBoards or ActingAgentOnAnotherBoard.
    """
    batch = TaskIdBatch(tuple(task_ids))
    text = normalize_comment(comment) if comment is not None else None
    with transaction.atomic():
        replay = replayed(event, "archive_tasks")
        if replay is not None:
            return replay
        lock_board(workspace_id, batch, actor)
        comment_ids: list[tuple[int, int]] = []
        cascaded: list[int] = []
        for task_id in batch.ids:
            if text is not None:
                entry = add_comment.execute(workspace_id, task_id, text, actor=actor)
                comment_ids.append((task_id, entry.id))
            cascaded.extend(archive_task.execute(workspace_id, task_id, actor=actor)[1])
        return finish(event, BatchResult(batch.ids, tuple(comment_ids), tuple(cascaded)))
