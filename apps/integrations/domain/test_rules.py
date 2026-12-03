import pytest

from apps.integrations._payload_helpers import real_payload
from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import InvalidActionPath, InvalidActionRules
from apps.integrations.domain.rules import (
    MAX_ACTION_PATH_LENGTH,
    MAX_ACTION_RULES,
    MAX_EVENT_LENGTH,
    PRESET_EVENTS,
    Action,
    Events,
    MoveTo,
    Rule,
    Triggered,
    check_action_path_fits,
    check_rules_fit,
    events_of,
    parse_action_path,
    parse_action_rules,
    rules_json,
    triggered_action,
)

SENTRY = PRESET_EVENTS[Preset.SENTRY]
GITHUB = PRESET_EVENTS[Preset.GITHUB_ISSUES]
ISSUE = {"Sentry-Hook-Resource": "issue"}


@pytest.mark.unit
class TestPresetEvents:
    def test_every_preset_says_which_events_it_takes(self) -> None:
        assert set(PRESET_EVENTS) == set(Preset)

    def test_sentry_takes_issue_webhooks_and_acts_on_their_action(self) -> None:
        assert (
            Events(
                header="Sentry-Hook-Resource",
                value="issue",
                action_path="action",
                default_rules={
                    "created": Action.CREATE,
                    "resolved": Action.CLOSE,
                    "unresolved": Action.REOPEN,
                    "assigned": Action.COMMENT,
                    "archived": Action.COMMENT,
                },
            )
            == SENTRY
        )

    def test_github_takes_issues_events_and_acts_on_their_action(self) -> None:
        assert (
            Events(
                header="X-GitHub-Event",
                value="issues",
                action_path="action",
                default_rules={
                    "opened": Action.CREATE,
                    "edited": Action.COMMENT,
                    "closed": Action.CLOSE,
                    "reopened": Action.REOPEN,
                },
            )
            == GITHUB
        )

    @pytest.mark.parametrize(
        "preset", [Preset.GENERIC_JSON, Preset.TYPEFORM, Preset.TALLY, Preset.EMAIL]
    )
    def test_the_others_take_every_delivery_as_a_new_task(self, preset: Preset) -> None:
        assert PRESET_EVENTS[preset] == Events()


