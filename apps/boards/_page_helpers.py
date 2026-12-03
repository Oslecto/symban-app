"""The friendly page URLs (K345) of a board or a card the test made, by id,
as the app links to them: a test GETs the page itself, not the numeric URL
that only moves there."""

from apps.boards.domain.links import board_path, card_path
from apps.boards.models import Board
from apps.tasks.models import Task


def board_page(board_id: int) -> str:
    board = Board.objects.get(pk=board_id)
    return board_path(board.pk, board.name)


def card_page(task_id: int) -> str:
    task = Task.objects.select_related("board").get(pk=task_id)
    return card_path(task.board.pk, task.board.name, task.pk, task.key, task.title)
