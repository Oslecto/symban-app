import pytest

from apps.boards.domain.exceptions import BoardNotFound
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.integrations.factories import IntegrationFactory
from apps.integrations.usecases import list_integrations


@pytest.mark.integration
@pytest.mark.django_db
class TestListIntegrations:
    def test_lists_the_workspaces_integrations_or_one_boards(self) -> None:
        first = IntegrationFactory.create(name="Sentry")
        other_board = ColumnFactory.create(board__workspace=first.board.workspace)
        second = IntegrationFactory.create(column=other_board, name="GitHub")
        IntegrationFactory.create()
        workspace_id = first.board.workspace_id

        assert set(list_integrations.execute(workspace_id, within=None)) == {first, second}
        assert list_integrations.execute(workspace_id, first.board_id, within=None) == [first]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(BoardNotFound):
            list_integrations.execute(
                BoardFactory.create().workspace_id, integration.board_id, within=None
            )

    def test_within_keeps_only_the_boards_the_caller_reaches(self) -> None:
        # K395.2: integrations of a board out of reach are not listed.
        first = IntegrationFactory.create(name="Sentry")
        other_board = ColumnFactory.create(board__workspace=first.board.workspace)
        IntegrationFactory.create(column=other_board, name="GitHub")

        listed = list_integrations.execute(first.board.workspace_id, within={first.board_id})

        assert listed == [first]
