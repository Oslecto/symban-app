from typing import TYPE_CHECKING

import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.integrations.domain.public_form import DEFAULT_FORM
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationFactory,
)
from apps.integrations.usecases import list_integrations
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.update_integration import TOOL

if TYPE_CHECKING:
    from apps.integrations.models import Integration


def _stored(integration: "Integration") -> "Integration":
    """The row as stored, read through the use case (tools never touch models)."""
    workspace_id = integration.board.workspace_id
    return next(
        i for i in list_integrations.execute(workspace_id, within=None) if i.pk == integration.pk
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateIntegration:
    def test_edits_the_mapping_and_assignee(self) -> None:
        integration = IntegrationFactory.create(name="Sentry")
        agent = AgentFactory.create(board=integration.board, name="Coder")

        result = TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "title_template": "{data.issue.title}",
                "group_by_template": "{data.issue.id}",
                "assignee_agent_id": agent.pk,
                "on_grouped_done": "new",
                "event_id": "e1",
            },
        )

        assert result["changed"] == [
            "title_template",
            "group_by_template",
            "assignee_agent_id",
            "on_grouped_done",
        ]
        assert result["integration"]["assignee"] == {"id": agent.pk, "name": "Coder"}
        row = _stored(integration)
        assert (row.title_template, row.group_by_template, row.on_grouped_done) == (
            "{data.issue.title}",
            "{data.issue.id}",
            "new",
        )

    def test_a_null_assignee_clears_it_and_a_missing_one_keeps_it(self) -> None:
        agent = AgentFactory.create()
        integration = IntegrationFactory.create(column__board=agent.board, assignee_agent=agent)

        kept = TOOL.handler(
            agent, {"integration_id": integration.pk, "name": "Renamed", "event_id": "e1"}
        )
        cleared = TOOL.handler(
            agent, {"integration_id": integration.pk, "assignee_agent_id": None, "event_id": "e2"}
        )

        assert kept["integration"]["assignee"] == {"id": agent.pk, "name": agent.name}
        assert (cleared["integration"]["assignee"], cleared["changed"]) == (
            None,
            ["assignee_agent_id"],
        )

    def test_replay_with_the_same_event_id_answers_the_first_result(self) -> None:
        integration = IntegrationFactory.create(name="Sentry")
        agent = AgentFactory.create(board=integration.board)

        first = TOOL.handler(
            agent, {"integration_id": integration.pk, "name": "A", "event_id": "e1"}
        )
        again = TOOL.handler(
            agent, {"integration_id": integration.pk, "name": "B", "event_id": "e1"}
        )

        assert again == first
        assert _stored(integration).name == "A"

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({}, r"^Give at least one field to change\.$"),
            ({"title_template": "{title"}, r"^Title template: Close every \{"),
            (
                {"integration_id": 999_999, "name": "X"},
                r"^integration_id 999999 is not an integration",
            ),
        ],
    )
    def test_invalid_input_is_a_tool_error(
        self, arguments: dict[str, object], message: str
    ) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(agent, {"integration_id": integration.pk, "event_id": "e1", **arguments})


