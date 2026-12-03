from typing import Any

import pytest
from django.utils import timezone

from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.integrations._email_helpers import INBOUND_SETTINGS
from apps.integrations.factories import EmailIntegrationFactory, IntegrationFactory
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.list_integrations import TOOL

SECRET = "whsec_" + "s" * 40  # pragma: allowlist secret


@pytest.mark.integration
@pytest.mark.django_db
class TestListIntegrations:
    def test_lists_status_and_assignee_and_never_a_secret(self) -> None:
        on = IntegrationFactory.create(
            name="Sentry", verification="hmac", secret=SECRET, secret_set_at=timezone.now()
        )
        agent = AgentFactory.create(board=on.board, name="Coder")
        off = IntegrationFactory.create(
            column=on.column, name="Forms", enabled=False, assignee_agent=agent
        )
        workspace = workspace_session(on.board.workspace_id)

        result = TOOL.handler(workspace, {})

        listed = {item["name"]: item for item in result["integrations"]}
        assert (listed["Sentry"]["status"], listed["Sentry"]["verification"]) == ("on", "hmac")
        assert (listed["Forms"]["status"], listed["Forms"]["assignee"]) == (
            "off",
            {"id": agent.pk, "name": "Coder"},
        )
        assert SECRET not in str(result)
        assert off.pk in {item["id"] for item in result["integrations"]}

    def test_an_email_integrations_address_is_masked(self) -> None:
        inbox = EmailIntegrationFactory.create(name="Grafana alerts", address_token="k7m2q9xd4r")
        workspace = workspace_session(inbox.board.workspace_id)

        result = TOOL.handler(workspace, {})

        [shown] = result["integrations"]
        assert (shown["status"], shown["email"]["address"]) == (
            "on",
            "grafana-alerts-••••@in.symban.app",
        )
        assert "k7m2q9xd4r" not in str(result)

    @pytest.mark.parametrize("configured", [True, False])
    def test_says_whether_this_server_receives_email(self, configured: bool, settings: Any) -> None:
        for name, value in INBOUND_SETTINGS.items():
            setattr(settings, name, value if configured else "")
        inbox = EmailIntegrationFactory.create()

        result = TOOL.handler(workspace_session(inbox.board.workspace_id), {})

        assert result["integrations"][0]["email"]["receiving"] is configured

    def test_only_one_boards_with_board_id(self) -> None:
        first = IntegrationFactory.create()
        IntegrationFactory.create(
            column=ColumnFactory.create(board__workspace=first.board.workspace)
        )

        result = TOOL.handler(
            workspace_session(first.board.workspace_id), {"board_id": first.board_id}
        )

        assert [item["id"] for item in result["integrations"]] == [first.pk]

    def test_a_board_of_another_workspace_is_a_tool_error(self) -> None:
        board = BoardFactory.create()

        with pytest.raises(ToolError, match="not found"):
            TOOL.handler(
                workspace_session(BoardFactory.create().workspace_id), {"board_id": board.pk}
            )
