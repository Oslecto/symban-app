import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns
from apps.tasks.domain.announcements import LiveChanges
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import (
    add_comment,
    archive_task,
    create_task,
    get_board_version,
    get_live_changes,
    move_task,
    request_approval,
    update_task,
)
from apps.workspaces.factories import UserFactory, WorkspaceFactory


class Board:
    """A board with one task ("Call Acme"), a person looking at it (`me`),
    another person and an agent of the board, and the timeline cursor
    taken after that task was created."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        self.agent = AgentFactory.create(workspace_id=self.workspace_id, name="Bot")
        self.me = Actor.person(UserFactory.create(first_name="Me").pk)
        self.them = Actor.person(UserFactory.create(first_name="Ana", last_name="Lima").pk)
        columns = list_columns.execute(self.workspace_id, self.id)
        self.column, self.done = columns[0].id, columns[-1].id
        self.task = self.create("Call Acme", self.them)
        self.cursor = get_board_version.execute(self.workspace_id, self.id).cursor

    def create(self, title: str, actor: Actor) -> int:
        task = create_task.execute(
            self.workspace_id, self.column, TaskData(title=title), actor=actor
        )
        return task.id

    def comment(self, actor: Actor) -> None:
        add_comment.execute(self.workspace_id, self.task, "Hi", actor=actor)

    def live(self, seen: int | None = None) -> LiveChanges:
        return get_live_changes.execute(self.workspace_id, self.id, self.cursor, self.me, seen)

    def now(self) -> int:
        return get_board_version.execute(self.workspace_id, self.id).cursor


@pytest.fixture
def board(db: None) -> Board:
    return Board()


@pytest.mark.integration
class TestGetLiveChanges:
    def test_nothing_changed_says_nothing(self, board: Board) -> None:
        assert board.live() == LiveChanges(announcement="")

    def test_one_change_by_someone_else_is_said_in_full(self, board: Board) -> None:
        board.comment(board.them)

        assert board.live().announcement == "Ana Lima commented on S1 “Call Acme”."

    def test_two_changes_are_both_said(self, board: Board) -> None:
        board.comment(board.them)
        board.create("Quote", Actor.agent(board.agent.id))

        assert board.live().announcement == (
            "Ana Lima commented on S1 “Call Acme”. Bot created S2 “Quote” in To do."
        )

    def test_three_or_more_count_the_rest(self, board: Board) -> None:
        for _ in range(4):
            board.comment(board.them)

        assert board.live().announcement.endswith("“Call Acme”. And 2 more changes.")

    def test_my_own_changes_are_not_said(self, board: Board) -> None:
        board.comment(board.me)
        board.create("Mine", board.me)
        board.comment(board.them)

        assert board.live().announcement == "Ana Lima commented on S1 “Call Acme”."

    def test_only_my_own_changes_say_nothing(self, board: Board) -> None:
        board.comment(board.me)

        assert board.live().announcement == ""

    def test_an_approval_request_comes_first(self, board: Board) -> None:
        board.comment(board.them)
        board.comment(board.them)
        request_approval.execute(
            Actor.agent(board.agent.id), board.workspace_id, board.task, "Ok?", None, "e1"
        )

        assert board.live().announcement == (
            "Bot asked you to approve S1 “Call Acme”. "
            "Ana Lima commented on S1 “Call Acme”. And 1 more change."
        )

    def test_another_boards_changes_are_not_said(self, board: Board) -> None:
        other = create_board.execute(board.workspace_id, BoardData(name="Ops")).id
        column = list_columns.execute(board.workspace_id, other)[0].id
        create_task.execute(
            board.workspace_id, column, TaskData(title="Elsewhere"), actor=board.them
        )

        assert board.live().announcement == ""

    def test_a_board_of_another_workspace_is_not_found(self, board: Board) -> None:
        with pytest.raises(BoardNotFound):
            get_live_changes.execute(WorkspaceFactory.create().id, board.id, 0, board.me)


@pytest.mark.integration
class TestChangedCards:
    def test_cards_others_created_moved_or_edited_since_the_last_look(self, board: Board) -> None:
        theirs = board.create("Quote", board.them)
        move_task.execute(board.workspace_id, board.task, board.done, actor=board.them)
        update_task.execute(
            board.workspace_id, board.task, TaskEdit(title="Call Acme Inc"), actor=board.them
        )

        assert board.live(seen=board.cursor).task_ids == (theirs, board.task)

    def test_my_own_changes_mark_no_card(self, board: Board) -> None:
        board.create("Mine", board.me)
        update_task.execute(
            board.workspace_id, board.task, TaskEdit(title="Renamed"), actor=board.me
        )

        assert board.live(seen=board.cursor).task_ids == ()

    def test_only_changes_after_the_last_look_mark_a_card(self, board: Board) -> None:
        board.create("Earlier", board.them)
        seen = board.now()
        later = board.create("Later", board.them)

        live = board.live(seen=seen)

        assert live.task_ids == (later,)
        assert live.announcement.endswith("“Later” in To do.")

    def test_an_archived_card_is_not_marked(self, board: Board) -> None:
        theirs = board.create("Quote", board.them)
        archive_task.execute(board.workspace_id, theirs, actor=board.them)

        assert board.live(seen=board.cursor).task_ids == ()

    def test_without_a_last_look_no_card_is_marked(self, board: Board) -> None:
        board.create("Quote", board.them)

        assert board.live().task_ids == ()