@pytest.mark.unit
class TestTriggeredAction:
    def test_a_preset_without_actions_always_creates(self) -> None:
        found = triggered_action(Events(), {}, {}, {"action": "deleted"})

        assert found == Triggered(Action.CREATE, "")

    @pytest.mark.parametrize(
        ("action", "expected"),
        [
            ("created", Action.CREATE),
            ("resolved", Action.CLOSE),
            ("unresolved", Action.REOPEN),
            ("assigned", Action.COMMENT),
            ("archived", Action.COMMENT),
        ],
    )
    def test_sentry_issue_actions_follow_the_rules(self, action: str, expected: Action) -> None:
        payload = real_payload("sentry_issue_created.json", action=action)

        found = triggered_action(SENTRY, SENTRY.default_rules, ISSUE, payload)

        assert found == Triggered(expected, action)

    @pytest.mark.parametrize(
        ("name", "expected"),
        [
            ("github_issues_opened.json", Triggered(Action.CREATE, "opened")),
            ("github_issues_edited.json", Triggered(Action.COMMENT, "edited")),
            ("github_issues_reopened.json", Triggered(Action.REOPEN, "reopened")),
        ],
    )
    def test_github_issue_actions_follow_the_rules(self, name: str, expected: Triggered) -> None:
        found = triggered_action(
            GITHUB, GITHUB.default_rules, {"X-GitHub-Event": "issues"}, real_payload(name)
        )

        assert found == expected

    def test_the_integrations_own_rules_win(self) -> None:
        payload = real_payload("sentry_issue_created.json", action="resolved")

        found = triggered_action(SENTRY, {"resolved": Action.IGNORE}, ISSUE, payload)

        assert found == Triggered(Action.IGNORE, "resolved")

    def test_an_action_without_a_rule_is_ignored(self) -> None:
        payload = real_payload("github_issues_opened.json", action="labeled")

        found = triggered_action(
            GITHUB, GITHUB.default_rules, {"X-GitHub-Event": "issues"}, payload
        )

        assert found == Triggered(Action.IGNORE, "labeled")

    @pytest.mark.parametrize("headers", [{}, {"Sentry-Hook-Resource": "installation"}])
    def test_another_resource_is_ignored(self, headers: dict[str, str]) -> None:
        payload = real_payload("sentry_issue_created.json")

        assert triggered_action(SENTRY, SENTRY.default_rules, headers, payload) == Triggered(
            Action.IGNORE, ""
        )

    def test_the_event_header_ignores_case_and_spaces(self) -> None:
        payload = real_payload("sentry_issue_created.json")

        found = triggered_action(
            SENTRY, SENTRY.default_rules, {"Sentry-Hook-Resource": " Issue "}, payload
        )

        assert found == Triggered(Action.CREATE, "created")

    @pytest.mark.parametrize("payload", [{}, {"action": 3}, {"action": None}, []])
    def test_a_payload_without_a_text_action_is_ignored(self, payload: object) -> None:
        found = triggered_action(SENTRY, {"3": Action.CREATE}, ISSUE, payload)

        assert found == Triggered(Action.IGNORE, "")

    def test_a_long_action_is_cut_to_fit(self) -> None:
        found = triggered_action(SENTRY, {}, ISSUE, {"action": "x" * 100})

        assert found == Triggered(Action.IGNORE, "x" * MAX_EVENT_LENGTH)


@pytest.mark.unit
class TestParseActionRules:
    def test_reads_each_value_as_an_action(self) -> None:
        rules = parse_action_rules({"opened": "create", "closed": "ignore"})

        assert rules == {"opened": Action.CREATE, "closed": Action.IGNORE}

    def test_no_rules_is_valid(self) -> None:
        assert parse_action_rules({}) == {}

    @pytest.mark.parametrize("value", [[], "create", None])
    def test_refuses_what_is_not_an_object(self, value: object) -> None:
        with pytest.raises(InvalidActionRules, match="an object"):
            parse_action_rules(value)

    @pytest.mark.parametrize("action", ["delete", 1, None])
    def test_refuses_an_unknown_action(self, action: object) -> None:
        with pytest.raises(InvalidActionRules, match="create, comment, close, reopen, ignore or"):
            parse_action_rules({"created": action})

    @pytest.mark.parametrize("value", ["", "  ", "x" * (MAX_EVENT_LENGTH + 1)])
    def test_refuses_a_blank_or_long_value(self, value: str) -> None:
        with pytest.raises(InvalidActionRules, match=f"1 to {MAX_EVENT_LENGTH} characters"):
            parse_action_rules({value: "create"})

    def test_refuses_too_many_rules(self) -> None:
        rules = {f"a{n}": "create" for n in range(MAX_ACTION_RULES + 1)}

        with pytest.raises(InvalidActionRules, match=f"At most {MAX_ACTION_RULES}"):
            parse_action_rules(rules)


