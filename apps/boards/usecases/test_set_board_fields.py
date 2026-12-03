import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.boards._archive_helpers import archive_board
from apps.boards.domain.card_fields import FieldInput, FieldSpec, FieldType
from apps.boards.domain.entities import BoardData
from apps.boards.domain.exceptions import (
    BoardArchived,
    BoardNotFound,
    CardFieldTypeChanged,
    InvalidCardFields,
    RemovedFieldRetyped,
)
from apps.boards.factories import BoardFactory
from apps.boards.usecases import create_board, list_board_fields, list_columns, set_board_fields
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.field_values import CardField
from apps.tasks.usecases import create_task, list_card_fields, update_task
from apps.workspaces.factories import WorkspaceFactory, a_person

DEADLINE = FieldInput(name="Deadline", type="date", on_card=True)
RISK = FieldInput(name="Risk", type="select", options=("Low", "High"))


@pytest.mark.integration
@pytest.mark.django_db
class TestSetBoardFields:
    def test_the_list_becomes_the_boards_fields(self) -> None:
        board = BoardFactory.create()

        result = set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE, RISK])

        expected = (
            FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True),
            FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High")),
        )
        assert (result.fields, result.changed) == (expected, True)
        assert list_board_fields.execute(board.workspace_id, board.pk) == expected

    def test_idempotent_the_same_list_again_changes_nothing(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE, RISK])

        again = set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE, RISK])

        assert again.changed is False
        assert [f.key for f in list_board_fields.execute(board.workspace_id, board.pk)] == [
            "deadline",
            "risk",
        ]

    def test_a_field_left_out_goes_and_comes_back_with_its_key(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE, RISK])
        set_board_fields.execute(board.workspace_id, board.pk, [RISK])

        set_board_fields.execute(board.workspace_id, board.pk, [RISK, DEADLINE])

        fields = list_board_fields.execute(board.workspace_id, board.pk)
        assert [f.key for f in fields] == ["risk", "deadline"]

    def test_an_active_field_keeps_its_type(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE])

        with pytest.raises(CardFieldTypeChanged):
            set_board_fields.execute(
                board.workspace_id,
                board.pk,
                [FieldInput(name="Deadline", type="text")],
                drop_old_values=True,
            )

        assert list_board_fields.execute(board.workspace_id, board.pk) == (
            FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True),
        )

    def test_a_removed_field_with_another_type_needs_drop_old_values(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE])
        set_board_fields.execute(board.workspace_id, board.pk, [])

        with pytest.raises(RemovedFieldRetyped):
            set_board_fields.execute(
                board.workspace_id, board.pk, [FieldInput(name="Deadline", type="text")]
            )

        assert list_board_fields.execute(board.workspace_id, board.pk) == ()

    def test_a_removed_field_comes_back_as_another_type_without_its_values(self) -> None:
        workspace_id = WorkspaceFactory.create().id
        board_id = create_board.execute(workspace_id, BoardData(name="Sales")).id
        set_board_fields.execute(workspace_id, board_id, [FieldInput(name="MR", type="text")])
        column_id = list_columns.execute(workspace_id, board_id)[0].id
        task_id = create_task.execute(
            workspace_id, column_id, TaskData(title="Call"), actor=a_person()
        ).id
        edit = TaskEdit(fields={"mr": "not a link"})
        update_task.execute(workspace_id, task_id, edit, actor=a_person())
        set_board_fields.execute(workspace_id, board_id, [])

        result = set_board_fields.execute(
            workspace_id, board_id, [FieldInput(name="MR", type="url")], drop_old_values=True
        )

        link = FieldSpec(key="mr", name="MR", type=FieldType.URL)
        assert (result.fields, result.changed) == ((link,), True)
        assert list_card_fields.execute(workspace_id, task_id).rail == (CardField(link, ""),)

    def test_idempotent_retyping_a_removed_field_again_changes_nothing(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE])
        set_board_fields.execute(board.workspace_id, board.pk, [])
        text = [FieldInput(name="Deadline", type="text")]
        set_board_fields.execute(board.workspace_id, board.pk, text, drop_old_values=True)

        again = set_board_fields.execute(board.workspace_id, board.pk, text, drop_old_values=True)

        assert again.changed is False
        assert list_board_fields.execute(board.workspace_id, board.pk) == (
            FieldSpec(key="deadline", name="Deadline", type=FieldType.TEXT),
        )

    def test_an_invalid_list_changes_nothing(self) -> None:
        board = BoardFactory.create()
        set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE])

        with pytest.raises(InvalidCardFields):
            set_board_fields.execute(
                board.workspace_id, board.pk, [DEADLINE, FieldInput(name="", type="text")]
            )

        assert [f.key for f in list_board_fields.execute(board.workspace_id, board.pk)] == [
            "deadline"
        ]

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(BoardNotFound):
            set_board_fields.execute(WorkspaceFactory.create().id, board.pk, [DEADLINE])
        with pytest.raises(BoardNotFound):
            list_board_fields.execute(WorkspaceFactory.create().id, board.pk)

    def test_an_archived_board_takes_no_fields(self) -> None:
        board = BoardFactory.create()
        archive_board(board.pk)

        with pytest.raises(BoardArchived):
            set_board_fields.execute(board.workspace_id, board.pk, [DEADLINE])

    def test_an_agent_of_another_board_is_refused(self) -> None:
        board = BoardFactory.create()
        outsider = AgentFactory.create(board=BoardFactory.create(workspace=board.workspace))

        with pytest.raises(ActingAgentOnAnotherBoard):
            set_board_fields.execute(
                board.workspace_id, board.pk, [DEADLINE], actor=Actor.agent(outsider.pk)
            )

        assert list_board_fields.execute(board.workspace_id, board.pk) == ()
