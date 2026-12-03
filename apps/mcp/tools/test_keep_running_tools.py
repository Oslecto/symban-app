"""K438: the playbook tools take keep_running: "board" for the board's own
"Keep it running" instruction (no new tool, request 627). get_playbook adds
`text`, the whole message that applies: the default plus the instruction."""

from typing import TYPE_CHECKING

import pytest

from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory
from apps.boards.usecases import keep_it_running
from apps.mcp._mcp_helpers import agent_session
from apps.mcp.agent import McpSession
from apps.mcp.tools import get_playbook, list_playbook_revisions, revert_playbook, update_playbook
from apps.mcp.tools.base import ToolError
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.domain.entities import Document
from apps.playbooks.usecases import update_playbook as save
from apps.workspaces.factories import MembershipFactory, a_person

if TYPE_CHECKING:
    from apps.agents.models import Agent

BOARD = {"keep_running": "board"}
MINE = {"keep_running": "mine"}


def _auth(agent: "Agent") -> AuthContext:
    return AuthContext.for_agent_token(agent.workspace_id, 1, agent.pk)


def _instruction(agent: "Agent") -> list[tuple[int, str]]:
    return [row[:2] for row in stored(agent.workspace_id, document="keep_running")]


def _write(agent: "Agent", *texts: str) -> None:
    for text in texts:
        save.execute(
            agent.workspace_id,
            text,
            actor=a_person(),
            board_id=agent.board_id,
            document=Document.KEEP_RUNNING,
        )


@pytest.fixture
def agent(db: None) -> "Agent":
    return AgentFactory.create(name="Coordinator")


@pytest.mark.integration
@pytest.mark.django_db
class TestGetKeepRunning:
    def test_without_an_instruction_the_text_is_the_default(self, agent: "Agent") -> None:
        save.execute(agent.workspace_id, "rules", actor=a_person(), board_id=agent.board_id)

        result = get_playbook.TOOL.handler(agent_session(agent), BOARD)

        default = keep_it_running.execute(agent.workspace_id, agent.board_id).default
        assert (result["version"], result["content"], result["max_length"]) == (0, "", 5_000)
        assert result["text"] == default
        assert result["board"] == {"id": agent.board_id, "name": agent.board.name}

    def test_reads_the_instruction_and_the_whole_message(self, agent: "Agent") -> None:
        _write(agent, "Restart the session every day.")

        result = get_playbook.TOOL.handler(agent_session(agent), BOARD)

        assert (result["version"], result["content"]) == (1, "Restart the session every day.")
        assert result["text"].endswith("it wins):\nRestart the session every day.")
        assert result["text"] == keep_it_running.execute(agent.workspace_id, agent.board_id).text

    def test_an_older_version_has_no_text(self, agent: "Agent") -> None:
        _write(agent, "v1", "v2")

        result = get_playbook.TOOL.handler(agent_session(agent), {**BOARD, "version": 1})

        assert (result["version"], result["content"]) == (1, "v1")
        assert "text" not in result

    def test_without_keep_running_it_is_the_playbook_as_before(self, agent: "Agent") -> None:
        save.execute(agent.workspace_id, "rules", actor=a_person(), board_id=agent.board_id)
        _write(agent, "restart daily")

        result = get_playbook.TOOL.handler(agent_session(agent), {})

        assert (result["version"], result["content"]) == (1, "rules")
        assert "text" not in result


@pytest.mark.integration
@pytest.mark.django_db
class TestWriteKeepRunning:
    def test_update_saves_the_instruction_by_the_agent(self, agent: "Agent") -> None:
        result = update_playbook.TOOL.handler(
            agent, _auth(agent), {**BOARD, "content": "Use Sonnet.", "event_id": "k1"}
        )

        assert (result["version"], result["changed"]) == (1, True)
        assert stored(agent.workspace_id, document="keep_running") == [
            (1, "Use Sonnet.", "agent", agent.pk, None)
        ]
        assert stored(agent.workspace_id) == []

    def test_replay_update_is_one_version(self, agent: "Agent") -> None:
        arguments = {**BOARD, "content": "Use Sonnet.", "event_id": "k1"}
        first = update_playbook.TOOL.handler(agent, _auth(agent), arguments)
        _write(agent, "a person's edit")

        replayed = update_playbook.TOOL.handler(agent, _auth(agent), arguments)

        assert replayed == first
        assert _instruction(agent) == [(1, "Use Sonnet."), (2, "a person's edit")]

    def test_revert_restores_an_old_instruction(self, agent: "Agent") -> None:
        _write(agent, "Use Sonnet.", "Use Opus.")

        result = revert_playbook.TOOL.handler(
            agent, _auth(agent), {**BOARD, "to_version": 1, "event_id": "r1"}
        )

        assert (result["version"], result["reverted_from_version"]) == (3, 1)
        assert _instruction(agent)[-1] == (3, "Use Sonnet.")

    def test_replay_revert_is_one_version(self, agent: "Agent") -> None:
        _write(agent, "Use Sonnet.", "Use Opus.")
        arguments = {**BOARD, "to_version": 1, "event_id": "r1"}
        first = revert_playbook.TOOL.handler(agent, _auth(agent), arguments)

        replayed = revert_playbook.TOOL.handler(agent, _auth(agent), arguments)

        assert replayed == first
        assert [version for version, _ in _instruction(agent)] == [1, 2, 3]

    def test_an_agent_of_another_board_cannot_write_it(self, agent: "Agent") -> None:
        other = AgentFactory.create(board=BoardFactory.create(workspace_id=agent.workspace_id))
        auth = AuthContext.for_workspace_token(agent.workspace_id, 1)

        with pytest.raises(ToolError):
            update_playbook.TOOL.handler(
                other,
                auth,
                {**BOARD, "content": "x", "event_id": "k1", "board_id": agent.board_id},
            )
        assert _instruction(agent) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestListKeepRunningRevisions:
    def test_lists_the_instruction_versions_only(self, agent: "Agent") -> None:
        save.execute(agent.workspace_id, "rules", actor=a_person(), board_id=agent.board_id)
        _write(agent, "Use Sonnet.", "Use Opus.")

        result = list_playbook_revisions.TOOL.handler(agent_session(agent), BOARD)

        assert [entry["version"] for entry in result["revisions"]] == [2, 1]


