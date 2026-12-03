from typing import ClassVar

import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.exceptions import InvalidFieldFilter
from apps.tasks.domain.field_filters import (
    Condition,
    FieldFilter,
    TaskIds,
    filters_key,
    matching_task_ids,
    parse_field_filters,
    task_matches,
)

DUE = FieldSpec(key="due", name="Due", type=FieldType.DATE)
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.LONG_TEXT)
OWNER = FieldSpec(key="owner", name="Owner", type=FieldType.TEXT)
PR = FieldSpec(key="pr", name="PR", type=FieldType.URL)
ESTIMATE = FieldSpec(key="estimate", name="Estimate", type=FieldType.NUMBER)
RISK = FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "Mid", "High"))
FIELDS = (DUE, NOTES, OWNER, PR, ESTIMATE, RISK)


def _parse(raw: dict[str, object], archived: tuple[str, ...] = ()) -> tuple[FieldFilter, ...]:
    return parse_field_filters(FIELDS, archived, raw)


def _one(key: str, condition: object) -> FieldFilter:
    (only,) = _parse({key: condition})
    return only


@pytest.mark.unit
class TestParse:
    def test_each_condition_in_its_stored_form(self) -> None:
        assert _parse(
            {
                "risk": {"in": ["high", " low ", "High"]},
                "pr": {"is": "set"},
                "notes": {"has": "  Deploy  "},
                "estimate": {"min": "3.0", "max": 10},
                "due": {"max": "2026-11-30"},
                "owner": {"is": "empty"},
            }
        ) == (
            FieldFilter(DUE, Condition.RANGE, high="2026-11-30"),
            FieldFilter(NOTES, Condition.CONTAINS, text="Deploy"),
            FieldFilter(OWNER, Condition.EMPTY),
            FieldFilter(PR, Condition.SET),
            FieldFilter(ESTIMATE, Condition.RANGE, low="3", high="10"),
            FieldFilter(RISK, Condition.ANY_OF, options=("Low", "High")),
        )

    def test_no_filters(self) -> None:
        assert _parse({}) == ()

    @pytest.mark.parametrize(
        ("raw", "message"),
        [
            (
                {"size": {"is": "set"}},
                "This board has no field “size”. get_board lists its fields.",
            ),
            ({"old": {"is": "set"}}, "The field “old” is archived."),
            ({"pr": "set"}, "Filter “PR” with one of {is}, {in}, {has}, {min, max}."),
            ({"pr": {}}, "Filter “PR” with one of {is}, {in}, {has}, {min, max}."),
            (
                {"pr": {"is": "set", "has": "x"}},
                "Filter “PR” with one of {is}, {in}, {has}, {min, max}.",
            ),
            ({"pr": {"like": "x"}}, "Filter “PR” with one of {is}, {in}, {has}, {min, max}."),
            ({"pr": {"is": "yes"}}, "“PR” takes is: set or empty."),
            ({"owner": {"in": ["Ana"]}}, "“Owner” takes in only as a select field."),
            ({"risk": {"in": []}}, "“Risk” takes in as a list of its options."),
            ({"risk": {"in": "High"}}, "“Risk” takes in as a list of its options."),
            ({"risk": {"in": ["Huge"]}}, "“Risk” takes one of: Low, Mid, High."),
            ({"risk": {"in": [""]}}, "“Risk” takes in as a list of its options."),
            ({"estimate": {"has": "3"}}, "“Estimate” takes has only as a text or link field."),
            ({"notes": {"has": "  "}}, "“Notes” takes has as text."),
            ({"notes": {"has": 3}}, "“Notes” takes has as text."),
            ({"notes": {"has": "x" * 201}}, "“Notes” takes has up to 200 characters."),
            ({"risk": {"min": "Low"}}, "“Risk” takes min and max only as a number or date field."),
            ({"due": {"min": "2026-02-30"}}, "“Due” takes a date as YYYY-MM-DD."),
            ({"due": {"min": ""}}, "“Due” takes min and max as values."),
            ({"estimate": {"min": "x"}}, "“Estimate” takes a number."),
            ({"estimate": {"min": 10, "max": 9}}, "“Estimate” takes min up to max."),
        ],
    )
    def test_a_bad_filter_is_refused(self, raw: dict[str, object], message: str) -> None:
        with pytest.raises(InvalidFieldFilter) as raised:
            _parse(raw, archived=("old",))
        assert str(raised.value) == message


