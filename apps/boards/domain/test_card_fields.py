import re

import pytest

from apps.boards.domain.card_fields import (
    MAX_FIELDS,
    FieldInput,
    FieldSpec,
    FieldType,
    KnownField,
    check_type_changes,
    field_key,
    parse_fields,
    with_field_moved,
    with_field_on_card,
    without_field,
)
from apps.boards.domain.exceptions import (
    CardFieldTypeChanged,
    InvalidCardFields,
    RemovedFieldRetyped,
)

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE, on_card=True)
RISK = FieldSpec(
    key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High"), on_card=False
)
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.LONG_TEXT)


def _input(
    name: str,
    type: str = "text",
    *,
    key: str | None = None,
    options: tuple[str, ...] = (),
    on_card: bool = False,
) -> FieldInput:
    return FieldInput(name=name, type=type, key=key, options=options, on_card=on_card)


@pytest.mark.unit
class TestFieldKey:
    @pytest.mark.parametrize(
        ("name", "key"),
        [
            ("Target date", "target_date"),
            ("  PR link ", "pr_link"),
            ("Estimate (days)", "estimate_days"),
            ("Prazo ção", "prazo_cao"),
            ("2nd owner", "2nd_owner"),
        ],
    )
    def test_derives_a_snake_case_key_from_the_name(self, name: str, key: str) -> None:
        assert field_key(name) == key

    @pytest.mark.parametrize(
        ("name", "key"),
        [("期限", "field_59f0bf47"), ("締め切り", "field_e4e63c53"), ("!!!", "field_e84c538e")],
    )
    def test_a_name_without_latin_letters_or_digits_still_gives_a_key(
        self, name: str, key: str
    ) -> None:
        # The settings page has no key input: a name it accepts must give one.
        assert field_key(name) == key

    @pytest.mark.parametrize(("upper", "lower"), [("Срок", "срок"), ("ΠΡΟΘΕΣΜΊΑ", "προθεσμία")])
    def test_the_hashed_key_ignores_case_like_the_latin_one(self, upper: str, lower: str) -> None:
        # "Due" and "due" give the same key; a non-Latin name must too.
        assert field_key(upper) == field_key(lower)
        assert field_key(upper).startswith("field_")


@pytest.mark.unit
class TestParseFields:
    def test_parses_each_field_in_order(self) -> None:
        fields = parse_fields(
            [
                _input(" Target   date ", "date", on_card=True),
                _input("Risk", "select", options=(" Low ", "High")),
                _input("Notes", "long_text", key="notes_v2"),
            ]
        )

        assert fields == (
            FieldSpec(key="target_date", name="Target date", type=FieldType.DATE, on_card=True),
            FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High")),
            FieldSpec(key="notes_v2", name="Notes", type=FieldType.LONG_TEXT),
        )

    def test_an_empty_list_removes_every_field(self) -> None:
        assert parse_fields([]) == ()

    @pytest.mark.parametrize(
        ("field", "error"),
        [
            (_input("  "), "Field name is required."),
            (_input("x" * 41), "Field name is at most 40 characters."),
            (_input("Due", "deadline"), "Unknown field type: deadline."),
            (_input("Due", key="Due date"), "Give the field “Due” a key: letters, digits or _."),
            (_input("Risk", "select"), "Give the field “Risk” 1 to 20 options."),
            (
                _input("Risk", "select", options=tuple(str(n) for n in range(21))),
                "Give the field “Risk” 1 to 20 options.",
            ),
            (
                _input("Risk", "select", options=("Low", " ")),
                "Each option of “Risk” is 1 to 40 characters.",
            ),
            (
                _input("Risk", "select", options=("Low", "low")),
                "The options of “Risk” repeat “low”.",
            ),
            (_input("Due", "date", options=("x",)), "Only a select field takes options."),
            (
                _input("Notes", "long_text", on_card=True),
                "A long text field never shows on the card.",
            ),
        ],
    )
    def test_rejects_an_invalid_field(self, field: FieldInput, error: str) -> None:
        with pytest.raises(InvalidCardFields, match=f"^{re.escape(error)}$"):
            parse_fields([field])

    def test_rejects_a_repeated_name_ignoring_case(self) -> None:
        with pytest.raises(InvalidCardFields, match=re.escape("Two fields are named “risk”.")):
            parse_fields([_input("Risk", key="a"), _input("risk", key="b")])

    def test_rejects_a_repeated_key(self) -> None:
        with pytest.raises(InvalidCardFields, match=re.escape("Two fields have the key “due”.")):
            parse_fields([_input("Due", key="due"), _input("Due date", key="due")])

    def test_at_most_three_fields_show_on_the_card(self) -> None:
        on_card = [_input(f"F{n}", on_card=True) for n in range(4)]

        with pytest.raises(InvalidCardFields, match=re.escape("Up to 3 fields show on the card.")):
            parse_fields(on_card)

    def test_at_most_twenty_fields(self) -> None:
        too_many = [_input(f"F{n}") for n in range(MAX_FIELDS + 1)]

        with pytest.raises(InvalidCardFields, match=re.escape("A board has up to 20 fields.")):
            parse_fields(too_many)


