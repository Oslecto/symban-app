from collections import defaultdict
from collections.abc import Sequence
from typing import NoReturn

from django.db import IntegrityError, transaction
from django.db.models import Count, Max

from apps.agents.domain.actors import Actor, ActorKind
from apps.tasks.domain.exceptions import DuplicateTagName, TagNotOnBoard
from apps.tasks.domain.tags import TagSummary
from apps.tasks.models import Tag, TaskTag

# The unique-name rule (Tag.Meta). Any other integrity error is a bug.
_NAME_CONSTRAINT = "unique_tag_name_ci_per_board"
_LINK_CONSTRAINT = "unique_tag_per_task"
_BOARD_CONSTRAINTS = ("tasktag_tag_board", "tasktag_task_board")

_CREATED_BY = {
    ActorKind.PERSON: "created_by_person_id",
    ActorKind.AGENT: "created_by_agent_id",
}


def _created_by(actor: Actor) -> dict[str, int]:
    """The one creator column. A tag is created by a person or an agent."""
    return {_CREATED_BY[actor.kind]: actor.id}


def _name_taken(exc: IntegrityError) -> NoReturn:
    if _NAME_CONSTRAINT not in str(exc):
        raise exc
    raise DuplicateTagName() from exc


def count_for_board(board_id: int) -> int:
    return Tag.objects.filter(board_id=board_id).count()


def next_position(board_id: int) -> int:
    """The position after the last tag of the board (0 when it has none).

    Call it while the board row is locked, so two creates cannot take the
    same position.
    """
    last = Tag.objects.filter(board_id=board_id).aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


def create(board_id: int, name: str, color: str, position: int, actor: Actor) -> Tag:
    """Insert a tag. Translates the unique-name violation; the savepoint
    keeps the caller's transaction usable."""
    try:
        with transaction.atomic():
            return Tag.objects.create(
                board_id=board_id,
                name=name,
                color=color,
                position=position,
                **_created_by(actor),
            )
    except IntegrityError as exc:
        _name_taken(exc)


def lock(workspace_id: int, tag_id: int) -> Tag | None:
    """The tag, row-locked, or None when it is not on a board of that
    workspace. Another workspace looks the same as a missing tag."""
    return (
        Tag.objects.select_for_update()
        .select_related("board")
        .filter(pk=tag_id, board__workspace_id=workspace_id)
        .first()
    )


def get(tag_id: int) -> Tag:
    return Tag.objects.get(pk=tag_id)


def update(tag_id: int, *, name: str | None, color: str | None) -> None:
    """Set the given fields. None leaves a field as it is."""
    fields: dict[str, str] = {}
    if name is not None:
        fields["name"] = name
    if color is not None:
        fields["color"] = color
    if not fields:
        return
    try:
        with transaction.atomic():
            Tag.objects.filter(pk=tag_id).update(**fields)
    except IntegrityError as exc:
        _name_taken(exc)


def count_links(tag_id: int) -> int:
    return TaskTag.objects.filter(tag_id=tag_id).count()


def delete(tag_id: int) -> None:
    """Hard-delete. TaskTag cascades with the tag."""
    Tag.objects.filter(pk=tag_id).delete()


def list_for_board(board_id: int) -> list[TagSummary]:
    """The board's tags in creation order, each with how many tasks carry it
    (archived tasks included: the label is still on them)."""
    rows = (
        Tag.objects.filter(board_id=board_id)
        .annotate(task_count=Count("tasks"))
        .order_by("position", "pk")
        .values_list("id", "name", "color", "task_count")
    )
    return [
        TagSummary(id=tag_id, name=name, color=color, task_count=task_count)
        for tag_id, name, color, task_count in rows
    ]


def find(tag_id: int) -> Tag | None:
    return Tag.objects.filter(pk=tag_id).first()


def find_board_id(workspace_id: int, tag_id: int) -> int | None:
    """The board of the tag, or None when the tag is not on a board of
    that workspace."""
    tags = Tag.objects.filter(board__workspace_id=workspace_id, pk=tag_id)
    return tags.values_list("board_id", flat=True).first()


def require_on_board(board_id: int, tag_ids: Sequence[int]) -> None:
    """Raises TagNotOnBoard when any id is missing or belongs to another board."""
    found = set(Tag.objects.filter(board_id=board_id, pk__in=tag_ids).values_list("pk", flat=True))
    if found != set(tag_ids):
        raise TagNotOnBoard()


def linked(task_id: int, tag_id: int) -> bool:
    return TaskTag.objects.filter(task_id=task_id, tag_id=tag_id).exists()


def count_for_task(task_id: int) -> int:
    return TaskTag.objects.filter(task_id=task_id).count()


def link(task_id: int, tag_id: int, board_id: int, actor: Actor) -> bool:
    """Attach the tag. False when that pair is already linked (a race on
    the unique constraint). A tag from another board raises TagNotOnBoard:
    the composite foreign key is the backstop."""
    try:
        with transaction.atomic():
            TaskTag.objects.create(
                task_id=task_id, tag_id=tag_id, board_id=board_id, **_created_by(actor)
            )
    except IntegrityError as exc:
        message = str(exc)
        if _LINK_CONSTRAINT in message:
            return False
        if any(name in message for name in _BOARD_CONSTRAINTS):
            raise TagNotOnBoard() from exc
        raise
    return True


def unlink(task_id: int, tag_id: int) -> bool:
    """Detach. False when it was not attached, so a retry removes it once."""
    deleted, _ = TaskTag.objects.filter(task_id=task_id, tag_id=tag_id).delete()
    return deleted > 0


def tags_by_task(board_id: int) -> dict[int, list[Tag]]:
    """Every task's tags on the board, in creation order. One query, so the
    board does not ask again per card."""
    grouped: dict[int, list[Tag]] = defaultdict(list)
    links = (
        TaskTag.objects.filter(board_id=board_id)
        .select_related("tag")
        .order_by("tag__position", "tag_id")
    )
    for link in links:
        grouped[link.task_id].append(link.tag)
    return grouped


def tags_of_task(task_id: int) -> list[Tag]:
    """The task's tags in board order (creation order)."""
    return list(Tag.objects.filter(tasks__id=task_id).order_by("position", "pk"))