@pytest.mark.integration
@pytest.mark.django_db
class TestMoveRules:
    def test_sets_the_event_field_and_a_move_rule(self) -> None:
        integration = IntegrationFactory.create(name="Onboarding")
        agent = AgentFactory.create(board=integration.board)
        later = ColumnFactory.create(board=integration.board, name="Agent connected")

        result = TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "action_path": "event",
                "group_by_template": "{user_id}",
                "action_rules": {"signup": "create", "agent_connected": {"move_to": later.pk}},
                "event_id": "e1",
            },
        )

        assert result["changed"] == ["group_by_template", "action_path", "action_rules"]
        assert result["integration"]["action_path"] == "event"
        assert result["integration"]["action_rules"] == {
            "signup": "create",
            "agent_connected": {"move_to": later.pk},
        }
        assert _stored(integration).action_path == "event"

    def test_replay_update_move_rules_changes_once(self) -> None:
        integration = IntegrationFactory.create(group_by_template="{user_id}")
        agent = AgentFactory.create(board=integration.board)
        later = ColumnFactory.create(board=integration.board)
        arguments = {
            "integration_id": integration.pk,
            "action_path": "event",
            "action_rules": {"first_card": {"move_to": later.pk}},
            "event_id": "e1",
        }

        first = TOOL.handler(agent, arguments)
        second = TOOL.handler(agent, arguments)

        assert first["changed"] == second["changed"] == ["action_path", "action_rules"]

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"action_rules": {"a": "create"}}, "no action"),
            ({"action_path": "event", "action_rules": {"a": {"move_to": "x"}}}, "move_to"),
        ],
    )
    def test_invalid_move_rules_are_a_tool_error(
        self, arguments: dict[str, object], message: str
    ) -> None:
        integration = IntegrationFactory.create(group_by_template="{id}")
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(agent, {"integration_id": integration.pk, "event_id": "e1", **arguments})

    def test_a_column_of_another_board_is_a_tool_error(self) -> None:
        integration = IntegrationFactory.create(group_by_template="{id}")
        agent = AgentFactory.create(board=integration.board)
        elsewhere = ColumnFactory.create()

        with pytest.raises(ToolError, match="Column"):
            TOOL.handler(
                agent,
                {
                    "integration_id": integration.pk,
                    "action_path": "event",
                    "action_rules": {"a": {"move_to": elsewhere.pk}},
                    "event_id": "e1",
                },
            )

    def test_a_move_without_group_by_is_a_tool_error(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match="needs Group by"):
            TOOL.handler(
                agent,
                {
                    "integration_id": integration.pk,
                    "action_path": "event",
                    "action_rules": {"a": {"move_to": integration.column_id}},
                    "event_id": "e1",
                },
            )

    def test_only_generic_json_has_an_event_field(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match="Only a generic JSON"):
            TOOL.handler(
                agent,
                {"integration_id": integration.pk, "action_path": "action", "event_id": "e1"},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestActionRules:
    def test_edits_the_rules_and_the_closing_column(self) -> None:
        integration = IntegrationFactory.create(name="Sentry", preset="sentry")
        agent = AgentFactory.create(board=integration.board)
        done = ColumnFactory.create(board=integration.board, name="Done")

        result = TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "action_rules": {"created": "create", "resolved": "close"},
                "close_column_id": done.pk,
                "event_id": "e1",
            },
        )

        assert result["changed"] == ["action_rules", "close_column_id"]
        assert result["integration"]["action_rules"] == {"created": "create", "resolved": "close"}
        assert result["integration"]["close_column"] == {"id": done.pk, "name": "Done"}
        row = _stored(integration)
        assert (row.action_rules, row.close_column_id) == (
            {"created": "create", "resolved": "close"},
            done.pk,
        )

    def test_a_null_closing_column_is_the_last_one_and_a_missing_one_keeps_it(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        agent = AgentFactory.create(board=integration.board)
        done = ColumnFactory.create(board=integration.board)
        TOOL.handler(
            agent,
            {"integration_id": integration.pk, "close_column_id": done.pk, "event_id": "e1"},
        )

        kept = TOOL.handler(
            agent, {"integration_id": integration.pk, "name": "Renamed", "event_id": "e2"}
        )
        cleared = TOOL.handler(
            agent, {"integration_id": integration.pk, "close_column_id": None, "event_id": "e3"}
        )

        assert kept["integration"]["close_column"] == {"id": done.pk, "name": done.name}
        assert cleared["integration"]["close_column"] is None
        assert _stored(integration).close_column_id is None

    def test_rules_for_a_preset_without_actions_are_a_tool_error(self) -> None:
        integration = IntegrationFactory.create(preset="typeform")
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match="typeform deliveries have no action"):
            TOOL.handler(
                agent,
                {
                    "integration_id": integration.pk,
                    "action_rules": {"x": "create"},
                    "event_id": "e1",
                },
            )

    def test_replay_update_rules_changes_once(self) -> None:
        integration = IntegrationFactory.create(preset="github_issues")
        agent = AgentFactory.create(board=integration.board)
        arguments = {
            "integration_id": integration.pk,
            "action_rules": {"opened": "create"},
            "event_id": "e1",
        }

        first = TOOL.handler(agent, arguments)
        second = TOOL.handler(agent, arguments)

        assert first["changed"] == second["changed"] == ["action_rules"]
        assert _stored(integration).action_rules == {"opened": "create"}

    def test_the_schema_names_every_action(self) -> None:
        description = TOOL.input_schema["properties"]["action_rules"]["description"]

        assert 'create, comment, close, reopen, ignore, {"move_to": <column_id>}.' in description

    def test_rules_that_are_not_an_object_are_refused_by_the_domain_too(self) -> None:
        integration = IntegrationFactory.create(preset="sentry")
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match="one of create, comment, close, reopen, ignore"):
            TOOL.handler(
                agent,
                {"integration_id": integration.pk, "action_rules": {"x": "drop"}, "event_id": "e1"},
            )


