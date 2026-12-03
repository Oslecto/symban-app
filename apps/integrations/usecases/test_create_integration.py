from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.events import AgentEvent, agent_event
from apps.agents.domain.exceptions import ActingAgentOnAnotherBoard
from apps.agents.factories import AgentFactory
from apps.agents.models import ProcessedEvent
from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.factories import ColumnFactory
from apps.integrations.domain.email import DEFAULT_EMAIL, email_json
from apps.integrations.domain.exceptions import (
    IntegrationNameAlreadyTaken,
    InvalidIntegrationName,
    UnknownPreset,
)
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json
from apps.integrations.models import Integration
from apps.integrations.usecases import create_integration
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.boards.models import Column


@pytest.fixture
def column(db: None) -> "Column":
    return ColumnFactory.create(name="Inbox")


def _create(
    column: "Column", actor: Actor, name: str = "Sentry", event: AgentEvent | None = None
) -> Integration:
    return create_integration.execute(
        column.board.workspace_id, column.pk, name, "generic_json", event=event, actor=actor
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateIntegration:
    def test_a_person_creates_one_on_the_columns_board(self, column: "Column") -> None:
        created = _create(column, a_person(), name="  Sentry   prod ")

        row = Integration.objects.get(pk=created.pk)
        assert (row.board_id, row.column_id, row.name, row.preset) == (
            column.board_id,
            column.pk,
            "Sentry prod",
            "generic_json",
        )

    def test_it_starts_with_the_presets_mapping_and_no_secret(self, column: "Column") -> None:
        row = Integration.objects.get(pk=_create(column, a_person()).pk)

        assert (row.title_template, row.description_template, row.group_by_template) == (
            "{title}",
            "{description}",
            "",
        )
        assert (row.enabled, row.verification, row.secret, row.token_hash) == (True, "", "", "")
        assert (row.action_rules, row.close_column_id) == ({}, None)

    def test_a_provider_preset_starts_with_its_mapping_and_rules(self, column: "Column") -> None:
        created = create_integration.execute(
            column.board.workspace_id, column.pk, "Sentry", "sentry", actor=a_person()
        )

        row = Integration.objects.get(pk=created.pk)
        assert (row.preset, row.title_template, row.group_by_template) == (
            "sentry",
            "{data.issue.shortId}: {data.issue.title}",
            "{data.issue.id}",
        )
        assert row.action_rules == {
            "created": "create",
            "resolved": "close",
            "unresolved": "reopen",
            "assigned": "comment",
            "archived": "comment",
        }

    def test_a_public_form_starts_with_the_generic_request_form(self, column: "Column") -> None:
        created = create_integration.execute(
            column.board.workspace_id, column.pk, "Requests", "form", actor=a_person()
        )

        row = Integration.objects.get(pk=created.pk)
        assert (row.preset, row.form, row.action_rules) == ("form", form_json(DEFAULT_FORM), {})
        assert (row.verification, row.assignee_agent_id) == ("", None)

    def test_the_retired_signups_preset_is_refused(self, column: "Column") -> None:
        # K326.5: sign-ups reach a generic JSON integration through its URL.
        with pytest.raises(UnknownPreset, match=r"^Pick one of the presets: .*, email\.$"):
            create_integration.execute(
                column.board.workspace_id, column.pk, "Sign-ups", "signups", actor=a_person()
            )

        assert Integration.objects.count() == 0

    def test_an_email_integration_starts_with_no_address_and_takes_nobodys_email(
        self, column: "Column"
    ) -> None:
        created = create_integration.execute(
            column.board.workspace_id, column.pk, "Alerts", "email", actor=a_person()
        )

        row = Integration.objects.get(pk=created.pk)
        assert (row.preset, row.email, row.address_token) == (
            "email",
            email_json(DEFAULT_EMAIL),
            "",
        )
        assert (row.verification, row.assignee_agent_id, row.form, row.action_rules) == (
            "",
            None,
            {},
            {},
        )

    def test_replay_a_public_form_is_created_once(self, column: "Column") -> None:
        agent = AgentFactory.create(board=column.board)
        event = agent_event(agent.pk, "form-1")

        first = create_integration.execute(
            column.board.workspace_id,
            column.pk,
            "Requests",
            "form",
            event,
            actor=Actor.agent(agent.pk),
        )
        again = create_integration.execute(
            column.board.workspace_id,
            column.pk,
            "Requests",
            "form",
            event,
            actor=Actor.agent(agent.pk),
        )

        assert again == first
        assert Integration.objects.filter(preset="form").count() == 1

    def test_its_public_id_is_random_and_prefixed(self, column: "Column") -> None:
        first = _create(column, a_person(), name="One")
        second = _create(column, a_person(), name="Two")

        assert first.public_id.startswith("ig_")
        assert len(first.public_id) >= 3 + 16
        assert first.public_id != second.public_id

    def test_an_agent_of_the_board_creates_one(self, column: "Column") -> None:
        agent = AgentFactory.create(board=column.board)

        created = _create(column, Actor.agent(agent.pk))

        assert Integration.objects.get(pk=created.pk).board_id == column.board_id

    def test_an_agent_of_another_board_is_refused(self, column: "Column") -> None:
        other = ColumnFactory.create(board__workspace=column.board.workspace)
        agent = AgentFactory.create(board=other.board)

        with pytest.raises(ActingAgentOnAnotherBoard):
            _create(column, Actor.agent(agent.pk))
        assert not Integration.objects.exists()

    def test_a_column_of_another_workspace_reads_as_missing(self, column: "Column") -> None:
        elsewhere = ColumnFactory.create()

        with pytest.raises(ColumnNotFound):
            create_integration.execute(
                column.board.workspace_id, elsewhere.pk, "Sentry", "generic_json", actor=a_person()
            )

    @pytest.mark.parametrize(
        ("name", "preset", "error"),
        [(" ", "generic_json", InvalidIntegrationName), ("Sentry", "jira", UnknownPreset)],
    )
    def test_invalid_input_creates_nothing(
        self, column: "Column", name: str, preset: str, error: type[Exception]
    ) -> None:
        with pytest.raises(error):
            create_integration.execute(
                column.board.workspace_id, column.pk, name, preset, actor=a_person()
            )
        assert not Integration.objects.exists()

    def test_a_name_taken_on_the_board_is_refused(self, column: "Column") -> None:
        _create(column, a_person(), name="Sentry")

        with pytest.raises(IntegrationNameAlreadyTaken):
            _create(column, a_person(), name="sentry")

    def test_replay_answers_the_first_integration_and_creates_nothing(
        self, column: "Column"
    ) -> None:
        agent = AgentFactory.create(board=column.board)
        event = agent_event(agent.pk, "create-1")

        first = _create(column, Actor.agent(agent.pk), name="Sentry", event=event)
        again = _create(column, Actor.agent(agent.pk), name="Other", event=event)

        assert again == first
        assert list(Integration.objects.values_list("name", flat=True)) == ["Sentry"]
        assert ProcessedEvent.objects.filter(agent=agent, event_id="create-1").count() == 1

    def test_a_refused_call_releases_its_event_id(self, column: "Column") -> None:
        agent = AgentFactory.create(board=column.board)
        event = agent_event(agent.pk, "create-1")
        _create(column, a_person(), name="Sentry")

        with pytest.raises(IntegrationNameAlreadyTaken):
            _create(column, Actor.agent(agent.pk), name="Sentry", event=event)
        created = _create(column, Actor.agent(agent.pk), name="Sentry 2", event=event)

        assert created.name == "Sentry 2"
