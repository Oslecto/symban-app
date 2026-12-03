import pytest

from apps.agents.domain.actors import Actor
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._mention_helpers import token
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import add_comment, create_task, list_board_mentions
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core.rich_text import MentionRef


class Board:
    """Two cards `here` and `there` on the open board, one `away` on
    another board; `them` writes, `me` is mentioned."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.me = MembershipFactory.create(
            workspace_id=self.workspace_id, user__first_name="Mia", user__last_name=""
        ).user_id
        self.them = MembershipFactory.create(
            workspace_id=self.workspace_id, user__first_name="Ana", user__last_name=""
        ).user_id
        self.board_id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        other = create_board.execute(self.workspace_id, BoardData(name="Ops")).id
        self.here = self.task(self.board_id, "Here")
        self.there = self.task(self.board_id, "There")
        self.away = self.task(other, "Away")

    def task(self, board_id: int, title: str) -> int:
        column = list_columns.execute(self.workspace_id, board_id)[0].id
        return create_task.execute(
            self.workspace_id, column, TaskData(title=title), actor=Actor.person(self.them)
        ).id

    def mention(self, task_id: int, text: str, author: int | None = None) -> int:
        me = token(MentionRef("person", self.me), "Old label")
        return add_comment.execute(
            self.workspace_id,
            task_id,
            f"{me} {text}",
            actor=Actor.person(author or self.them),
        ).id


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
@pytest.mark.django_db
class TestListBoardMentions:
    def test_lists_the_mentions_of_the_person_on_any_card_of_the_board_newest_first(
        self, board: Board
    ) -> None:
        first = board.mention(board.here, "look")
        board.mention(board.away, "elsewhere")
        second = board.mention(board.there, "again")

        mentions = list_board_mentions.execute(board.workspace_id, board.me, board.board_id)

        assert [(m.entry_id, m.task_id, m.author.name, m.preview) for m in mentions] == [
            (second, board.there, "Ana", "@Mia again"),
            (first, board.here, "Ana", "@Mia look"),
        ]

    def test_leaves_out_the_persons_own_comments_and_plain_comments(self, board: Board) -> None:
        board.mention(board.here, "note to self", author=board.me)
        add_comment.execute(
            board.workspace_id, board.here, "no mention", actor=Actor.person(board.them)
        )

        assert list_board_mentions.execute(board.workspace_id, board.me, board.board_id) == ()

    def test_a_board_of_another_workspace_lists_nothing(self, board: Board) -> None:
        board.mention(board.here, "look")
        other = WorkspaceFactory.create().id

        assert list_board_mentions.execute(other, board.me, board.board_id) == ()
