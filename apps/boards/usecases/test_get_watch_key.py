import pytest

from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.usecases import create_board, get_watch_key
from apps.workspaces.factories import WorkspaceFactory


@pytest.mark.integration
@pytest.mark.django_db
class TestGetWatchKey:
    def test_makes_the_key_on_the_first_call(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        key = get_watch_key.execute(workspace_id, board.id)

        assert len(key) == 43

    def test_idempotent_every_call_returns_the_same_key(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board = create_board.execute(workspace_id, BoardData(name="Sales"))

        first = get_watch_key.execute(workspace_id, board.id)

        assert get_watch_key.execute(workspace_id, board.id) == first

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        board = create_board.execute(WorkspaceFactory.create().id, BoardData(name="Sales"))

        with pytest.raises(BoardNotFound):
            get_watch_key.execute(WorkspaceFactory.create().id, board.id)
