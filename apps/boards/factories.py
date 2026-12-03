import factory
from django.db.models import Max

from apps.boards.models import Board, BoardMember, Column
from apps.workspaces.factories import UserFactory, WorkspaceFactory
from apps.workspaces.models import Workspace


class BoardFactory(factory.django.DjangoModelFactory[Board]):
    class Meta:
        model = Board

    workspace = factory.SubFactory(WorkspaceFactory)
    name = factory.Sequence(lambda n: f"Board {n}")
    key_prefix = "B"


class BoardMemberFactory(factory.django.DjangoModelFactory[BoardMember]):
    """A person added to a board (K395). Until the board's Access page adds
    members (K395.6), tests add them here."""

    class Meta:
        model = BoardMember

    board = factory.SubFactory(BoardFactory)
    person = factory.SubFactory(UserFactory)


class ColumnFactory(factory.django.DjangoModelFactory[Column]):
    class Meta:
        model = Column

    board = factory.SubFactory(BoardFactory)
    name = "To do"
    # The board's next free position, as add_column picks it (K298): a
    # test-run counter collided with it, depending on test order.
    position = factory.LazyAttribute(lambda o: _next_position(getattr(o, "board_id", o.board.pk)))


def _next_position(board_id: int) -> int:
    last = Column.objects.filter(board_id=board_id).aggregate(last=Max("position"))["last"]
    return 0 if last is None else last + 1


def a_workspace_with_a_board() -> Workspace:
    """A workspace that can hold agents and a playbook: since K57.1 both
    belong to a board, and a workspace starts with none."""
    return BoardFactory.create().workspace