@pytest.mark.unit
class TestCheckRulesFit:
    @pytest.mark.parametrize("preset", list(Preset))
    def test_no_rules_fit_any_preset(self, preset: Preset) -> None:
        check_rules_fit(preset, {})

    @pytest.mark.parametrize("preset", [Preset.SENTRY, Preset.GITHUB_ISSUES])
    def test_rules_fit_a_preset_with_actions(self, preset: Preset) -> None:
        check_rules_fit(preset, {"x": Action.CREATE})

    @pytest.mark.parametrize(
        "preset", [Preset.GENERIC_JSON, Preset.TYPEFORM, Preset.TALLY, Preset.EMAIL]
    )
    def test_a_preset_without_actions_takes_no_rules(self, preset: Preset) -> None:
        with pytest.raises(InvalidActionRules, match=f"^{preset.value} deliveries have no action"):
            check_rules_fit(preset, {"x": Action.CREATE})

    def test_generic_json_takes_rules_once_it_has_an_event_field(self) -> None:
        check_rules_fit(Preset.GENERIC_JSON, {"x": Action.CREATE}, action_path="event")

    def test_a_move_needs_group_by(self) -> None:
        with pytest.raises(InvalidActionRules, match="Move to column needs Group by"):
            check_rules_fit(Preset.SENTRY, {"x": MoveTo(3)}, group_by=" ")

    def test_a_move_with_group_by_fits(self) -> None:
        check_rules_fit(Preset.SENTRY, {"x": MoveTo(3)}, group_by="{data.issue.id}")


@pytest.mark.unit
class TestMoveRules:
    def test_reads_a_move_to_a_column(self) -> None:
        rules = parse_action_rules({"signup": "create", "agent_connected": {"move_to": 100}})

        assert rules == {"signup": Action.CREATE, "agent_connected": MoveTo(100)}

    @pytest.mark.parametrize(
        "rule",
        [
            "move",
            {"move_to": 0},
            {"move_to": "100"},
            {"move_to": True},
            {"move_to": 1, "x": 2},
            {"to": 1},
        ],
    )
    def test_refuses_a_move_without_a_column(self, rule: object) -> None:
        with pytest.raises(InvalidActionRules, match="move_to"):
            parse_action_rules({"agent_connected": rule})

    def test_stores_a_move_as_an_object(self) -> None:
        stored = rules_json({"signup": Action.CREATE, "first_card": MoveTo(101)})

        assert stored == {"signup": "create", "first_card": {"move_to": 101}}

    def test_a_move_rule_triggers_a_move_to_its_column(self) -> None:
        found = triggered_action(
            Events(action_path="event"), {"first_card": MoveTo(101)}, {}, {"event": "first_card"}
        )

        assert found == Triggered(Action.MOVE, "first_card", move_to=101)

    def test_the_moved_column_round_trips_through_its_stored_form(self) -> None:
        rules: dict[str, Rule] = {"a": MoveTo(7), "b": Action.CLOSE}

        assert parse_action_rules(rules_json(rules)) == rules


@pytest.mark.unit
class TestActionPath:
    def test_generic_json_reads_its_action_from_the_event_field(self) -> None:
        assert events_of(Preset.GENERIC_JSON, "event") == Events(action_path="event")

    def test_without_an_event_field_every_delivery_creates(self) -> None:
        assert events_of(Preset.GENERIC_JSON, "") == Events()

    def test_a_preset_keeps_its_own_path(self) -> None:
        assert events_of(Preset.SENTRY, "") == SENTRY

    def test_the_path_is_trimmed(self) -> None:
        assert parse_action_path("  data.kind ") == "data.kind"

    def test_an_empty_path_clears_it(self) -> None:
        assert parse_action_path("  ") == ""

    @pytest.mark.parametrize("path", ["a b", "{event}", "x" * (MAX_ACTION_PATH_LENGTH + 1)])
    def test_refuses_a_path_that_is_not_one(self, path: str) -> None:
        with pytest.raises(InvalidActionPath, match="Event field"):
            parse_action_path(path)

    def test_only_generic_json_has_an_event_field(self) -> None:
        with pytest.raises(InvalidActionPath, match="Only a generic JSON"):
            check_action_path_fits(Preset.SENTRY, "action")

    @pytest.mark.parametrize("preset", list(Preset))
    def test_an_empty_path_fits_any_preset(self, preset: Preset) -> None:
        check_action_path_fits(preset, "")

    def test_generic_json_takes_a_path(self) -> None:
        check_action_path_fits(Preset.GENERIC_JSON, "event")
