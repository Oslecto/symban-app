from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.actors import Actor
from apps.boards.factories import a_workspace_with_a_board
from apps.mcp._mcp_helpers import workspace_session
from apps.mcp.agent import McpSession
from apps.mcp.tools.list_playbook_revisions import TOOL
from apps.playbooks.usecases import revert_playbook, update_playbook
from apps.workspaces.factories import UserFactory

if TYPE_CHECKING:
    from apps.workspaces.models import Workspace


def _scope(workspace: "Workspace") -> McpSession:
    """A workspace token: no token agent, so the first board's history."""
    return workspace_session(workspace_id=workspace.pk)


@pytest.mark.integration
@pytest.mark.django_db
class TestListPlaybookRevisions:
    def test_lists_newest_first_without_the_text(self) -> None:
        workspace = a_workspace_with_a_board()
        ana = UserFactory.create(first_name="Ana", last_name="Lima")
        update_playbook.execute(workspace.pk, "a", actor=Actor.person(ana.pk))
        update_playbook.execute(workspace.pk, "a\nb", actor=Actor.person(ana.pk))
        reverted = revert_playbook.execute(workspace.pk, 1, actor=Actor.person(ana.pk))
        assert reverted.created_at is not None

        result = TOOL.handler(_scope(workspace), {"limit": 2})

        assert result["revisions"][0] == {
            "version": 3,
            "created_at": reverted.created_at.isoformat(),
            "actor": {"kind": "person", "id": ana.pk, "name": "Ana Lima"},
            "reverted_from_version": 1,
            "length": 1,
            "lines_added": 0,
            "lines_removed": 1,
        }
        assert [r["version"] for r in result["revisions"]] == [3, 2]
        assert [
            r["version"]
            for r in TOOL.handler(_scope(workspace), {"before_version": 2})["revisions"]
        ] == [1]

    def test_never_lists_another_workspace_history(self) -> None:
        mine, theirs = a_workspace_with_a_board(), a_workspace_with_a_board()
        update_playbook.execute(theirs.pk, "theirs", actor=Actor.person(UserFactory.create().pk))

        board = mine.boards.get()
        assert TOOL.handler(_scope(mine), {}) == {
            "revisions": [],
            "board": {"id": board.id, "name": board.name},
        }
