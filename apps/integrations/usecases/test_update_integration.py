from dataclasses import replace

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard, AgentArchived, AgentNotFound
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.integrations.domain.edits import AssigneeChange, CloseColumnChange, IntegrationEdit
from apps.integrations.domain.email import (
    DEFAULT_EMAIL,
    EmailEdit,
    EmailSettings,
    ReplyMode,
    email_json,
)
from apps.integrations.domain.entities import GroupedDone
from apps.integrations.domain.exceptions import (
    AssigneeOnAnotherBoard,
    ClosingColumnIsDestination,
    EmailMappingIsFixed,
    FormMappingIsFixed,
    IntegrationNameAlreadyTaken,
    IntegrationNotFound,
    InvalidActionPath,
    InvalidActionRules,
    InvalidForm,
    NotAForm,
    NotAnEmailIntegration,
)
from apps.integrations.domain.public_form import (
    DEFAULT_FORM,
    FieldKind,
    FormEdit,
    FormField,
    form_json,
    parse_form_edit,
)
from apps.integrations.domain.rules import Action, MoveTo
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationFactory,
)
from apps.integrations.models import Integration
from apps.integrations.usecases import update_integration
from apps.workspaces.factories import a_person


@pytest.fixture
def integration(db: None) -> Integration:
    return IntegrationFactory.create(name="Sentry")


def _update(
    integration: Integration,
    edit: IntegrationEdit,
    actor: Actor | None = None,
    event: AgentEvent | None = None,
) -> update_integration.UpdatedIntegration:
    return update_integration.execute(
        integration.board.workspace_id,
        integration.pk,
        edit,
        actor=actor or a_person(),
        event=event,
    )