def _person_auth(agent: "Agent", person_id: int, oauth: bool = True) -> AuthContext:
    if oauth:
        return AuthContext.for_oauth(agent.workspace_id, 9, person_id=person_id)
    return AuthContext.for_workspace_token(agent.workspace_id, 9, person_id=person_id)


def _member(agent: "Agent") -> int:
    return MembershipFactory.create(workspace=agent.workspace).user_id


def _mine(agent: "Agent", person_id: int) -> list[tuple[int, str]]:
    rows = stored(agent.workspace_id, document="keep_running", person_id=person_id)
    return [row[:2] for row in rows]


@pytest.mark.integration
@pytest.mark.django_db
class TestMyKeepRunning:
    """K438.2: keep_running "mine" is the instruction of the person behind
    the credential (OAuth or a workspace token); never anyone else's."""

    def test_update_and_read_mine_through_oauth(self, agent: "Agent") -> None:
        ana = _member(agent)
        _write(agent, "Use Sonnet.")
        auth = _person_auth(agent, ana)
        arguments = {**MINE, "content": "I use Claude Desktop.", "event_id": "m1"}

        saved = update_playbook.TOOL.handler(agent, auth, {**arguments, "board_id": agent.board_id})
        read = get_playbook.TOOL.handler(McpSession(auth), {**MINE, "board_id": agent.board_id})

        assert (saved["version"], saved["changed"]) == (1, True)
        assert stored(agent.workspace_id, document="keep_running", person_id=ana) == [
            (1, "I use Claude Desktop.", "agent", agent.pk, None)
        ]
        assert (read["version"], read["content"]) == (1, "I use Claude Desktop.")
        assert read["text"].endswith(
            "Use Sonnet.\n\nMy own instruction (where it differs from the above, it wins):\n"
            "I use Claude Desktop."
        )

    def test_the_board_layer_text_also_has_mine(self, agent: "Agent") -> None:
        ana = _member(agent)
        auth = _person_auth(agent, ana, oauth=False)
        update_playbook.TOOL.handler(
            agent, auth, {**MINE, "content": "Mac", "event_id": "m1", "board_id": agent.board_id}
        )

        read = get_playbook.TOOL.handler(McpSession(auth), {**BOARD, "board_id": agent.board_id})

        assert (read["version"], read["content"]) == (0, "")
        assert read["text"].endswith("it wins):\nMac")

    def test_nobody_else_reads_or_changes_mine(self, agent: "Agent") -> None:
        ana, bia = _member(agent), _member(agent)
        on_board = {**MINE, "board_id": agent.board_id}
        update_playbook.TOOL.handler(
            agent, _person_auth(agent, ana), {**on_board, "content": "ana's", "event_id": "m1"}
        )
        bias = _person_auth(agent, bia)

        read = get_playbook.TOOL.handler(McpSession(bias), on_board)
        history = list_playbook_revisions.TOOL.handler(McpSession(bias), on_board)
        agents_text = get_playbook.TOOL.handler(agent_session(agent), BOARD)["text"]
        with pytest.raises(ToolError, match="does not exist"):
            revert_playbook.TOOL.handler(
                agent, bias, {**on_board, "to_version": 1, "event_id": "r1"}
            )

        assert (read["version"], read["content"]) == (0, "")
        assert "ana's" not in read["text"] and "ana's" not in agents_text
        assert history["revisions"] == []
        assert _mine(agent, ana) == [(1, "ana's")]
        assert _mine(agent, bia) == []

    def test_an_agent_token_has_no_person(self, agent: "Agent") -> None:
        with pytest.raises(ToolError, match='keep_running "mine" needs a person'):
            update_playbook.TOOL.handler(
                agent, _auth(agent), {**MINE, "content": "x", "event_id": "m1"}
            )
        with pytest.raises(ToolError, match='keep_running "mine" needs a person'):
            get_playbook.TOOL.handler(agent_session(agent), MINE)
        assert stored(agent.workspace_id, document="keep_running") == []

    def test_replay_update_mine_is_one_version(self, agent: "Agent") -> None:
        ana = _member(agent)
        auth = _person_auth(agent, ana)
        arguments = {**MINE, "content": "Mac", "event_id": "m1", "board_id": agent.board_id}
        first = update_playbook.TOOL.handler(agent, auth, arguments)

        replayed = update_playbook.TOOL.handler(agent, auth, arguments)

        assert replayed == first
        assert _mine(agent, ana) == [(1, "Mac")]

    def test_replay_revert_mine_is_one_version(self, agent: "Agent") -> None:
        ana = _member(agent)
        auth = _person_auth(agent, ana)
        on_board = {**MINE, "board_id": agent.board_id}
        for n, text in enumerate(("Mac", "Desktop")):
            update_playbook.TOOL.handler(
                agent, auth, {**on_board, "content": text, "event_id": f"u{n}"}
            )
        arguments = {**on_board, "to_version": 1, "event_id": "r1"}
        first = revert_playbook.TOOL.handler(agent, auth, arguments)

        replayed = revert_playbook.TOOL.handler(agent, auth, arguments)

        assert replayed == first
        assert _mine(agent, ana) == [(1, "Mac"), (2, "Desktop"), (3, "Mac")]