@pytest.mark.unit
class TestCheckTypeChanges:
    def test_a_known_key_keeps_its_type(self) -> None:
        known = {"deadline": KnownField(FieldType.DATE, archived=True)}

        assert check_type_changes(known, (DEADLINE, RISK), drop_old_values=False) == frozenset()

    def test_an_active_field_with_another_type_is_refused(self) -> None:
        changed = FieldSpec(key="deadline", name="Deadline", type=FieldType.TEXT)
        known = {"deadline": KnownField(FieldType.DATE, archived=False)}

        message = "“Deadline” is a date field and stays one. Give a new field another name."
        with pytest.raises(CardFieldTypeChanged, match=f"^{re.escape(message)}$"):
            check_type_changes(known, (changed,), drop_old_values=True)

    def test_a_removed_field_with_another_type_asks_to_drop_its_values(self) -> None:
        changed = FieldSpec(key="deadline", name="Deadline", type=FieldType.TEXT)
        known = {"deadline": KnownField(FieldType.DATE, archived=True)}

        message = "“Deadline” was a date field; its old values will be dropped."
        with pytest.raises(RemovedFieldRetyped, match=f"^{re.escape(message)}$"):
            check_type_changes(known, (changed,), drop_old_values=False)

    def test_a_removed_field_confirmed_comes_back_retyped(self) -> None:
        changed = FieldSpec(key="deadline", name="Deadline", type=FieldType.TEXT)
        known = {
            "deadline": KnownField(FieldType.DATE, archived=True),
            "risk": KnownField(FieldType.SELECT, archived=False),
        }

        retyped = check_type_changes(known, (changed, RISK), drop_old_values=True)

        assert retyped == frozenset({"deadline"})


@pytest.mark.unit
class TestEdits:
    def test_removes_a_field_by_key(self) -> None:
        assert without_field((DEADLINE, RISK, NOTES), "risk") == (DEADLINE, NOTES)

    def test_sets_whether_a_field_shows_on_the_card(self) -> None:
        assert with_field_on_card((DEADLINE, RISK), "risk", on_card=True) == (
            DEADLINE,
            FieldSpec(
                key="risk",
                name="Risk",
                type=FieldType.SELECT,
                options=("Low", "High"),
                on_card=True,
            ),
        )

    @pytest.mark.parametrize(
        ("key", "offset", "order"),
        [
            ("risk", -1, ("risk", "deadline", "notes")),
            ("risk", 1, ("deadline", "notes", "risk")),
            ("deadline", -1, ("deadline", "risk", "notes")),
            ("notes", 1, ("deadline", "risk", "notes")),
        ],
    )
    def test_moves_a_field_up_or_down_within_the_list(
        self, key: str, offset: int, order: tuple[str, ...]
    ) -> None:
        moved = with_field_moved((DEADLINE, RISK, NOTES), key, offset)

        assert tuple(field.key for field in moved) == order
