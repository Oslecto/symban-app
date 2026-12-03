from collections.abc import Callable
from dataclasses import replace

import pytest

from apps.integrations.domain.edits import (
    AssigneeChange,
    CloseColumnChange,
    IntegrationEdit,
    IntegrationSettings,
    apply_edit,
    check_closing_column,
    check_edit_fits,
    integration_changes,
    parse_integration_edit,
)
from apps.integrations.domain.email import DEFAULT_EMAIL, EmailEdit, EmailSettings, ReplyMode
from apps.integrations.domain.entities import GroupedDone, Mapping
from apps.integrations.domain.exceptions import (
    ClosingColumnIsDestination,
    EmailMappingIsFixed,
    EmptyIntegrationEdit,
    FormMappingIsFixed,
    InvalidActionPath,
    InvalidActionRules,
    InvalidEmailSettings,
    InvalidForm,
    InvalidGroupedDone,
    InvalidIntegrationName,
    InvalidTemplate,
    NotAForm,
    NotAnEmailIntegration,
)
from apps.integrations.domain.public_form import DEFAULT_FORM, FormEdit
from apps.integrations.domain.rules import Action, MoveTo

CURRENT = IntegrationSettings(
    name="Sentry",
    column_id=10,
    mapping=Mapping("{title}", "{description}", ""),
    assignee_agent_id=None,
    on_grouped_done=GroupedDone.REOPEN,
    action_rules={"created": Action.CREATE},
    close_column_id=None,
)


