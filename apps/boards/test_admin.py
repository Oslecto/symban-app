import pytest
from django.test import Client

from apps.boards.gateways import board_gateway
from apps.boards.models import Board
from apps.workspaces.factories import WorkspaceFactory


# The admin writes straight to the ORM, skipping normalize_board_name and the
# duplicate check in create_board. Until an admin form calls the use case, the
# admin must not be able to create, edit or delete boards.
@pytest.mark.integration
@pytest.mark.django_db
class TestBoardAdmin:
    def test_denies_adding_a_board(self, admin_client: Client) -> None:
        response = admin_client.post("/admin/boards/board/add/", {"name": "  Agent   queue "})

        assert response.status_code == 403
        assert list(Board.objects.values_list("name", flat=True)) == []

    def test_denies_changing_a_board(self, admin_client: Client) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Agent queue", "B")

        response = admin_client.post(
            f"/admin/boards/board/{board.pk}/change/", {"name": "  Agent   queue "}
        )

        assert response.status_code == 403
        assert Board.objects.get(pk=board.pk).name == "Agent queue"

    def test_denies_deleting_a_board(self, admin_client: Client) -> None:
        board = board_gateway.create_board(WorkspaceFactory.create().id, "Agent queue", "B")

        response = admin_client.post(f"/admin/boards/board/{board.pk}/delete/", {"post": "yes"})

        assert response.status_code == 403
        assert Board.objects.filter(pk=board.pk).exists()

    def test_still_lists_boards_with_their_workspace(self, admin_client: Client) -> None:
        board_gateway.create_board(
            WorkspaceFactory.create(name="Sales team").id, "Agent queue", "B"
        )

        response = admin_client.get("/admin/boards/board/")

        assert response.status_code == 200
        assert b"Agent queue" in response.content
        assert b"Sales team" in response.content
