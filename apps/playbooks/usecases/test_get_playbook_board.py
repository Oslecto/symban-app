import pytest

from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.factories import BoardFactory
from apps.playbooks.usecases import get_playbook_board


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybookBoard:
    def test_the_default_is_the_oldest_board_the_caller_reaches(self) -> None:
        # K395.2: with no board named, never a board out of reach.
        oldest = BoardFactory.create()
        reached = BoardFactory.create(workspace=oldest.workspace)

        board = get_playbook_board.execute(oldest.workspace_id, within={reached.id})

        assert board == reached

    def test_without_within_the_default_is_the_oldest_board(self) -> None:
        oldest = BoardFactory.create()
        BoardFactory.create(workspace=oldest.workspace)

        assert get_playbook_board.execute(oldest.workspace_id, within=None) == oldest

    def test_a_named_board_out_of_reach_is_not_found(self) -> None:
        # K395.4: the playbook page's ?board= and Referer name a board too.
        named = BoardFactory.create()
        reached = BoardFactory.create(workspace=named.workspace)

        with pytest.raises(BoardNotFound, match=f"Board {named.id} not found"):
            get_playbook_board.execute(named.workspace_id, named.id, within={reached.id})

    def test_a_named_board_within_reach_is_found(self) -> None:
        named = BoardFactory.create()

        assert get_playbook_board.execute(named.workspace_id, named.id, within={named.id}) == named
