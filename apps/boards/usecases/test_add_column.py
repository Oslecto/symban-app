import threading
import time
from collections.abc import Callable

import pytest
from django.db import IntegrityError, connection, connections, transaction

from apps.agents.domain.events import agent_event
from apps.agents.factories import AgentFactory
from apps.boards._column_helpers import check_deferred_constraints, layout, new_board
from apps.boards.domain.exceptions import BoardNotFound, InvalidColumnName
from apps.boards.gateways import column_gateway
from apps.boards.usecases import add_column
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestAddColumn:
    def test_adds_the_column_at_the_right_end(self) -> None:
        workspace_id, board_id, _ = new_board()

        column = add_column.execute(workspace_id, board_id, "  In   review ")

        check_deferred_constraints()
        assert (column.name, column.position, column.is_trigger) == ("In review", 3, False)
        assert layout(workspace_id, board_id) == [
            ("To do", 0),
            ("Doing", 1),
            ("Done", 2),
            ("In review", 3),
        ]

    def test_rejects_a_blank_name(self) -> None:
        workspace_id, board_id, _ = new_board()

        with pytest.raises(InvalidColumnName):
            add_column.execute(workspace_id, board_id, " ")

        assert len(layout(workspace_id, board_id)) == 3

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        workspace_id, board_id, _ = new_board()

        with pytest.raises(BoardNotFound):
            add_column.execute(WorkspaceFactory.create().id, board_id, "QA")

        assert len(layout(workspace_id, board_id)) == 3


@pytest.mark.integration
@pytest.mark.django_db
class TestAddColumnAsAnAgent:
    def test_replay_returns_the_first_column_and_adds_nothing(self) -> None:
        workspace_id, board_id, _ = new_board()
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")

        first = add_column.execute(workspace_id, board_id, "QA", event)
        second = add_column.execute(workspace_id, board_id, "QA", event)

        assert second.id == first.id
        assert [name for name, _ in layout(workspace_id, board_id)] == [
            "To do",
            "Doing",
            "Done",
            "QA",
        ]

    def test_a_failed_call_does_not_use_up_the_event(self) -> None:
        workspace_id, board_id, _ = new_board()
        event = agent_event(AgentFactory.create(workspace_id=workspace_id).id, "evt-1")

        with pytest.raises(InvalidColumnName):
            add_column.execute(workspace_id, board_id, "", event)
        column = add_column.execute(workspace_id, board_id, "QA", event)

        assert column.name == "QA"


def _wait_for(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.01)


def _a_session_waits_on_a_lock() -> bool:
    """Another session of this test database is blocked on a row lock."""
    with connection.cursor() as cursor:
        cursor.execute(
            "SELECT count(*) FROM pg_stat_activity"
            " WHERE datname = current_database() AND wait_event_type = 'Lock'"
        )
        (waiting,) = cursor.fetchone()
    return bool(waiting > 0)


# transaction=True: each thread commits on its own connection.
@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestAddColumnConcurrency:
    def test_an_add_that_waited_for_a_concurrent_add_takes_the_next_position(self) -> None:
        """SYMBAN-B: the add that waits for the board's column lock must see
        the column the other add inserted and take the position after it."""
        workspace_id, board_id, _ = new_board()
        locked = threading.Event()
        release = threading.Event()
        result: dict[str, object] = {}

        def first() -> None:
            try:
                with transaction.atomic():
                    column_gateway.lock_board_columns(board_id)
                    column_gateway.create_column(board_id, "A", 3)
                    locked.set()
                    release.wait(timeout=10)
            finally:
                connections.close_all()

        def second() -> None:
            try:
                result["position"] = add_column.execute(workspace_id, board_id, "B").position
            except IntegrityError as error:
                # Raised in the thread: hand it to the test's assertion.
                result["error"] = error
            finally:
                connections.close_all()

        holder = threading.Thread(target=first)
        holder.start()
        _wait_for(locked.is_set)
        waiter = threading.Thread(target=second)
        waiter.start()
        _wait_for(_a_session_waits_on_a_lock)
        release.set()
        holder.join(timeout=10)
        waiter.join(timeout=10)

        assert result == {"position": 4}, f"BUG: the second add_column got {result!r}"
        assert layout(workspace_id, board_id) == [
            ("To do", 0),
            ("Doing", 1),
            ("Done", 2),
            ("A", 3),
            ("B", 4),
        ]
