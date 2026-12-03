import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType, KnownField, StoredField
from apps.boards.factories import BoardFactory
from apps.boards.gateways import board_field_gateway
from apps.boards.models import BoardField

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)
RISK = FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High"))


@pytest.mark.integration
@pytest.mark.django_db
class TestReplaceFields:
    def test_writes_the_list_in_order_and_reads_it_back(self) -> None:
        board = BoardFactory.create()

        board_field_gateway.replace_fields(board.pk, (RISK, DEADLINE))

        assert board_field_gateway.list_fields(board.pk) == (RISK, DEADLINE)
        rows = BoardField.objects.filter(board=board).order_by("position")
        assert [(row.key, row.position, row.options) for row in rows] == [
            ("risk", 0, ["Low", "High"]),
            ("deadline", 1, []),
        ]

    def test_a_field_left_out_is_archived_not_deleted(self) -> None:
        board = BoardFactory.create()
        board_field_gateway.replace_fields(board.pk, (DEADLINE, RISK))

        board_field_gateway.replace_fields(board.pk, (RISK,))

        assert board_field_gateway.list_fields(board.pk) == (RISK,)
        archived = BoardField.objects.get(board=board, key="deadline")
        assert archived.archived_at is not None

    def test_sending_an_archived_key_again_restores_the_same_row(self) -> None:
        board = BoardFactory.create()
        board_field_gateway.replace_fields(board.pk, (DEADLINE,))
        row_id = BoardField.objects.get(board=board, key="deadline").pk
        board_field_gateway.replace_fields(board.pk, ())
        renamed = FieldSpec(key="deadline", name="Due", type=FieldType.DATE)

        board_field_gateway.replace_fields(board.pk, (renamed,))

        restored = BoardField.objects.get(board=board, key="deadline")
        assert (restored.pk, restored.name, restored.archived_at) == (row_id, "Due", None)

    def test_reads_only_its_own_boards_fields(self) -> None:
        board, other = BoardFactory.create(), BoardFactory.create()
        board_field_gateway.replace_fields(other.pk, (DEADLINE,))

        assert board_field_gateway.list_fields(board.pk) == ()


@pytest.mark.integration
@pytest.mark.django_db
class TestKnownFields:
    def test_names_the_type_of_every_key_and_whether_it_is_archived(self) -> None:
        board = BoardFactory.create()
        board_field_gateway.replace_fields(board.pk, (DEADLINE, RISK))
        board_field_gateway.replace_fields(board.pk, (RISK,))

        assert board_field_gateway.known_fields(board.pk) == {
            "deadline": KnownField(FieldType.DATE, archived=True),
            "risk": KnownField(FieldType.SELECT, archived=False),
        }


@pytest.mark.integration
@pytest.mark.django_db
class TestDropArchivedFields:
    def test_deletes_only_the_archived_fields_named(self) -> None:
        board, other = BoardFactory.create(), BoardFactory.create()
        board_field_gateway.replace_fields(board.pk, (DEADLINE, RISK))
        board_field_gateway.replace_fields(board.pk, (RISK,))
        board_field_gateway.replace_fields(other.pk, ())
        board_field_gateway.replace_fields(other.pk, (DEADLINE,))
        board_field_gateway.replace_fields(other.pk, ())

        board_field_gateway.drop_archived_fields(board.pk, frozenset({"deadline", "risk"}))

        assert list(BoardField.objects.filter(board=board).values_list("key", flat=True)) == [
            "risk"
        ]
        assert BoardField.objects.filter(board=other, key="deadline").exists()


@pytest.mark.integration
@pytest.mark.django_db
class TestListStored:
    def test_lists_the_active_fields_in_order_then_the_archived_ones(self) -> None:
        board = BoardFactory.create()
        board_field_gateway.replace_fields(board.pk, (DEADLINE, RISK))
        board_field_gateway.replace_fields(board.pk, (RISK,))
        rows = {row.key: row.pk for row in BoardField.objects.filter(board=board)}

        stored = board_field_gateway.list_stored(board.pk)

        assert stored == (
            StoredField(id=rows["risk"], spec=RISK, archived=False),
            StoredField(id=rows["deadline"], spec=DEADLINE, archived=True),
        )

    def test_another_board_s_fields_are_not_listed(self) -> None:
        board_field_gateway.replace_fields(BoardFactory.create().pk, (DEADLINE,))

        assert board_field_gateway.list_stored(BoardFactory.create().pk) == ()
