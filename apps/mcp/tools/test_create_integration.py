import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.integrations.domain.public_form import DEFAULT_FORM, form_json
from apps.integrations.usecases import list_integrations
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.create_integration import TOOL


@pytest.mark.integration
@pytest.mark.django_db
class TestCreateIntegration:
    def test_creates_one_needing_a_secret_and_shows_no_secret(self) -> None:
        column = ColumnFactory.create(name="Inbox")
        agent = AgentFactory.create(board=column.board)

        result = TOOL.handler(agent, {"column_id": column.pk, "name": "Sentry", "event_id": "e1"})

        (row,) = list_integrations.execute(column.board.workspace_id, within=None)
        assert result == {
            "integration": {
                "id": row.pk,
                "name": "Sentry",
                "preset": "generic_json",
                "status": "needs_secret",
                "enabled": True,
                "verification": None,
                "public_id": row.public_id,
                "board": {"id": column.board_id, "name": column.board.name},
                "column": {"id": column.pk, "name": "Inbox"},
                "title_template": "{title}",
                "description_template": "{description}",
                "group_by_template": "",
                "assignee": None,
                "on_grouped_done": "reopen",
                "action_path": "",
                "action_rules": {},
                "close_column": None,
                "form": None,
                "email": None,
                "created_at": row.created_at.isoformat(),
            }
        }
        assert row.public_id.startswith("ig_")

    def test_a_public_form_is_on_at_once_with_the_generic_request_form(self) -> None:
        column = ColumnFactory.create(name="Backlog")
        agent = AgentFactory.create(board=column.board)

        result = TOOL.handler(
            agent,
            {"column_id": column.pk, "name": "Requests", "preset": "form", "event_id": "e1"},
        )

        shown = result["integration"]
        assert (shown["preset"], shown["status"], shown["verification"]) == ("form", "on", None)
        assert shown["form"] == form_json(DEFAULT_FORM)

    def test_an_email_integration_needs_its_address_and_takes_nobodys_email(self) -> None:
        column = ColumnFactory.create(name="Triage")
        agent = AgentFactory.create(board=column.board)

        result = TOOL.handler(
            agent,
            {"column_id": column.pk, "name": "Grafana alerts", "preset": "email", "event_id": "e1"},
        )

        shown = result["integration"]
        assert (shown["preset"], shown["status"], shown["verification"]) == (
            "email",
            "needs_address",
            None,
        )
        assert shown["email"] == {
            "address": None,
            "allowed_senders": [],
            "accept_any": False,
            "replies": "comment",
            "keep_attachments": True,
            "receiving": False,
        }

    def test_replay_an_email_integration_is_created_once(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)
        arguments = {"column_id": column.pk, "name": "Inbox", "preset": "email", "event_id": "e1"}

        first = TOOL.handler(agent, arguments)
        again = TOOL.handler(agent, arguments)

        assert again == first
        assert len(list_integrations.execute(column.board.workspace_id, within=None)) == 1

    def test_replay_a_public_form_is_created_once(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)
        arguments = {"column_id": column.pk, "name": "Requests", "preset": "form", "event_id": "e1"}

        first = TOOL.handler(agent, arguments)
        again = TOOL.handler(agent, arguments)

        assert again == first
        assert len(list_integrations.execute(column.board.workspace_id, within=None)) == 1

    def test_replay_with_the_same_event_id_answers_the_first_result(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)

        first = TOOL.handler(agent, {"column_id": column.pk, "name": "Sentry", "event_id": "e1"})
        again = TOOL.handler(agent, {"column_id": column.pk, "name": "Other", "event_id": "e1"})

        assert again == first
        assert len(list_integrations.execute(column.board.workspace_id, within=None)) == 1

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"name": " "}, r"^Integration name is required\.$"),
            (
                {"preset": "jira"},
                r"^Pick one of the presets: generic_json, sentry, github_issues, typeform, tally, form, email\.$",
            ),
            ({"column_id": 999_999}, r"^Column not found\.$"),
        ],
    )
    def test_invalid_input_is_a_tool_error(
        self, arguments: dict[str, object], message: str
    ) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(
                agent, {"column_id": column.pk, "name": "Sentry", "event_id": "e1", **arguments}
            )
        assert list_integrations.execute(column.board.workspace_id, within=None) == []

    def test_an_agent_of_another_board_is_a_tool_error(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=BoardFactory.create(workspace=column.board.workspace))

        with pytest.raises(ToolError, match="belongs to board"):
            TOOL.handler(agent, {"column_id": column.pk, "name": "Sentry", "event_id": "e1"})


@pytest.mark.unit
class TestSchema:
    def test_requires_column_name_event_id_and_as_agent(self) -> None:
        assert set(TOOL.input_schema["required"]) == {"column_id", "name", "event_id", "as_agent"}

    def test_refuses_an_unknown_preset_before_the_use_case(self) -> None:
        with pytest.raises(InvalidArguments, match="preset"):
            validate_arguments(
                TOOL.input_schema,
                {"column_id": 1, "name": "x", "preset": "jira", "event_id": "e", "as_agent": 1},
            )