def _stored(integration: Integration) -> Integration:
    return Integration.objects.get(pk=integration.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateIntegration:
    def test_a_person_changes_every_setting(self, integration: Integration) -> None:
        column = ColumnFactory.create(board=integration.board)
        agent = AgentFactory.create(board=integration.board)
        edit = IntegrationEdit(
            name="Sentry prod",
            column_id=column.pk,
            title_template="{t}",
            description_template="",
            group_by_template="{id}",
            assignee=AssigneeChange(agent.pk),
        )

        result = _update(integration, edit)

        row = _stored(integration)
        assert (row.name, row.column_id, row.assignee_agent_id) == (
            "Sentry prod",
            column.pk,
            agent.pk,
        )
        assert (row.title_template, row.description_template, row.group_by_template) == (
            "{t}",
            "",
            "{id}",
        )
        assert result.changed == (
            "name",
            "column_id",
            "title_template",
            "description_template",
            "group_by_template",
            "assignee_agent_id",
        )
        assert result.integration.name == "Sentry prod"

    def test_a_field_left_out_keeps_its_value(self, integration: Integration) -> None:
        _update(integration, IntegrationEdit(on_grouped_done=GroupedDone.NEW))

        row = _stored(integration)
        assert (row.name, row.on_grouped_done, row.title_template) == ("Sentry", "new", "{title}")

    def test_clearing_the_assignee(self, integration: Integration) -> None:
        agent = AgentFactory.create(board=integration.board)
        _update(integration, IntegrationEdit(assignee=AssigneeChange(agent.pk)))

        result = _update(integration, IntegrationEdit(assignee=AssigneeChange(None)))

        assert (_stored(integration).assignee_agent_id, result.changed) == (
            None,
            ("assignee_agent_id",),
        )

    def test_idempotent_same_values_change_nothing(self, integration: Integration) -> None:
        result = _update(integration, IntegrationEdit(name="Sentry", title_template="{title}"))

        assert result.changed == ()

    def test_an_agent_of_another_board_is_refused(self, integration: Integration) -> None:
        other = BoardFactory.create(workspace=integration.board.workspace)
        agent = AgentFactory.create(board=other)

        with pytest.raises(ActingAgentOnAnotherBoard):
            _update(integration, IntegrationEdit(name="Mine"), Actor.agent(agent.pk))
        assert _stored(integration).name == "Sentry"

    def test_an_integration_of_another_workspace_reads_as_missing(
        self, integration: Integration
    ) -> None:
        with pytest.raises(IntegrationNotFound):
            update_integration.execute(
                BoardFactory.create().workspace_id,
                integration.pk,
                IntegrationEdit(name="x"),
                actor=a_person(),
            )

    def test_the_column_must_be_on_the_integrations_board(self, integration: Integration) -> None:
        elsewhere = ColumnFactory.create(board__workspace=integration.board.workspace)

        with pytest.raises(ColumnNotFound):
            _update(integration, IntegrationEdit(column_id=elsewhere.pk))

    def test_a_column_of_another_workspace_reads_as_missing(self, integration: Integration) -> None:
        with pytest.raises(ColumnNotFound):
            _update(integration, IntegrationEdit(column_id=ColumnFactory.create().pk))

    def test_the_assignee_must_be_an_agent_of_the_board(self, integration: Integration) -> None:
        other = BoardFactory.create(workspace=integration.board.workspace)
        agent = AgentFactory.create(board=other)

        with pytest.raises(AssigneeOnAnotherBoard):
            _update(integration, IntegrationEdit(assignee=AssigneeChange(agent.pk)))

    def test_an_assignee_of_another_workspace_reads_as_missing(
        self, integration: Integration
    ) -> None:
        with pytest.raises(AgentNotFound):
            _update(integration, IntegrationEdit(assignee=AssigneeChange(AgentFactory.create().pk)))

    def test_an_archived_assignee_is_refused(self, integration: Integration) -> None:
        agent = AgentFactory.create(board=integration.board, archived_at=timezone.now())

        with pytest.raises(AgentArchived):
            _update(integration, IntegrationEdit(assignee=AssigneeChange(agent.pk)))

    def test_a_taken_name_is_refused(self, integration: Integration) -> None:
        IntegrationFactory.create(column=integration.column, name="GitHub")

        with pytest.raises(IntegrationNameAlreadyTaken):
            _update(integration, IntegrationEdit(name="github"))

    def test_replay_answers_the_first_result_and_changes_nothing(
        self, integration: Integration
    ) -> None:
        agent = AgentFactory.create(board=integration.board)
        actor, event = Actor.agent(agent.pk), agent_event(agent.pk, "edit-1")

        first = _update(integration, IntegrationEdit(name="One"), actor, event=event)
        again = _update(integration, IntegrationEdit(name="Two"), actor, event=event)

        assert (again.integration, again.changed) == (first.integration, ("name",))
        assert _stored(integration).name == "One"
        assert ProcessedEvent.objects.filter(agent=agent, event_id="edit-1").count() == 1


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateActionRules:
    def test_edits_the_rules_and_the_closing_column(self) -> None:
        integration = IntegrationFactory.create(preset="sentry", action_rules={"created": "create"})
        done = ColumnFactory.create(board=integration.board, name="Done")
        edit = IntegrationEdit(
            action_rules={"created": Action.CREATE, "resolved": Action.IGNORE},
            close_column=CloseColumnChange(done.pk),
        )

        result = _update(integration, edit)

        row = _stored(integration)
        assert (row.action_rules, row.close_column_id) == (
            {"created": "create", "resolved": "ignore"},
            done.pk,
        )
        assert result.changed == ("action_rules", "close_column_id")

    def test_none_closes_in_the_last_column_again(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        done = ColumnFactory.create(board=integration.board)
        Integration.objects.filter(pk=integration.pk).update(close_column=done)

        _update(integration, IntegrationEdit(close_column=CloseColumnChange(None)))

        assert _stored(integration).close_column_id is None

    def test_the_closing_column_must_be_on_the_integrations_board(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        elsewhere = ColumnFactory.create()

        with pytest.raises(ColumnNotFound):
            _update(integration, IntegrationEdit(close_column=CloseColumnChange(elsewhere.pk)))

        assert _stored(integration).close_column_id is None

    def test_a_preset_without_actions_takes_no_rules(self, integration: Integration) -> None:
        with pytest.raises(InvalidActionRules, match="generic_json deliveries have no action"):
            _update(integration, IntegrationEdit(action_rules={"x": Action.CREATE}))

        assert _stored(integration).action_rules == {}


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateMoveRules:
    def test_generic_json_reads_an_event_field_and_moves_by_it(
        self, integration: Integration
    ) -> None:
        later = ColumnFactory.create(board=integration.board, name="Agent connected")
        edit = IntegrationEdit(
            action_path="event",
            group_by_template="{user_id}",
            action_rules={"signup": Action.CREATE, "agent_connected": MoveTo(later.pk)},
        )

        result = _update(integration, edit)

        row = _stored(integration)
        assert (row.action_path, row.action_rules) == (
            "event",
            {"signup": "create", "agent_connected": {"move_to": later.pk}},
        )
        assert result.changed == ("group_by_template", "action_path", "action_rules")

    def test_idempotent_the_same_move_rules_change_nothing(self, integration: Integration) -> None:
        later = ColumnFactory.create(board=integration.board)
        edit = IntegrationEdit(
            action_path="event", group_by_template="{id}", action_rules={"a": MoveTo(later.pk)}
        )
        _update(integration, edit)

        assert _update(integration, edit).changed == ()

    def test_only_generic_json_has_an_event_field(self) -> None:
        sentry = IntegrationFactory.create(preset="sentry")

        with pytest.raises(InvalidActionPath, match="Only a generic JSON"):
            _update(sentry, IntegrationEdit(action_path="action"))

        assert _stored(sentry).action_path == ""

    def test_a_column_of_another_board_is_refused(self, integration: Integration) -> None:
        elsewhere = ColumnFactory.create()
        edit = IntegrationEdit(
            action_path="event", group_by_template="{id}", action_rules={"a": MoveTo(elsewhere.pk)}
        )

        with pytest.raises(ColumnNotFound):
            _update(integration, edit)

        assert _stored(integration).action_rules == {}

    def test_a_move_without_group_by_is_refused(self, integration: Integration) -> None:
        later = ColumnFactory.create(board=integration.board)
        edit = IntegrationEdit(action_path="event", action_rules={"a": MoveTo(later.pk)})

        with pytest.raises(InvalidActionRules, match="needs Group by"):
            _update(integration, edit)

        assert _stored(integration).action_rules == {}

    def test_clearing_group_by_under_a_move_rule_is_refused(self, integration: Integration) -> None:
        later = ColumnFactory.create(board=integration.board)
        _update(
            integration,
            IntegrationEdit(
                action_path="event", group_by_template="{id}", action_rules={"a": MoveTo(later.pk)}
            ),
        )

        with pytest.raises(InvalidActionRules, match="needs Group by"):
            _update(integration, IntegrationEdit(group_by_template=""))

        assert _stored(integration).group_by_template == "{id}"

    def test_rules_need_the_event_field_to_be_kept(self, integration: Integration) -> None:
        _update(
            integration,
            IntegrationEdit(action_path="event", action_rules={"signup": Action.CREATE}),
        )

        with pytest.raises(InvalidActionRules, match="no action"):
            _update(integration, IntegrationEdit(action_path=""))

        assert _stored(integration).action_path == "event"


@pytest.mark.integration
@pytest.mark.django_db
class TestClosingColumnIsNotTheDestination:
    def test_closing_into_the_destination_is_refused(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")

        with pytest.raises(ClosingColumnIsDestination):
            _update(
                integration, IntegrationEdit(close_column=CloseColumnChange(integration.column_id))
            )

        assert _stored(integration).close_column_id is None

    def test_moving_the_destination_onto_the_closing_column_is_refused(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        done = ColumnFactory.create(board=integration.board)
        Integration.objects.filter(pk=integration.pk).update(close_column=done)

        with pytest.raises(ClosingColumnIsDestination):
            _update(integration, IntegrationEdit(column_id=done.pk))

        assert _stored(integration).column_id == integration.column_id


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateEmailIntegration:
    def test_edits_the_given_settings_and_keeps_the_rest(self) -> None:
        integration = EmailIntegrationFactory.create()
        edit = IntegrationEdit(
            email=EmailEdit(allowed_senders=("ana@example.com", "@corp.io"), replies=ReplyMode.NEW)
        )

        result = _update(integration, edit)

        assert _stored(integration).email == email_json(
            EmailSettings(("ana@example.com", "@corp.io"), False, ReplyMode.NEW, True)
        )
        assert result.changed == ("email",)

    def test_idempotent_the_same_settings_change_nothing(self) -> None:
        integration = EmailIntegrationFactory.create()

        result = _update(integration, IntegrationEdit(email=EmailEdit(accept_any=False)))

        assert result.changed == ()
        assert _stored(integration).email == email_json(DEFAULT_EMAIL)

    def test_replay_answers_the_first_result_and_changes_nothing(self) -> None:
        integration = EmailIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)
        event = agent_event(agent.pk, "email-edit-1")
        _update(
            integration,
            IntegrationEdit(email=EmailEdit(allowed_senders=("ana@example.com",))),
            Actor.agent(agent.pk),
            event,
        )

        again = _update(
            integration,
            IntegrationEdit(email=EmailEdit(accept_any=True)),
            Actor.agent(agent.pk),
            event,
        )

        assert again.changed == ("email",)
        assert _stored(integration).email == email_json(
            EmailSettings(allowed_senders=("ana@example.com",))
        )
        assert ProcessedEvent.objects.filter(agent=agent, event_id="email-edit-1").count() == 1

    def test_its_mapping_and_assignee_are_fixed(self) -> None:
        integration = EmailIntegrationFactory.create()

        with pytest.raises(EmailMappingIsFixed):
            _update(integration, IntegrationEdit(title_template="{x}"))

        assert _stored(integration).title_template == "{subject}"

    def test_another_preset_has_no_email_settings(self, integration: Integration) -> None:
        with pytest.raises(NotAnEmailIntegration):
            _update(integration, IntegrationEdit(email=EmailEdit(accept_any=True)))

        assert _stored(integration).email == {}


def _form_edit(**parts: object) -> FormEdit:
    return parse_form_edit(parts)


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePublicForm:
    def test_edits_the_given_parts_and_keeps_the_rest(self) -> None:
        integration = FormIntegrationFactory.create()
        edit = IntegrationEdit(
            form=_form_edit(
                title="Ask the team",
                fields=[{"label": "Team", "kind": "short_text", "required": True}],
                embed_origins=["https://example.com"],
            )
        )

        result = _update(integration, edit)

        expected = replace(
            DEFAULT_FORM,
            title="Ask the team",
            extras=(FormField("Team", FieldKind.SHORT_TEXT, required=True),),
            embed_origins=("https://example.com",),
        )
        assert _stored(integration).form == form_json(expected)
        assert result.changed == ("form",)

    def test_idempotent_the_same_form_changes_nothing(self) -> None:
        integration = FormIntegrationFactory.create()

        result = _update(integration, IntegrationEdit(form=_form_edit(title="Send us a request")))

        assert result.changed == ()
        assert _stored(integration).form == form_json(DEFAULT_FORM)

    def test_replay_answers_the_first_result_and_changes_nothing(self) -> None:
        integration = FormIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)
        event = agent_event(agent.pk, "form-edit-1")
        _update(
            integration,
            IntegrationEdit(form=_form_edit(title="First")),
            Actor.agent(agent.pk),
            event,
        )

        again = _update(
            integration,
            IntegrationEdit(form=_form_edit(title="Second")),
            Actor.agent(agent.pk),
            event,
        )

        assert again.changed == ("form",)
        assert _stored(integration).form["title"] == "First"
        assert ProcessedEvent.objects.filter(agent=agent, event_id="form-edit-1").count() == 1

    def test_two_fields_with_one_label_are_refused(self) -> None:
        integration = FormIntegrationFactory.create()
        edit = IntegrationEdit(form=_form_edit(fields=[{"label": "subject", "kind": "short_text"}]))

        with pytest.raises(InvalidForm):
            _update(integration, edit)
        assert _stored(integration).form == form_json(DEFAULT_FORM)

    def test_a_form_takes_its_name_column_and_grouping(self) -> None:
        integration = FormIntegrationFactory.create()
        column = ColumnFactory.create(board=integration.board)

        result = _update(
            integration,
            IntegrationEdit(name="Requests", column_id=column.pk, on_grouped_done=GroupedDone.NEW),
        )

        assert result.changed == ("name", "column_id", "on_grouped_done")

    @pytest.mark.parametrize(
        "edit",
        [
            IntegrationEdit(title_template="{subject}!"),
            IntegrationEdit(description_template=""),
            IntegrationEdit(group_by_template="{email}"),
        ],
    )
    def test_its_mapping_is_fixed(self, edit: IntegrationEdit) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(FormMappingIsFixed):
            _update(integration, edit)

    def test_it_assigns_no_agent(self) -> None:
        integration = FormIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(FormMappingIsFixed):
            _update(integration, IntegrationEdit(assignee=AssigneeChange(agent.pk)))
        assert _stored(integration).assignee_agent_id is None

    def test_clearing_the_assignee_of_a_form_changes_nothing(self) -> None:
        integration = FormIntegrationFactory.create()

        assert _update(integration, IntegrationEdit(assignee=AssigneeChange(None))).changed == ()

    def test_another_preset_has_no_form(self, integration: Integration) -> None:
        with pytest.raises(NotAForm):
            _update(integration, IntegrationEdit(form=_form_edit(title="Ask")))
        assert _stored(integration).form == {}
