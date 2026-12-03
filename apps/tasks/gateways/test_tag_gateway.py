import pytest
from django.db import IntegrityError

from apps.boards.factories import BoardFactory
from apps.tasks.domain.exceptions import TagNotOnBoard
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import tag_gateway
from apps.tasks.models import TaskTag
from apps.workspaces.factories import a_person


@pytest.mark.integration
@pytest.mark.django_db
class TestTagGateway:
    def test_a_repeated_link_is_a_no_op(self) -> None:
        task = TaskFactory.create()
        actor = a_person()
        tag = tag_gateway.create(task.board_id, "P0", "red", 0, actor)

        tag_gateway.link(task.id, tag.id, task.board_id, actor)
        tag_gateway.link(task.id, tag.id, task.board_id, actor)

        assert TaskTag.objects.filter(task=task, tag=tag).count() == 1

    def test_linking_another_boards_tag_is_refused_by_the_database(self) -> None:
        task = TaskFactory.create()
        actor = a_person()
        tag = tag_gateway.create(BoardFactory.create().id, "P0", "red", 0, actor)

        with pytest.raises(TagNotOnBoard, match=r"^tag_not_on_board$"):
            tag_gateway.link(task.id, tag.id, task.board_id, actor)

        assert TaskTag.objects.count() == 0

    def test_a_position_clash_is_not_reported_as_a_duplicate_name(self) -> None:
        board = TaskFactory.create().board
        actor = a_person()
        tag_gateway.create(board.id, "P0", "red", 0, actor)

        with pytest.raises(IntegrityError):
            tag_gateway.create(board.id, "P1", "blue", 0, actor)

    def test_tags_by_task_keeps_board_order_and_ignores_another_board(self) -> None:
        task = TaskFactory.create()
        other = TaskFactory.create()
        actor = a_person()
        android = tag_gateway.create(task.board_id, "Android", "green", 1, actor)
        p1 = tag_gateway.create(task.board_id, "P1", "orange", 0, actor)
        tag_gateway.create(other.board_id, "Q4", "indigo", 0, actor)
        tag_gateway.link(task.id, android.id, task.board_id, actor)
        tag_gateway.link(task.id, p1.id, task.board_id, actor)

        grouped = tag_gateway.tags_by_task(task.board_id)

        assert [tag.name for tag in grouped[task.id]] == ["P1", "Android"]
        assert other.id not in grouped

    def test_update_with_nothing_writes_nothing(self) -> None:
        task = TaskFactory.create()
        tag = tag_gateway.create(task.board_id, "P0", "red", 0, a_person())

        tag_gateway.update(tag.id, name=None, color=None)

        tag.refresh_from_db()
        assert (tag.name, tag.color) == ("P0", "red")


@pytest.mark.integration
@pytest.mark.django_db
class TestFindBoardId:
    def test_the_board_of_a_tag_of_the_workspace(self) -> None:
        board = BoardFactory.create()
        tag = tag_gateway.create(board.id, "Bug", "red", 0, a_person())

        assert tag_gateway.find_board_id(board.workspace_id, tag.id) == board.id

    def test_none_for_another_workspace_or_a_missing_tag(self) -> None:
        board = BoardFactory.create()
        tag = tag_gateway.create(board.id, "Bug", "red", 0, a_person())

        assert tag_gateway.find_board_id(BoardFactory.create().workspace_id, tag.id) is None
        assert tag_gateway.find_board_id(board.workspace_id, 999_999) is None
