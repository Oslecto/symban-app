import json

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, a_workspace_with_a_board
from apps.mcp._mcp_helpers import agent_session, workspace_session
from apps.mcp.tools import whoami
from apps.mcp.tools.base import ToolError
from apps.playbooks.usecases import update_agent_role, update_playbook
from apps.workspaces.factories import WorkspaceFactory, a_person


def _no_playbook(board_id: int | None) -> dict[str, object]:
    return {"board_id": board_id, "version": 0, "updated_at": None}


@pytest.mark.integration
@pytest.mark.django_db
class TestWhoami:
    def test_an_agent_token_reports_its_agent_and_its_role(self) -> None:
        agent = AgentFactory.create(name="Reviewer", color="pink")
        update_agent_role.execute(agent.workspace_id, agent.pk, "# Review", actor=a_person())

        result = whoami.TOOL.handler(agent_session(agent, token_id=31), {})

        assert result == {
            "id": agent.pk,
            "name": "Reviewer",
            "workspace_id": agent.workspace_id,
            "color": "pink",
            "credential": {"kind": "agent_token", "id": 31, "scope": "agent"},
            "playbook": _no_playbook(agent.board_id),
            "acting_as": {
                "id": agent.pk,
                "name": "Reviewer",
                "color": "pink",
                "archived": False,
                "role": {"version": 1, "content": "# Review"},
                "board": {"id": agent.board_id, "name": agent.board.name},
                "playbook": _no_playbook(agent.board_id),
            },
        }

    def test_a_workspace_token_reports_the_workspace_and_no_agent(self) -> None:
        workspace = a_workspace_with_a_board()

        result = whoami.TOOL.handler(workspace_session(workspace_id=workspace.pk, token_id=8), {})

        assert result == {
            "id": None,
            "name": None,
            "workspace_id": workspace.pk,
            "color": None,
            "credential": {"kind": "workspace_token", "id": 8, "scope": "workspace"},
            "playbook": _no_playbook(workspace.boards.get().id),
            "acting_as": None,
        }

    def test_agent_id_names_who_acts_and_brings_its_role(self) -> None:
        # The case of a shared token: the credential is not who acts, so the
        # agent asks for the role of the id it sends as as_agent.
        owner = AgentFactory.create(name="Claude")
        designer = AgentFactory.create(workspace_id=owner.workspace_id, name="Design")
        update_agent_role.execute(owner.workspace_id, designer.pk, "# Design", actor=a_person())

        result = whoami.TOOL.handler(agent_session(owner), {"agent_id": designer.pk})

        assert result["id"] == owner.pk
        assert result["acting_as"]["name"] == "Design"
        assert result["acting_as"]["role"] == {"version": 1, "content": "# Design"}

    def test_an_agent_of_another_workspace_is_refused(self) -> None:
        workspace = a_workspace_with_a_board()
        foreign = AgentFactory.create()
        update_agent_role.execute(foreign.workspace_id, foreign.pk, "secret", actor=a_person())

        with pytest.raises(
            ToolError, match=rf"^agent_id {foreign.pk} is not an agent of your workspace"
        ):
            whoami.TOOL.handler(
                workspace_session(workspace_id=workspace.pk), {"agent_id": foreign.pk}
            )

    def test_reports_the_playbook_version_of_the_workspace_only(self) -> None:
        mine, theirs = a_workspace_with_a_board(), a_workspace_with_a_board()
        update_playbook.execute(theirs.pk, "their v1", actor=a_person())
        update_playbook.execute(mine.pk, "v1", actor=a_person())
        saved = update_playbook.execute(mine.pk, "v2", actor=Actor.person(a_person().id))
        assert saved.created_at is not None

        result = whoami.TOOL.handler(workspace_session(workspace_id=mine.pk), {})

        assert result["playbook"] == {
            "board_id": mine.boards.get().id,
            "version": 2,
            "updated_at": saved.created_at.isoformat(),
        }
        assert "v2" not in json.dumps(result)

    def test_a_workspace_token_without_boards_reports_no_playbook(self) -> None:
        workspace = WorkspaceFactory.create()

        result = whoami.TOOL.handler(workspace_session(workspace_id=workspace.pk), {})

        assert result["playbook"] == _no_playbook(None)


@pytest.mark.integration
@pytest.mark.django_db
class TestWhoamiPerBoard:
    """K57.2: the top `playbook` is the one get_playbook reads without
    board_id (the token's agent's board); `acting_as` brings the board of
    the agent named and that board's playbook."""

    def test_acting_as_an_agent_of_another_board_names_its_board_and_playbook(self) -> None:
        claude = AgentFactory.create(name="Claude")
        security = BoardFactory.create(workspace_id=claude.workspace_id, name="Security")
        scanner = AgentFactory.create(name="Scanner", board=security)
        update_playbook.execute(claude.workspace_id, "kanban v1", actor=a_person())
        saved = update_playbook.execute(
            claude.workspace_id, "security v1", actor=a_person(), board_id=security.id
        )
        update_playbook.execute(
            claude.workspace_id, "security v2", actor=a_person(), board_id=security.id
        )
        assert saved.created_at is not None

        result = whoami.TOOL.handler(agent_session(claude), {"agent_id": scanner.pk})

        assert result["playbook"]["board_id"] == claude.board_id
        assert result["playbook"]["version"] == 1
        acting = result["acting_as"]
        assert acting["board"] == {"id": security.id, "name": "Security"}
        assert (acting["playbook"]["board_id"], acting["playbook"]["version"]) == (security.id, 2)

    def test_the_top_playbook_follows_the_token_agent_board(self) -> None:
        owner = AgentFactory.create()
        security = BoardFactory.create(workspace_id=owner.workspace_id)
        scanner = AgentFactory.create(board=security)
        update_playbook.execute(owner.workspace_id, "v1", actor=a_person(), board_id=security.id)

        result = whoami.TOOL.handler(agent_session(scanner), {})

        assert (result["playbook"]["board_id"], result["playbook"]["version"]) == (security.id, 1)


@pytest.mark.integration
@pytest.mark.django_db
class TestWhoamiWithAStoredAgent:
    def test_reports_the_palette_key_the_agent_stores(self) -> None:
        agent = AgentFactory.create(color="indigo")

        assert whoami.TOOL.handler(agent_session(agent), {})["color"] == "indigo"

    def test_never_reports_the_webhook_authorization(self) -> None:
        bearer = "Bearer grok-" + "t" * 32  # pragma: allowlist secret
        agent = AgentFactory.create(webhook_authorization=bearer)

        assert "grok-" not in json.dumps(whoami.TOOL.handler(agent_session(agent), {}))
