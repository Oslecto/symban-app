from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import a_workspace_with_a_board
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.agent import McpSession
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.get_playbook import TOOL
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import a_person

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


def _scope(workspace: "Workspace") -> McpSession:
    """A workspace token: no token agent, so the first board's playbook."""
    return workspace_session(workspace_id=workspace.pk)


def _first_board(workspace: "Workspace") -> dict[str, object]:
    board = workspace.boards.order_by("created_at", "id").first()
    assert board is not None
    return {"id": board.id, "name": board.name}


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybook:
    def test_with_no_playbook_answers_version_0_and_the_limit(self) -> None:
        workspace = a_workspace_with_a_board()

        assert TOOL.handler(_scope(workspace), {}) == {
            "version": 0,
            "content": "",
            "max_length": 20000,
            "updated_at": None,
            "updated_by": None,
            "reverted_from_version": None,
            "board": _first_board(workspace),
        }

    def test_answers_the_current_version_and_who_saved_it(self) -> None:
        workspace = a_workspace_with_a_board()
        agent = AgentFactory.create(workspace=workspace, name="Kanban CEO")
        update_playbook.execute(workspace.pk, "# v1", actor=a_person())
        saved = update_playbook.execute(workspace.pk, "# v2", actor=Actor.agent(agent.pk))
        assert saved.created_at is not None

        assert TOOL.handler(_scope(workspace), {}) == {
            "version": 2,
            "content": "# v2",
            "max_length": 20000,
            "updated_at": saved.created_at.isoformat(),
            "updated_by": {"kind": "agent", "id": agent.pk, "name": "Kanban CEO"},
            "reverted_from_version": None,
            "board": _first_board(workspace),
        }

    def test_reads_an_older_version(self) -> None:
        workspace = a_workspace_with_a_board()
        update_playbook.execute(workspace.pk, "# v1", actor=a_person())
        update_playbook.execute(workspace.pk, "# v2", actor=a_person())

        result = TOOL.handler(_scope(workspace), {"version": 1})

        assert (result["version"], result["content"]) == (1, "# v1")

    def test_a_missing_version_is_a_tool_error(self) -> None:
        workspace = a_workspace_with_a_board()

        with pytest.raises(ToolError, match=r"^Version 3 does not exist \(latest is 0\)\.$"):
            TOOL.handler(_scope(workspace), {"version": 3})

    def test_never_reads_another_workspace_playbook(self) -> None:
        mine, theirs = a_workspace_with_a_board(), a_workspace_with_a_board()
        update_playbook.execute(theirs.pk, "their rules", actor=a_person())

        assert TOOL.handler(_scope(mine), {})["content"] == ""

    def test_version_must_be_positive(self) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(TOOL.input_schema, {"version": 0})
