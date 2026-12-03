from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest import mock

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._archive_helpers import archive_board, unarchive_board
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, list_columns, rename_column, set_board_fields
from apps.integrations.factories import IntegrationFactory
from apps.tasks._field_chip_helpers import DEADLINE, NOTES, RISK
from apps.tasks.domain.board_versions import BoardVersion
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.usecases import (
    add_comment,
    answer_approval,
    archive_task,
    assign_task,
    create_task,
    get_board_version,
    move_task,
    request_approval,
    set_agent_status,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


class Board:
    """A workspace with two boards: `id` (with tasks `first` and `second`
    in its first column) and `other`, plus an agent of each (an agent acts
    on its own board, K57.4)."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        # After the first board: an agent belongs to one, "Sales" (K57.3).
        self.agent = AgentFactory.create(workspace_id=self.workspace_id)
        self.other = create_board.execute(self.workspace_id, BoardData(name="Ops")).id
        self.other_agent = AgentFactory.create(board_id=self.other)
        self.column = list_columns.execute(self.workspace_id, self.id)[0].id
        self.first = self.task("First")
        self.second = self.task("Second")

    def task(self, title: str, board_id: int | None = None) -> int:
        column = (
            list_columns.execute(self.workspace_id, board_id)[0].id if board_id else self.column
        )
        return create_task.execute(
            self.workspace_id, column, TaskData(title=title), actor=a_person()
        ).id

    def version(self, since: int | None = None, exclude: Actor | None = None) -> BoardVersion:
        return get_board_version.execute(self.workspace_id, self.id, since, exclude)


@pytest.fixture
def board(db: None) -> Board:
    return Board()


CHANGES: dict[str, Callable[[Board], object]] = {
    "a task created": lambda b: b.task("Third"),
    "a task reordered in its column": lambda b: move_task.execute(
        b.workspace_id, b.second, b.column, 0, actor=a_person()
    ),
    "a task archived": lambda b: archive_task.execute(b.workspace_id, b.first, actor=a_person()),
    "a comment by an agent": lambda b: add_comment.execute(
        b.workspace_id, b.first, "Done", actor=Actor.agent(b.agent.id)
    ),
    "an agent assigned": lambda b: assign_task.execute(
        b.workspace_id, b.first, Actor.agent(b.agent.id), actor=a_person()
    ),
    "a card field shown on the card (K257.4)": lambda b: set_board_fields.execute(
        b.workspace_id, b.id, [RISK], actor=a_person()
    ),
    "a column renamed": lambda b: rename_column.execute(
        b.workspace_id, b.column, "Inbox", actor=a_person()
    ),
    "an approval on another board (the Waiting pill)": lambda b: request_approval.execute(
        Actor.agent(b.other_agent.id),
        b.workspace_id,
        b.task("Elsewhere", b.other),
        "Ok?",
        None,
        "e1",
    ),
}


@pytest.mark.integration
class TestGetBoardVersion:
    def test_reading_twice_gives_the_same_version(self, board: Board) -> None:
        assert board.version() == board.version()

    @pytest.mark.parametrize("change", CHANGES.values(), ids=CHANGES.keys())
    def test_a_change_the_board_shows_changes_the_version(
        self, board: Board, change: Callable[[Board], object]
    ) -> None:
        before = board.version().version

        change(board)

        assert board.version().version != before

    def test_an_agent_status_change_changes_the_version(self, board: Board) -> None:
        agent = Actor.agent(board.agent.id)
        assign_task.execute(board.workspace_id, board.first, agent, actor=agent)
        before = board.version().version

        set_agent_status.execute(agent, board.first, AgentStatus.WORKING)

        assert board.version().version != before

    def test_archiving_a_board_with_an_open_approval_changes_it_both_ways(
        self, board: Board
    ) -> None:
        # K157.4: the Waiting pill counts no request of an archived board, so
        # the open boards refresh it when one is archived and when it is back.
        CHANGES["an approval on another board (the Waiting pill)"](board)
        active = board.version().version

        archive_board(board.other)
        archived = board.version().version
        unarchive_board(board.other)

        assert archived != active
        assert board.version().version == active

    def test_a_change_in_another_workspace_does_not_change_it(self, board: Board) -> None:
        before = board.version()
        elsewhere = Board()

        elsewhere.task("Theirs")
        add_comment.execute(
            elsewhere.workspace_id, elsewhere.first, "Hi", actor=Actor.agent(elsewhere.agent.id)
        )
        request_approval.execute(
            Actor.agent(elsewhere.agent.id),
            elsewhere.workspace_id,
            elsewhere.first,
            "Theirs?",
            None,
            "e-elsewhere",
        )

        assert board.version() == before

    def test_the_cursor_is_the_newest_entry_and_changes_count_after_it(self, board: Board) -> None:
        cursor = board.version().cursor
        me, agent = a_person(), Actor.agent(board.agent.id)
        add_comment.execute(board.workspace_id, board.first, "Mine", actor=me)
        add_comment.execute(board.workspace_id, board.first, "Theirs", actor=agent)
        theirs = add_comment.execute(board.workspace_id, board.second, "Again", actor=agent)
        board.task("Other board's", board.other)

        result = board.version(since=cursor, exclude=me)

        assert (result.cursor, result.changes) == (theirs.id, 2)

    def test_without_since_nothing_is_counted(self, board: Board) -> None:
        assert board.version().changes == 0

    def test_without_exclude_everyone_counts(self, board: Board) -> None:
        cursor = board.version().cursor
        add_comment.execute(board.workspace_id, board.first, "Hi", actor=a_person())

        assert board.version(since=cursor).changes == 1

    def test_an_empty_board_has_cursor_zero(self, board: Board) -> None:
        assert get_board_version.execute(board.workspace_id, board.other).cursor == 0

    def test_a_board_of_another_workspace_is_not_found(self, board: Board) -> None:
        with pytest.raises(BoardNotFound):
            get_board_version.execute(WorkspaceFactory.create().id, board.id)


@pytest.mark.integration
class TestStalledVersion:
    """K70: the open board shows the stalled badge without a reload, so the
    version moves when a card crosses the limit, with nothing written."""

    @staticmethod
    def working(board: Board) -> None:
        agent = Actor.agent(board.agent.id)
        assign_task.execute(board.workspace_id, board.first, agent, actor=agent)
        set_agent_status.execute(agent, board.first, AgentStatus.WORKING)

    @staticmethod
    def version_at(board: Board, later: timedelta) -> str:
        # The clock is the only mock: nothing else may change between reads.
        with mock.patch("django.utils.timezone.now", return_value=timezone.now() + later):
            return board.version().version

    def test_crossing_30_minutes_changes_the_version(self, board: Board) -> None:
        self.working(board)
        before = board.version().version

        assert self.version_at(board, timedelta(minutes=29)) == before
        assert self.version_at(board, timedelta(minutes=31)) != before

    def test_a_quiet_task_without_a_working_agent_does_not(self, board: Board) -> None:
        before = board.version().version

        assert self.version_at(board, timedelta(hours=2)) == before


@pytest.mark.integration
class TestFieldChipsVersion:
    """K257.4: the open board redraws its chips when a field shown on the
    card changes, and when the local day turns while a date chip counts
    the days to it."""

    @staticmethod
    def version_at(board: Board, at: datetime) -> str:
        with mock.patch("django.utils.timezone.now", return_value=at):
            return board.version().version

    def test_a_field_not_on_the_card_does_not_change_it(self, board: Board) -> None:
        before = board.version().version

        set_board_fields.execute(board.workspace_id, board.id, [NOTES], actor=a_person())

        assert board.version().version == before

    def test_the_local_day_turning_changes_it_with_a_date_on_the_card(self, board: Board) -> None:
        set_board_fields.execute(board.workspace_id, board.id, [DEADLINE], actor=a_person())
        # 23:00 and 23:59 on Nov 20 in São Paulo, then 00:30 on Nov 21.
        evening = datetime(2026, 11, 21, 2, 0, tzinfo=UTC)

        before = self.version_at(board, evening)

        assert self.version_at(board, evening + timedelta(minutes=59)) == before
        assert self.version_at(board, evening + timedelta(minutes=90)) != before

    def test_without_a_date_on_the_card_the_day_does_not(self, board: Board) -> None:
        off_card = replace(DEADLINE, on_card=False)
        set_board_fields.execute(board.workspace_id, board.id, [off_card, RISK], actor=a_person())
        evening = datetime(2026, 11, 21, 2, 0, tzinfo=UTC)

        assert self.version_at(board, evening + timedelta(days=1)) == self.version_at(
            board, evening
        )


@pytest.mark.integration
class TestAttentionVersion:
    """K291: `attention_version` moves only when someone other than an agent
    (a person or an integration) acts on the board, so a watcher can wake
    its agent on what needs its attention alone."""

    def test_reading_twice_gives_the_same_attention_version(self, board: Board) -> None:
        assert board.version().attention_version == board.version().attention_version

    def test_an_agents_action_moves_the_version_but_not_the_attention_version(
        self, board: Board
    ) -> None:
        before = board.version()

        add_comment.execute(
            board.workspace_id, board.first, "Done", actor=Actor.agent(board.agent.id)
        )
        request_approval.execute(
            Actor.agent(board.agent.id), board.workspace_id, board.first, "Ship?", None, "ask-1"
        )

        after = board.version()
        assert after.version != before.version
        assert after.attention_version == before.attention_version

    @pytest.mark.parametrize(
        "change",
        [
            lambda b: b.task("Third"),
            lambda b: add_comment.execute(b.workspace_id, b.first, "Hi", actor=a_person()),
            lambda b: archive_task.execute(b.workspace_id, b.first, actor=a_person()),
        ],
        ids=["a card created", "a comment", "a card archived"],
    )
    def test_a_persons_action_moves_both(
        self, board: Board, change: Callable[[Board], object]
    ) -> None:
        before = board.version()

        change(board)

        after = board.version()
        assert after.version != before.version
        assert after.attention_version != before.attention_version

    @pytest.mark.parametrize(
        "change",
        [
            lambda b, sentry: create_task.execute(
                b.workspace_id, b.column, TaskData(title="Crash"), actor=Actor.integration(sentry)
            ),
            lambda b, sentry: add_comment.execute(
                b.workspace_id, b.first, "Again", actor=Actor.integration(sentry)
            ),
        ],
        ids=["a card created", "a comment"],
    )
    def test_an_integrations_action_moves_both(
        self, board: Board, change: Callable[[Board, int], object]
    ) -> None:
        sentry = IntegrationFactory.create(
            column=list_columns.execute(board.workspace_id, board.id)[0], name="Sentry"
        ).pk
        before = board.version()

        change(board, sentry)

        after = board.version()
        assert after.version != before.version
        assert after.attention_version != before.attention_version

    def test_a_person_answering_an_agents_request_moves_it(self, board: Board) -> None:
        asked = request_approval.execute(
            Actor.agent(board.agent.id), board.workspace_id, board.first, "Ship?", None, "ask-1"
        )
        before = board.version()

        answer_approval.execute(a_person(), board.workspace_id, asked.pk, True, None)

        assert board.version().attention_version != before.attention_version

    def test_a_person_on_another_board_does_not_move_it(self, board: Board) -> None:
        before = board.version().attention_version

        board.task("Elsewhere", board_id=board.other)

        assert board.version().attention_version == before