@pytest.mark.unit
class TestParseIntegrationEdit:
    def test_normalizes_every_given_field(self) -> None:
        edit = parse_integration_edit(
            name=" Sentry  prod ",
            column_id=11,
            title_template="{t}",
            description_template="",
            group_by_template="{id}",
            assignee=AssigneeChange(3),
            on_grouped_done="new",
            action_rules={"resolved": "close"},
            close_column=CloseColumnChange(12),
        )

        assert edit == IntegrationEdit(
            name="Sentry prod",
            column_id=11,
            title_template="{t}",
            description_template="",
            group_by_template="{id}",
            assignee=AssigneeChange(3),
            on_grouped_done=GroupedDone.NEW,
            action_rules={"resolved": Action.CLOSE},
            close_column=CloseColumnChange(12),
        )

    def test_fields_left_out_stay_none(self) -> None:
        assert parse_integration_edit(column_id=4) == IntegrationEdit(column_id=4)

    def test_an_edit_with_nothing_is_refused(self) -> None:
        with pytest.raises(EmptyIntegrationEdit, match=r"^Give at least one field to change\.$"):
            parse_integration_edit()

    @pytest.mark.parametrize(
        ("parse", "error"),
        [
            (lambda: parse_integration_edit(name=" "), InvalidIntegrationName),
            (lambda: parse_integration_edit(title_template=" "), InvalidTemplate),
            (lambda: parse_integration_edit(description_template="{x"), InvalidTemplate),
            (lambda: parse_integration_edit(group_by_template="x" * 501), InvalidTemplate),
            (lambda: parse_integration_edit(on_grouped_done="keep"), InvalidGroupedDone),
            (lambda: parse_integration_edit(action_rules={"x": "drop"}), InvalidActionRules),
        ],
    )
    def test_refuses_an_invalid_field(
        self, parse: Callable[[], IntegrationEdit], error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            parse()


@pytest.mark.unit
class TestIntegrationChanges:
    def test_lists_the_fields_whose_value_differs_in_a_fixed_order(self) -> None:
        edit = IntegrationEdit(
            close_column=CloseColumnChange(13),
            action_rules={"created": Action.CREATE, "resolved": Action.CLOSE},
            on_grouped_done=GroupedDone.NEW,
            assignee=AssigneeChange(3),
            group_by_template="{id}",
            description_template="{description}",
            title_template="{t}",
            column_id=11,
            name="sentry",
        )

        assert integration_changes(edit, CURRENT) == (
            "name",
            "column_id",
            "title_template",
            "group_by_template",
            "assignee_agent_id",
            "on_grouped_done",
            "action_rules",
            "close_column_id",
        )

    def test_the_values_it_already_has_change_nothing(self) -> None:
        edit = IntegrationEdit(
            name="Sentry",
            column_id=10,
            assignee=AssigneeChange(None),
            action_rules={"created": Action.CREATE},
            close_column=CloseColumnChange(None),
        )

        assert integration_changes(edit, CURRENT) == ()

    def test_clearing_an_assignee_is_a_change(self) -> None:
        current = IntegrationSettings(**{**CURRENT.__dict__, "assignee_agent_id": 3})

        assert integration_changes(IntegrationEdit(assignee=AssigneeChange(None)), current) == (
            "assignee_agent_id",
        )


@pytest.mark.unit
class TestApplyEdit:
    def test_takes_each_field_from_the_edit_or_else_keeps_it(self) -> None:
        edit = IntegrationEdit(description_template="", group_by_template="{id}", column_id=12)

        assert apply_edit(edit, CURRENT) == IntegrationSettings(
            name="Sentry",
            column_id=12,
            mapping=Mapping("{title}", "", "{id}"),
            assignee_agent_id=None,
            on_grouped_done=GroupedDone.REOPEN,
            action_rules={"created": Action.CREATE},
            close_column_id=None,
        )

    def test_rules_and_the_closing_column_are_replaced(self) -> None:
        edit = IntegrationEdit(action_rules={}, close_column=CloseColumnChange(7))

        found = apply_edit(edit, CURRENT)

        assert (found.action_rules, found.close_column_id) == ({}, 7)
        back = apply_edit(IntegrationEdit(close_column=CloseColumnChange(None)), found)
        assert back.close_column_id is None

    def test_an_assignee_change_replaces_the_assignee(self) -> None:
        assert (
            apply_edit(IntegrationEdit(assignee=AssigneeChange(5)), CURRENT).assignee_agent_id == 5
        )


@pytest.mark.unit
class TestCheckClosingColumn:
    def test_the_closing_column_cannot_be_the_destination(self) -> None:
        settings = IntegrationSettings(**{**CURRENT.__dict__, "close_column_id": CURRENT.column_id})

        with pytest.raises(ClosingColumnIsDestination, match="must not be the column new tasks"):
            check_closing_column(settings)

    @pytest.mark.parametrize("close_column_id", [None, 11])
    def test_another_column_or_the_last_one_is_fine(self, close_column_id: int | None) -> None:
        settings = IntegrationSettings(**{**CURRENT.__dict__, "close_column_id": close_column_id})

        assert check_closing_column(settings) is settings


FORM = replace(CURRENT, action_rules={}, form=DEFAULT_FORM)


@pytest.mark.unit
class TestPublicFormEdits:
    def test_parses_the_form_edit(self) -> None:
        edit = parse_integration_edit(form={"title": " Ask  us "})

        assert edit == IntegrationEdit(form=FormEdit(title="Ask us"))

    def test_a_form_edit_is_checked(self) -> None:
        with pytest.raises(InvalidForm):
            parse_integration_edit(form={"title": ""})

    def test_the_form_is_edited_and_listed_as_one_change(self) -> None:
        edit = IntegrationEdit(form=FormEdit(title="Ask us"))

        assert apply_edit(edit, FORM).form == replace(DEFAULT_FORM, title="Ask us")
        assert integration_changes(edit, FORM) == ("form",)

    def test_a_form_kept_is_no_change(self) -> None:
        edit = IntegrationEdit(form=FormEdit(title=DEFAULT_FORM.title))

        assert integration_changes(edit, FORM) == ()

    def test_another_preset_has_no_form_to_edit(self) -> None:
        edit = IntegrationEdit(form=FormEdit(title="Ask us"))

        with pytest.raises(NotAForm):
            check_edit_fits(edit, CURRENT)
        with pytest.raises(NotAForm):
            apply_edit(edit, CURRENT)

    @pytest.mark.parametrize(
        "edit",
        [
            IntegrationEdit(title_template="{subject}"),
            IntegrationEdit(description_template=""),
            IntegrationEdit(group_by_template=""),
            IntegrationEdit(assignee=AssigneeChange(3)),
        ],
    )
    def test_a_forms_mapping_and_assignee_are_fixed(self, edit: IntegrationEdit) -> None:
        with pytest.raises(FormMappingIsFixed):
            check_edit_fits(edit, FORM)

    @pytest.mark.parametrize(
        "edit",
        [
            IntegrationEdit(name="Requests", assignee=AssigneeChange(None)),
            IntegrationEdit(form=FormEdit(title="Ask")),
        ],
    )
    def test_a_form_takes_the_rest(self, edit: IntegrationEdit) -> None:
        check_edit_fits(edit, FORM)

    def test_any_edit_fits_another_preset(self) -> None:
        check_edit_fits(IntegrationEdit(title_template="{t}", assignee=AssigneeChange(3)), CURRENT)


EMAIL = replace(
    CURRENT, name="Alerts", mapping=Mapping("{subject}", "{text}", ""), email=DEFAULT_EMAIL
)


@pytest.mark.unit
class TestEmailEdits:
    def test_parses_the_email_edit(self) -> None:
        edit = parse_integration_edit(email={"allowed_senders": ["Ana@Example.com"]})

        assert edit == IntegrationEdit(email=EmailEdit(allowed_senders=("ana@example.com",)))

    def test_an_email_edit_is_checked(self) -> None:
        with pytest.raises(InvalidEmailSettings):
            parse_integration_edit(email={"replies": "maybe"})

    def test_the_settings_are_edited_and_listed_as_one_change(self) -> None:
        edit = IntegrationEdit(email=EmailEdit(accept_any=True, replies=ReplyMode.NEW))

        assert apply_edit(edit, EMAIL).email == EmailSettings(
            accept_any=True, replies=ReplyMode.NEW
        )
        assert integration_changes(edit, EMAIL) == ("email",)

    def test_settings_kept_are_no_change(self) -> None:
        edit = IntegrationEdit(email=EmailEdit(accept_any=False))

        assert integration_changes(edit, EMAIL) == ()

    @pytest.mark.parametrize("current", [CURRENT, FORM])
    def test_another_preset_has_no_email_settings(self, current: IntegrationSettings) -> None:
        edit = IntegrationEdit(email=EmailEdit(accept_any=True))

        with pytest.raises(NotAnEmailIntegration):
            check_edit_fits(edit, current)
        with pytest.raises(NotAnEmailIntegration):
            apply_edit(edit, current)

    def test_an_email_integration_has_no_form(self) -> None:
        with pytest.raises(NotAForm):
            check_edit_fits(IntegrationEdit(form=FormEdit(title="Ask")), EMAIL)

    @pytest.mark.parametrize(
        "edit",
        [
            IntegrationEdit(title_template="{subject}"),
            IntegrationEdit(description_template=""),
            IntegrationEdit(group_by_template=""),
            IntegrationEdit(assignee=AssigneeChange(3)),
        ],
    )
    def test_its_mapping_and_assignee_are_fixed(self, edit: IntegrationEdit) -> None:
        with pytest.raises(EmailMappingIsFixed):
            check_edit_fits(edit, EMAIL)

    @pytest.mark.parametrize(
        "edit",
        [
            IntegrationEdit(name="Inbox", column_id=11, assignee=AssigneeChange(None)),
            IntegrationEdit(email=EmailEdit(keep_attachments=False)),
        ],
    )
    def test_it_takes_the_rest(self, edit: IntegrationEdit) -> None:
        check_edit_fits(edit, EMAIL)


@pytest.mark.unit
class TestActionPathEdits:
    def test_parses_the_event_field(self) -> None:
        assert parse_integration_edit(action_path=" event ") == IntegrationEdit(action_path="event")

    def test_an_empty_event_field_is_an_edit_that_clears_it(self) -> None:
        assert parse_integration_edit(action_path="") == IntegrationEdit(action_path="")

    def test_refuses_an_event_field_that_is_no_path(self) -> None:
        with pytest.raises(InvalidActionPath):
            parse_integration_edit(action_path="{event}")

    def test_parses_a_move_rule(self) -> None:
        edit = parse_integration_edit(action_rules={"first_card": {"move_to": 101}})

        assert edit == IntegrationEdit(action_rules={"first_card": MoveTo(101)})

    def test_the_event_field_is_edited_and_listed_before_the_rules(self) -> None:
        edit = IntegrationEdit(action_rules={"signup": MoveTo(9)}, action_path="event")

        assert apply_edit(edit, CURRENT).action_path == "event"
        assert integration_changes(edit, CURRENT) == ("action_path", "action_rules")

    def test_the_same_event_field_is_no_change(self) -> None:
        current = replace(CURRENT, action_path="event")

        assert integration_changes(IntegrationEdit(action_path="event"), current) == ()
