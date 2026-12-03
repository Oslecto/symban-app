import re

import pytest

from apps.integrations.domain.exceptions import InvalidTemplate
from apps.integrations.domain.templates import Rendered, check_template, render, value_at

SENTRY_LIKE = {
    "action": "created",
    "data": {
        "issue": {
            "id": "1170820242",
            "shortId": "SYMBAN-1A",
            "title": "ZeroDivisionError: division by zero",
            "count": 3,
            "isUnhandled": True,
            "assignedTo": None,
            "tags": [{"key": "env", "value": "prod"}, {"key": "level", "value": "error"}],
            "metadata": {"type": "ZeroDivisionError", "filename": "app.py"},
        }
    },
}


@pytest.mark.unit
class TestRender:
    def test_replaces_each_path_with_its_value(self) -> None:
        result = render("{data.issue.shortId}: {data.issue.title}", SENTRY_LIKE)

        assert result == Rendered("SYMBAN-1A: ZeroDivisionError: division by zero", ())

    def test_numeric_segments_index_lists(self) -> None:
        result = render("{data.issue.tags.1.value}", SENTRY_LIKE)

        assert result == Rendered("error", ())

    def test_index_zero_reads_the_first_item(self) -> None:
        assert value_at({"items": ["a", "b"]}, "items.0") == "a"

    @pytest.mark.parametrize("index", ["²", "\u0661"])
    def test_a_unicode_digit_is_no_list_index(self, index: str) -> None:
        # K192: "²".isdigit() is True and int("²") raised; Arabic-Indic "1" was index 1.
        assert value_at({"items": ["a", "b", "c"]}, f"items.{index}") is None

    def test_numbers_and_booleans_render_as_json_scalars(self) -> None:
        result = render("{data.issue.count} {data.issue.isUnhandled}", SENTRY_LIKE)

        assert result == Rendered("3 true", ())

    def test_null_renders_empty_and_is_not_missing(self) -> None:
        assert render("[{data.issue.assignedTo}]", SENTRY_LIKE) == Rendered("[]", ())

    def test_objects_and_lists_render_as_compact_json(self) -> None:
        result = render("{data.issue.metadata} {data.issue.tags.0}", SENTRY_LIKE)

        assert result == Rendered(
            '{"type":"ZeroDivisionError","filename":"app.py"} {"key":"env","value":"prod"}', ()
        )

    def test_non_ascii_text_is_kept(self) -> None:
        assert render("{t}", {"t": {"a": "ação"}}) == Rendered('{"a":"ação"}', ())

    @pytest.mark.parametrize(
        "path",
        [
            "data.issue.nope",
            "data.issue.tags.9.value",
            "data.issue.tags.key",
            "data.issue.title.length",
            "data.issue.tags.-1",
        ],
    )
    def test_a_missing_path_renders_empty_and_is_reported(self, path: str) -> None:
        assert render(f"<{{{path}}}>", SENTRY_LIKE) == Rendered("<>", (path,))

    def test_each_missing_path_is_reported_once_in_order(self) -> None:
        result = render("{b} {a} {b}", {})

        assert result == Rendered("  ", ("b", "a"))

    def test_double_braces_are_literal_braces(self) -> None:
        assert render("{{action}} = {action}}}", SENTRY_LIKE) == Rendered("{action} = created}", ())

    def test_spaces_around_a_path_are_ignored(self) -> None:
        assert render("{ action }", SENTRY_LIKE) == Rendered("created", ())

    def test_a_top_level_list_payload_is_indexed(self) -> None:
        assert render("{0.name}", [{"name": "first"}]) == Rendered("first", ())

    def test_a_limit_stops_the_text_at_that_length(self) -> None:
        assert render("ab{t}{t}cd", {"t": "xyz"}, limit=6) == Rendered("abxyzx", ())

    def test_paths_after_the_limit_are_still_checked_for_missing(self) -> None:
        assert render("{t}{gone}", {"t": "long"}, limit=2) == Rendered("lo", ("gone",))

    def test_text_without_placeholders_is_kept(self) -> None:
        assert render("New response", {}) == Rendered("New response", ())


@pytest.mark.unit
class TestCheckTemplate:
    @pytest.mark.parametrize("template", ["", "plain", "{a.b.0}", "{{literal}}", "{ a }"])
    def test_valid_templates_pass(self, template: str) -> None:
        check_template(template)

    @pytest.mark.parametrize(
        ("template", "message"),
        [
            ("{title", "Close every { with a }, or write {{ for a literal {."),
            ("title}", "Open every } with a {, or write }} for a literal }."),
            ("{}", "Write a path between { and }, like {data.title}."),
            ("{ }", "Write a path between { and }, like {data.title}."),
            ("{a..b}", "A path cannot have an empty part: {a..b}."),
            ("{a.}", "A path cannot have an empty part: {a.}."),
            ("{a{b}}", "Close every { with a }, or write {{ for a literal {."),
        ],
    )
    def test_malformed_templates_are_refused(self, template: str, message: str) -> None:
        with pytest.raises(InvalidTemplate, match=re.escape(message)):
            check_template(template)

    def test_render_refuses_a_malformed_template_too(self) -> None:
        with pytest.raises(InvalidTemplate):
            render("{title", {"title": "x"})


@pytest.mark.unit
class TestAnswersHelper:
    def test_renders_a_forms_answers_one_per_line(self) -> None:
        payload = {
            "data": {"fields": [{"label": "Name", "value": "Ana"}, {"label": "Age", "value": 40}]}
        }

        rendered = render("Answers:\n{@answers}", payload)

        assert rendered == Rendered("Answers:\nName: Ana\nAge: 40", ())

    def test_a_payload_that_is_no_form_misses_it(self) -> None:
        assert render("x{@answers}", {"title": "t"}) == Rendered("x", ("@answers",))

    def test_respects_the_limit(self) -> None:
        payload = {"data": {"fields": [{"label": "Name", "value": "Ana"}]}}

        assert render("{@answers}", payload, limit=4) == Rendered("Name", ())

    @pytest.mark.parametrize("template", ["{@nope}", "{@answers.0}", "{@}"])
    def test_an_unknown_helper_is_refused(self, template: str) -> None:
        with pytest.raises(InvalidTemplate, match="Unknown helper"):
            check_template(template)
