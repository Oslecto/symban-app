from collections.abc import Iterator
from datetime import UTC, datetime
from unittest import mock

import pytest
from django.core.cache import caches
from django.utils import timezone

from apps.boards._archive_helpers import archive_board
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound, TooManyWatches
from apps.boards.usecases import create_board, get_watch_key, list_columns
from apps.integrations.domain.exceptions import RateLimitUnavailable
from apps.integrations.gateways import ratelimit_gateway
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import create_task, get_board_version, get_watched_version
from apps.workspaces.factories import WorkspaceFactory, a_person

IP = "203.0.113.7"


@pytest.fixture(autouse=True)
def fresh_rate_limits() -> Iterator[None]:
    caches["ratelimit"].clear()
    yield
    caches["ratelimit"].clear()


class Watched:
    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        self.key = get_watch_key.execute(self.workspace_id, self.id)


@pytest.fixture
def board(db: None) -> Watched:
    return Watched()


@pytest.mark.integration
class TestGetWatchedVersion:
    def test_is_get_board_versions_answer(self, board: Watched) -> None:
        version = get_watched_version.execute(board.id, board.key, IP)

        assert version == get_board_version.execute(board.workspace_id, board.id)

    def test_moves_when_the_board_changes(self, board: Watched) -> None:
        before = get_watched_version.execute(board.id, board.key, IP)
        column = list_columns.execute(board.workspace_id, board.id)[0].id
        create_task.execute(board.workspace_id, column, TaskData(title="Call"), actor=a_person())

        assert get_watched_version.execute(board.id, board.key, IP) != before

    @pytest.mark.parametrize(
        "case", ["wrong key", "no such board", "archived", "no key yet", "empty key"]
    )
    def test_is_not_found_alike(self, board: Watched, case: str) -> None:
        board_id, key = board.id, board.key
        if case == "wrong key":
            key = board.key[:-1] + ("A" if board.key[-1] != "A" else "B")
        elif case == "no such board":
            board_id = 999_999
        elif case == "archived":
            archive_board(board.id)
        elif case == "no key yet":
            board_id = create_board.execute(board.workspace_id, BoardData(name="Ops")).id
        else:
            key = ""

        with pytest.raises(BoardNotFound) as raised:
            get_watched_version.execute(board_id, key, IP)

        assert str(raised.value) == "Board not found."

    def test_the_seventh_call_in_a_minute_is_refused_with_the_wait(self, board: Watched) -> None:
        at = datetime(2026, 11, 20, 12, 0, 20, tzinfo=UTC)
        with mock.patch.object(timezone, "now", return_value=at):
            for _ in range(6):
                get_watched_version.execute(board.id, board.key, IP)

            with pytest.raises(TooManyWatches) as raised:
                get_watched_version.execute(board.id, board.key, IP)

        assert raised.value.retry_after == 40

    def test_the_limit_is_per_connection(self, board: Watched) -> None:
        for _ in range(6):
            get_watched_version.execute(board.id, board.key, IP)

        assert get_watched_version.execute(board.id, board.key, "203.0.113.8")

    def test_wrong_keys_count_too(self, board: Watched) -> None:
        for _ in range(6):
            with pytest.raises(BoardNotFound):
                get_watched_version.execute(board.id, "guess", IP)

        with pytest.raises(TooManyWatches):
            get_watched_version.execute(board.id, "guess", IP)

    def test_an_unreachable_counter_lets_the_call_through(
        self, board: Watched, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        def down(*args: object) -> int:
            raise RateLimitUnavailable()

        monkeypatch.setattr(ratelimit_gateway, "hit", down)

        assert get_watched_version.execute(board.id, board.key, IP) == (
            get_board_version.execute(board.workspace_id, board.id)
        )