@pytest.mark.integration
@pytest.mark.django_db
def test_closing_into_the_destination_column_is_a_tool_error() -> None:
    integration = IntegrationFactory.create(preset="sentry")
    agent = AgentFactory.create(board=integration.board)

    with pytest.raises(ToolError, match=r"^The closing column must not be the column new tasks"):
        TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "close_column_id": integration.column_id,
                "event_id": "e1",
            },
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdatePublicForm:
    def test_edits_the_form_and_keeps_the_parts_left_out(self) -> None:
        integration = FormIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        result = TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "form": {
                    "title": "Ask the team",
                    "email": {"label": "Email", "required": False},
                    "fields": [{"label": "Team", "kind": "choice", "options": ["Ops", "Sales"]}],
                    "embed_origins": ["https://example.com"],
                },
                "event_id": "e1",
            },
        )

        form = result["integration"]["form"]
        assert result["changed"] == ["form"]
        assert (form["title"], form["intro"], form["email"]) == (
            "Ask the team",
            DEFAULT_FORM.intro,
            {"label": "Email", "required": False},
        )
        assert form["fields"] == [
            {"label": "Team", "kind": "choice", "required": False, "options": ["Ops", "Sales"]}
        ]
        assert _stored(integration).form == form

    def test_replay_update_form_changes_once(self) -> None:
        integration = FormIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)
        first = TOOL.handler(
            agent, {"integration_id": integration.pk, "form": {"title": "A"}, "event_id": "e1"}
        )

        again = TOOL.handler(
            agent, {"integration_id": integration.pk, "form": {"title": "B"}, "event_id": "e1"}
        )

        assert again == first
        assert _stored(integration).form["title"] == "A"

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"form": {"title": ""}}, r"^The form title is required\.$"),
            ({"title_template": "{subject}"}, r"^A public form's mapping is fixed"),
        ],
    )
    def test_invalid_input_is_a_tool_error(
        self, arguments: dict[str, object], message: str
    ) -> None:
        integration = FormIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(agent, {"integration_id": integration.pk, "event_id": "e1", **arguments})

    def test_another_preset_has_no_form(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=r"^Only a public form"):
            TOOL.handler(
                agent, {"integration_id": integration.pk, "form": {"title": "A"}, "event_id": "e1"}
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateEmailIntegration:
    def test_edits_who_may_send_and_what_replies_do(self) -> None:
        integration = EmailIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        result = TOOL.handler(
            agent,
            {
                "integration_id": integration.pk,
                "email": {"allowed_senders": ["Ana@Example.com", "@corp.io"], "replies": "new"},
                "event_id": "e1",
            },
        )

        assert result["changed"] == ["email"]
        assert result["integration"]["email"] == {
            "address": None,
            "allowed_senders": ["ana@example.com", "@corp.io"],
            "accept_any": False,
            "replies": "new",
            "keep_attachments": True,
            "receiving": False,
        }
        assert _stored(integration).email["allowed_senders"] == ["ana@example.com", "@corp.io"]

    def test_replay_update_email_changes_once(self) -> None:
        integration = EmailIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)
        first = TOOL.handler(
            agent,
            {"integration_id": integration.pk, "email": {"accept_any": True}, "event_id": "e1"},
        )

        again = TOOL.handler(
            agent,
            {"integration_id": integration.pk, "email": {"replies": "new"}, "event_id": "e1"},
        )

        assert again == first
        assert _stored(integration).email["replies"] == "comment"

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"email": {"allowed_senders": ["ana"]}}, r"^Each allowed sender is an address"),
            ({"title_template": "{x}"}, r"^An email integration's mapping is fixed"),
        ],
    )
    def test_invalid_input_is_a_tool_error(
        self, arguments: dict[str, object], message: str
    ) -> None:
        integration = EmailIntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(agent, {"integration_id": integration.pk, "event_id": "e1", **arguments})

    def test_another_preset_has_no_email_settings(self) -> None:
        integration = IntegrationFactory.create()
        agent = AgentFactory.create(board=integration.board)

        with pytest.raises(ToolError, match=r"^Only an email integration"):
            TOOL.handler(
                agent,
                {"integration_id": integration.pk, "email": {"accept_any": True}, "event_id": "e1"},
            )
