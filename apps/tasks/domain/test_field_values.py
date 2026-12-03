import re

import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.exceptions import InvalidFieldValue
from apps.tasks.domain.field_values import (
    CardField,
    field_changes,
    parse_value,
    value_json,
    value_label,
)

DEADLINE = FieldSpec(key="deadline", name="Deadline", type=FieldType.DATE)
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.LONG_TEXT)
OWNER = FieldSpec(key="owner", name="Owner", type=FieldType.TEXT)
PR = FieldSpec(key="pr", name="PR link", type=FieldType.URL)
ESTIMATE = FieldSpec(key="estimate", name="Estimate", type=FieldType.NUMBER)
RISK = FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "High"))


@pytest.mark.unit
class TestParseValue:
    @pytest.mark.parametrize(
        ("spec", "raw", "stored"),
        [
            (OWNER, "  Ana   Lima ", "Ana Lima"),
            (NOTES, "  line 1\nline 2  ", "line 1\nline 2"),
            (PR, "https://github.com/o/r/pull/331", "https://github.com/o/r/pull/331"),
            (PR, " http://example.com ", "http://example.com"),
            (DEADLINE, "2026-11-28", "2026-11-28"),
            (ESTIMATE, 3, "3"),
            (ESTIMATE, 2.5, "2.5"),
            (ESTIMATE, "-0.50", "-0.5"),
            (ESTIMATE, "100", "100"),
            (ESTIMATE, 1e3, "1000"),
            (RISK, "high", "High"),
            (RISK, "Low", "Low"),
        ],
    )
    def test_stores_a_valid_value_in_its_canonical_form(
        self, spec: FieldSpec, raw: object, stored: str
    ) -> None:
        assert parse_value(spec, raw) == stored

    @pytest.mark.parametrize("spec", [OWNER, NOTES, PR, DEADLINE, ESTIMATE, RISK])
    @pytest.mark.parametrize("raw", [None, "", "   "])
    def test_null_or_blank_clears(self, spec: FieldSpec, raw: object) -> None:
        assert parse_value(spec, raw) is None

    @pytest.mark.parametrize(
        ("spec", "raw", "message"),
        [
            (OWNER, "x" * 201, "“Owner” is at most 200 characters."),
            (OWNER, "a\x00b", "“Owner” cannot contain a NUL character."),
            (NOTES, "x" * 5001, "“Notes” is at most 5000 characters."),
            (PR, "ftp://example.com", "“PR link” takes an http(s) link."),
            (PR, "github.com/o/r", "“PR link” takes an http(s) link."),
            (PR, "https://exa mple.com", "“PR link” takes an http(s) link."),
            (PR, "https://" + "a" * 2000, "“PR link” is at most 2000 characters."),
            (DEADLINE, "28/11/2026", "“Deadline” takes a date as YYYY-MM-DD."),
            (DEADLINE, "20261128", "“Deadline” takes a date as YYYY-MM-DD."),
            (DEADLINE, "2026-02-30", "“Deadline” takes a date as YYYY-MM-DD."),
            (ESTIMATE, "three", "“Estimate” takes a number."),
            (ESTIMATE, "NaN", "“Estimate” takes a number."),
            (ESTIMATE, "Infinity", "“Estimate” takes a number."),
            (ESTIMATE, True, "“Estimate” takes a number."),
            (ESTIMATE, "1234567890123456", "“Estimate” takes up to 15 digits."),
            (RISK, "Medium", "“Risk” takes one of: Low, High."),
            (OWNER, 3, "“Owner” takes text."),
            (DEADLINE, ["2026-11-28"], "“Deadline” takes text."),
        ],
    )
    def test_rejects_a_value_the_type_does_not_take(
        self, spec: FieldSpec, raw: object, message: str
    ) -> None:
        with pytest.raises(InvalidFieldValue, match=re.escape(message)):
            parse_value(spec, raw)


@pytest.mark.unit
class TestFieldChanges:
    FIELDS = (DEADLINE, ESTIMATE, RISK)

    def test_keeps_only_the_values_that_differ_from_the_current_ones(self) -> None:
        changes = field_changes(
            self.FIELDS,
            frozenset(),
            {"deadline": "2026-11-28", "risk": "Low"},
            {"deadline": "2026-11-28", "estimate": 2, "risk": None},
        )

        assert changes == ((ESTIMATE, "2"), (RISK, None))

    def test_follows_the_board_order_whatever_the_call_order(self) -> None:
        changes = field_changes(
            self.FIELDS, frozenset(), {}, {"risk": "High", "deadline": None, "estimate": 1}
        )

        assert changes == ((ESTIMATE, "1"), (RISK, "High"))

    def test_clearing_an_empty_field_changes_nothing(self) -> None:
        assert field_changes(self.FIELDS, frozenset(), {}, {"deadline": None, "risk": ""}) == ()

    def test_rejects_an_unknown_key(self) -> None:
        with pytest.raises(
            InvalidFieldValue, match=re.escape("This board has no field “due”. get_board lists")
        ):
            field_changes(self.FIELDS, frozenset(), {}, {"due": "2026-11-28"})

    def test_rejects_an_archived_field(self) -> None:
        with pytest.raises(InvalidFieldValue, match=re.escape("The field “old” is archived.")):
            field_changes(self.FIELDS, frozenset({"old"}), {}, {"old": None})

    def test_one_bad_value_rejects_the_whole_call(self) -> None:
        with pytest.raises(InvalidFieldValue, match="“Risk” takes one of"):
            field_changes(self.FIELDS, frozenset(), {}, {"deadline": "2026-11-28", "risk": "?"})


@pytest.mark.unit
class TestReading:
    @pytest.mark.parametrize(
        ("spec", "stored", "json"),
        [
            (ESTIMATE, "3", 3),
            (ESTIMATE, "-0.5", -0.5),
            (DEADLINE, "2026-11-28", "2026-11-28"),
            (RISK, "High", "High"),
        ],
    )
    def test_a_number_reads_as_a_number_and_the_rest_as_text(
        self, spec: FieldSpec, stored: str, json: object
    ) -> None:
        assert value_json(spec.type, stored) == json

    @pytest.mark.parametrize(
        ("spec", "stored", "label"),
        [
            (DEADLINE, "2026-11-28", "Nov 28, 2026"),
            (DEADLINE, "2027-01-05", "Jan 5, 2027"),
            (ESTIMATE, "2.5", "2.5"),
            (PR, "https://x.dev/p", "https://x.dev/p"),
        ],
    )
    def test_the_timeline_label_reads_a_date_as_people_write_it(
        self, spec: FieldSpec, stored: str, label: str
    ) -> None:
        assert value_label(spec.type, stored) == label


@pytest.mark.unit
class TestShown:
    @pytest.mark.parametrize(
        ("spec", "stored", "shown"),
        [
            (PR, "https://github.com/o/r/pull/339", "PR #339"),
            (PR, "https://docs.example.com/a/b", "docs.example.com"),
            (DEADLINE, "2026-11-28", "Nov 28, 2026"),
            (ESTIMATE, "2.5", "2.5"),
            (RISK, "High", "High"),
            (OWNER, "Ana Lima", "Ana Lima"),
            (NOTES, "line 1\nline 2", "line 1\nline 2"),
            (PR, "", ""),
            (DEADLINE, "", ""),
        ],
    )
    def test_the_read_mode_text_of_each_type(
        self, spec: FieldSpec, stored: str, shown: str
    ) -> None:
        assert CardField(spec, stored).shown == shown
