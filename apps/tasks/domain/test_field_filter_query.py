from datetime import date

import pytest

from apps.boards.domain.card_fields import FieldSpec, FieldType
from apps.tasks.domain.field_filter_query import (
    describe,
    filters_from_query,
    query_pairs,
    requested_pairs,
)
from apps.tasks.domain.field_filters import Condition, FieldFilter, TaskIds, parse_field_filters

DUE = FieldSpec(key="due", name="Due", type=FieldType.DATE)
NOTES = FieldSpec(key="notes", name="Notes", type=FieldType.LONG_TEXT)
PR = FieldSpec(key="pr", name="PR", type=FieldType.URL)
ESTIMATE = FieldSpec(key="estimate", name="Estimate", type=FieldType.NUMBER)
RISK = FieldSpec(key="risk", name="Risk", type=FieldType.SELECT, options=("Low", "Mid", "High"))
FIELDS = (DUE, NOTES, PR, ESTIMATE, RISK)
TODAY = date(2026, 11, 20)


def _url(query: dict[str, list[str]]) -> tuple[FieldFilter, ...]:
    return filters_from_query(FIELDS, query)


@pytest.mark.unit
class TestFiltersFromQuery:
    def test_the_url_grammar_gives_the_same_filters_as_list_tasks(self) -> None:
        query = {
            "f.risk.in": ["high", "Low"],
            "f.notes.has": [" deploy "],
            "f.due.min": ["2026-11-01"],
            "f.due.max": ["2026-11-30"],
            "f.pr": ["empty"],
            "f.estimate.max": ["5"],
        }
        same = parse_field_filters(
            FIELDS,
            (),
            {
                "risk": {"in": ["high", "Low"]},
                "notes": {"has": " deploy "},
                "due": {"min": "2026-11-01", "max": "2026-11-30"},
                "pr": {"is": "empty"},
                "estimate": {"max": "5"},
            },
        )

        assert _url(query) == same
        assert [f.spec.key for f in _url(query)] == ["due", "notes", "pr", "estimate", "risk"]

    def test_set_and_empty_name_the_condition(self) -> None:
        assert _url({"f.pr": ["set"], "f.due": ["empty"]}) == (
            FieldFilter(DUE, Condition.EMPTY),
            FieldFilter(PR, Condition.SET),
        )

    @pytest.mark.parametrize(
        "query",
        [
            {"f.size": ["set"]},
            {"f.pr": ["maybe"]},
            {"f.pr": ["set", "empty"]},
            {"f.pr.in": ["x"]},
            {"f.risk.in": ["Huge"]},
            {"f.risk.has": ["Low"]},
            {"f.notes.has": ["a", "b"]},
            {"f.notes.has": ["  "]},
            {"f.due.min": ["tomorrow"]},
            {"f.due.min": ["2026-12-01"], "f.due.max": ["2026-11-01"]},
            {"f.estimate.min": ["1", "2"]},
            {"f.risk.in": ["Low"], "f.risk.has": ["Low"]},
            {"f.due.min": [""], "f.due.max": [""]},
            {"f.risk.oops": ["Low"]},
            {"risk": ["Low"]},
        ],
    )
    def test_an_unknown_key_or_bad_value_is_dropped(self, query: dict[str, list[str]]) -> None:
        assert _url(query) == ()

    def test_a_bad_field_does_not_drop_the_good_one(self) -> None:
        assert _url({"f.pr": ["set"], "f.due.min": ["soon"]}) == (FieldFilter(PR, Condition.SET),)

    def test_an_unknown_option_drops_only_itself(self) -> None:
        assert _url({"f.risk.in": ["Huge", "low"]}) == (
            FieldFilter(RISK, Condition.ANY_OF, options=("Low",)),
        )

    def test_the_apply_form_names_the_condition_and_its_other_inputs_are_ignored(self) -> None:
        # The panel's radio is f.<key>; the inputs of the other conditions
        # may still be sent without JS.
        assert _url({"f.risk": ["in"], "f.risk.in": ["Mid"]}) == (
            FieldFilter(RISK, Condition.ANY_OF, options=("Mid",)),
        )
        assert _url({"f.risk": ["set"], "f.risk.in": ["Mid"]}) == (
            FieldFilter(RISK, Condition.SET),
        )
        assert _url({"f.due": ["range"], "f.due.min": [""], "f.due.max": ["2026-11-30"]}) == (
            FieldFilter(DUE, Condition.RANGE, high="2026-11-30"),
        )
        assert _url({"f.notes": ["has"], "f.notes.has": ["x"], "f.notes.in": ["y"]}) == (
            FieldFilter(NOTES, Condition.CONTAINS, text="x"),
        )
        assert _url({"f.risk": ["in"]}) == ()


@pytest.mark.unit
class TestQueryPairs:
    def test_the_canonical_form_in_board_order(self) -> None:
        filters = _url(
            {
                "f.risk.in": ["high", "Low"],
                "f.notes.has": [" deploy "],
                "f.due.max": ["2026-11-30"],
                "f.due.min": ["2026-11-01"],
                "f.pr": ["set"],
                "f.estimate.min": ["3.0"],
            }
        )

        assert query_pairs(filters) == [
            ("f.due.min", "2026-11-01"),
            ("f.due.max", "2026-11-30"),
            ("f.notes.has", "deploy"),
            ("f.pr", "set"),
            ("f.estimate.min", "3"),
            ("f.risk.in", "Low"),
            ("f.risk.in", "High"),
        ]

    def test_a_canonical_query_reads_back_as_itself(self) -> None:
        pairs = [("f.due.max", "2026-11-30"), ("f.pr", "empty"), ("f.risk.in", "Mid")]
        query: dict[str, list[str]] = {}
        for key, value in pairs:
            query.setdefault(key, []).append(value)

        assert query_pairs(_url(query)) == pairs

    def test_requested_pairs_are_the_f_keys_as_sent(self) -> None:
        query = {
            "labels": ["1"],
            "f.risk.in": ["High", "Low"],
            "subtasks": ["hide"],
            "f.pr": ["set"],
        }

        assert requested_pairs(query) == [
            ("f.risk.in", "High"),
            ("f.risk.in", "Low"),
            ("f.pr", "set"),
        ]


@pytest.mark.unit
class TestDescribe:
    @pytest.mark.parametrize(
        ("query", "text"),
        [
            ({"f.pr": ["set"]}, "has a value"),
            ({"f.pr": ["empty"]}, "is empty"),
            ({"f.risk.in": ["High", "Low"]}, "Low or High"),
            ({"f.notes.has": ["Deploy"]}, "contains “Deploy”"),
            ({"f.estimate.min": ["3"], "f.estimate.max": ["5"]}, "3 \u2013 5"),
            ({"f.estimate.min": ["3"]}, "≥ 3"),
            ({"f.estimate.max": ["5"]}, "≤ 5"),
            ({"f.due.min": ["2026-11-01"], "f.due.max": ["2026-11-30"]}, "Nov 1 \u2013 Nov 30"),
            ({"f.due.max": ["2027-01-02"]}, "≤ Jan 2, 2027"),
        ],
    )
    def test_the_chip_text(self, query: dict[str, list[str]], text: str) -> None:
        (only,) = _url(query)
        assert describe(only, TODAY) == text


@pytest.mark.unit
def test_task_ids_say_whether_a_task_passes() -> None:
    assert TaskIds(frozenset({1}), exclude=False).passes(1)
    assert not TaskIds(frozenset({1}), exclude=False).passes(2)
    assert not TaskIds(frozenset({1}), exclude=True).passes(1)
    assert TaskIds(frozenset({1}), exclude=True).passes(2)
