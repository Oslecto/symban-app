import json
from typing import TYPE_CHECKING

import pytest

from apps.boards.factories import BoardFactory
from apps.integrations.factories import FormIntegrationFactory, IntegrationFactory
from apps.integrations.usecases import list_integrations
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.preview_integration import TOOL

if TYPE_CHECKING:
    from apps.integrations.models import Integration


def _stored(integration: "Integration") -> "Integration":
    """The row as stored, read through the use case (tools never touch models)."""
    workspace_id = integration.board.workspace_id
    return next(
        i for i in list_integrations.execute(workspace_id, within=None) if i.pk == integration.pk
    )


SAMPLE = json.dumps({"title": "Disk full", "description": "db-1", "host": "db-1"})


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewIntegration:
    def test_previews_with_a_template_override_and_saves_nothing(self) -> None:
        integration = IntegrationFactory.create()
        scope = FakeAgent(workspace_id=integration.board.workspace_id)

        result = TOOL.handler(
            scope,
            {
                "integration_id": integration.pk,
                "sample_payload": SAMPLE,
                "group_by_template": "{host}/{missing}",
            },
        )

        assert result == {
            "title": "Disk full",
            "description": "db-1",
            "group": "db-1/",
            "missing_paths": ["missing"],
            "rule": {"action": "create", "event": "", "move_to": None},
        }
        assert _stored(integration).group_by_template == ""

    def test_says_which_rule_fires_and_where_it_moves(self) -> None:
        integration = IntegrationFactory.create(
            group_by_template="{user_id}",
            action_path="event",
            action_rules={"first_card": {"move_to": 1}},
        )
        scope = FakeAgent(workspace_id=integration.board.workspace_id)
        sample = json.dumps({"title": "Ana", "event": "first_card", "user_id": 42})

        result = TOOL.handler(scope, {"integration_id": integration.pk, "sample_payload": sample})

        assert result["rule"] == {"action": "move", "event": "first_card", "move_to": 1}

    @pytest.mark.parametrize(
        ("arguments", "message"),
        [
            ({"sample_payload": "{"}, r"^The sample payload is not valid JSON\.$"),
            ({"title_template": ""}, r"^Title template is required\.$"),
        ],
    )
    def test_invalid_input_is_a_tool_error(self, arguments: dict[str, str], message: str) -> None:
        integration = IntegrationFactory.create()
        scope = FakeAgent(workspace_id=integration.board.workspace_id)

        with pytest.raises(ToolError, match=message):
            TOOL.handler(
                scope, {"integration_id": integration.pk, "sample_payload": SAMPLE, **arguments}
            )

    def test_an_integration_of_another_workspace_is_a_tool_error(self) -> None:
        integration = IntegrationFactory.create()

        with pytest.raises(ToolError, match="is not an integration of your workspace"):
            TOOL.handler(
                FakeAgent(workspace_id=BoardFactory.create().workspace_id),
                {"integration_id": integration.pk, "sample_payload": SAMPLE},
            )


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewPublicForm:
    def test_previews_the_answers_with_an_unsaved_form_edit(self) -> None:
        integration = FormIntegrationFactory.create()
        scope = FakeAgent(workspace_id=integration.board.workspace_id)

        result = TOOL.handler(
            scope,
            {
                "integration_id": integration.pk,
                "sample_payload": json.dumps(
                    {
                        "subject": "Need access",
                        "email": "ana@example.com",
                        "fields": {"Team": "Ops"},
                    }
                ),
                "form": {"fields": [{"label": "Team", "kind": "short_text"}]},
            },
        )

        assert result == {
            "title": "Need access",
            "description": "Team: Ops\n\nFrom: ana@example\\.com",
            "group": "",
            "missing_paths": [],
            "rule": {"action": "create", "event": "", "move_to": None},
        }
        assert _stored(integration).form["fields"][0]["label"] == "What is it about?"

    def test_wrong_answers_are_a_tool_error_naming_each(self) -> None:
        integration = FormIntegrationFactory.create()

        with pytest.raises(ToolError, match=r"^Check the answers: subject: This field is required"):
            TOOL.handler(
                FakeAgent(workspace_id=integration.board.workspace_id),
                {
                    "integration_id": integration.pk,
                    "sample_payload": json.dumps({"email": "a@b.co"}),
                },
            )