@pytest.mark.unit
class TestMatches:
    @pytest.mark.parametrize(
        ("key", "condition", "stored", "expected"),
        [
            ("pr", {"is": "set"}, "https://x.io", True),
            ("pr", {"is": "set"}, None, False),
            ("pr", {"is": "empty"}, None, True),
            ("pr", {"is": "empty"}, "https://x.io", False),
            ("risk", {"in": ["Low", "High"]}, "High", True),
            ("risk", {"in": ["Low", "High"]}, "Mid", False),
            ("risk", {"in": ["Low"]}, None, False),
            ("notes", {"has": "DEPLOY"}, "Ready to deploy today", True),
            ("notes", {"has": "deploy"}, "Ready to ship", False),
            ("notes", {"has": "deploy"}, None, False),
            # Numbers compare as numbers: "10" is above "9".
            ("estimate", {"min": 9}, "10", True),
            ("estimate", {"max": 9}, "10", False),
            ("estimate", {"min": 3, "max": 3}, "3", True),
            ("estimate", {"min": -1.5}, "-2", False),
            ("estimate", {"min": 0}, None, False),
            ("due", {"min": "2026-11-01", "max": "2026-11-30"}, "2026-11-30", True),
            ("due", {"min": "2026-11-01", "max": "2026-11-30"}, "2026-12-01", False),
            ("due", {"max": "2026-11-30"}, "2025-01-01", True),
        ],
    )
    def test_one_filter(
        self, key: str, condition: object, stored: str | None, expected: bool
    ) -> None:
        assert _one(key, condition).matches(stored) is expected

    def test_every_filter_must_match(self) -> None:
        filters = _parse({"risk": {"in": ["High"]}, "pr": {"is": "empty"}})
        assert task_matches(filters, {"risk": "High"}) is True
        assert task_matches(filters, {"risk": "High", "pr": "https://x.io"}) is False
        assert task_matches(filters, {}) is False


@pytest.mark.unit
class TestMatchingTaskIds:
    VALUES: ClassVar[dict[int, dict[str, str]]] = {
        1: {"risk": "High", "pr": "https://x.io"},
        2: {"risk": "High"},
        3: {"pr": "https://y.io"},
    }

    def test_a_filter_that_needs_a_value_keeps_the_tasks_that_match(self) -> None:
        filters = _parse({"risk": {"in": ["High"]}, "pr": {"is": "empty"}})
        assert matching_task_ids(filters, self.VALUES) == TaskIds(frozenset({2}), exclude=False)

    def test_only_is_empty_leaves_out_the_tasks_that_do_not_match(self) -> None:
        # Task 4 has no value at all: it is in no row, and it matches.
        filters = _parse({"pr": {"is": "empty"}})
        assert matching_task_ids(filters, self.VALUES) == TaskIds(frozenset({1, 3}), exclude=True)


@pytest.mark.unit
class TestFiltersKey:
    def test_the_same_filters_give_the_same_key(self) -> None:
        one = _parse({"risk": {"in": ["high", "Low"]}, "estimate": {"min": "3.0"}})
        other = _parse({"estimate": {"min": 3}, "risk": {"in": ["Low", "HIGH"]}})
        assert filters_key(one) == filters_key(other)
        assert filters_key(one) != filters_key(_parse({"estimate": {"min": 3}}))

    def test_no_filters_is_an_empty_key(self) -> None:
        assert filters_key(()) == ""

    def test_the_key_is_each_filter_in_list_tasks_form(self) -> None:
        filters = _parse(
            {
                "risk": {"in": ["high"]},
                "notes": {"has": " deploy "},
                "pr": {"is": "set"},
                "due": {"min": "2026-11-01"},
            }
        )
        assert filters_key(filters) == (
            '{"due":{"min":"2026-11-01"},"notes":{"has":"deploy"},'
            '"pr":{"is":"set"},"risk":{"in":["High"]}}'
        )
