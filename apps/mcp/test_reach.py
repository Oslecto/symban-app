"""K395.2 and K395.3: the leak suite of the MCP tools. A member's
connection never reads nor writes a private board they are not a member
of, through any tool, nor acts as one of its agents.

Driven over the protocol, with the registry as it is: every tool must
have its case below, so a new tool fails here until someone says how it
is kept from leaking. Everything on
the private board carries the marker "ZQX"; no answer to the member may
contain it. A tool given an id on that board answers exactly as it does
for an id that does not exist.
"""

import itertools
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, replace

import pytest
from django.utils import timezone

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.factories import AgentFactory
from apps.agents.usecases import get_agent
from apps.boards._reach_helpers import HIDDEN, hidden_board, led_and_shared
from apps.boards.domain.access import BoardVisibility
from apps.boards.factories import BoardFactory, BoardMemberFactory, ColumnFactory
from apps.integrations.factories import IntegrationFactory
from apps.mcp.acting import UNKNOWN_AS_AGENT
from apps.mcp.agent import McpSession
from apps.mcp.protocol import handle_message
from apps.mcp.reach import CHECKED, UNCHECKED
from apps.mcp.tools.base import WRITE_TOOLS, JSONObject, ReadTool, SessionTool
from apps.mcp.tools.registry import TOOLS
from apps.tasks._attachment_helpers import attach
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import answer_approval, create_tag, move_task, request_approval
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import (
    MembershipFactory,
    TeamFactory,
    TeamMemberFactory,
    WorkspaceFactory,
)
from apps.workspaces.usecases import remove_member

MARKER = "ZQX"
MISSING = 999_999
MISSING_UUID = "00000000-0000-0000-0000-000000000001"
READS = sorted(n for n, t in TOOLS.items() if isinstance(t, ReadTool | SessionTool))
WRITES = sorted(n for n, t in TOOLS.items() if isinstance(t, WRITE_TOOLS))


@dataclass(frozen=True)
class World:
    """A workspace with a hidden board (created first, so it is the
    oldest) holding one of everything a read can name, an open board, an
    owner, an insider who opens the hidden board and a member who does
    not. The fixture builds one world per way of hiding a board (K398.2,
    apps/boards/_reach_helpers.py): private, a Team board of another team,
    a Private board of the member's own team, and a Private board of
    another team whose leader the member is not."""

    workspace_id: int
    owner: int
    insider: int
    member: int
    secret_board: int
    secret_column: int
    secret_task: int
    secret_agent: int
    secret_integration: int
    secret_request: int
    secret_attachment: str
    secret_tag: int
    open_board: int
    open_column: int
    open_task: int
    open_agent: int

    def missing(self) -> "World":
        """The same world with every id on the private board replaced by
        one that does not exist."""
        return replace(
            self,
            secret_board=MISSING,
            secret_column=MISSING,
            secret_task=MISSING,
            secret_agent=MISSING,
            secret_integration=MISSING,
            secret_request=MISSING,
            secret_attachment=MISSING_UUID,
            secret_tag=MISSING,
        )


@pytest.fixture(params=HIDDEN)
def world(request: pytest.FixtureRequest, db: None) -> World:
    workspace = WorkspaceFactory.create()
    insider = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user_id
    member = MembershipFactory.create(workspace=workspace, role=Role.MEMBER).user_id
    secret = hidden_board(
        request.param, workspace.id, outsider=member, insider=insider, name=f"Secret {MARKER}"
    )
    column = ColumnFactory.create(board_id=secret, name=f"Col {MARKER}")
    task = TaskFactory.create(column=column, title=f"Task {MARKER}")
    other = TaskFactory.create(column=column, title=f"Other {MARKER}")
    agent = AgentFactory.create(board_id=secret, name=f"Agent {MARKER}")
    integration = IntegrationFactory.create(column=column, name=f"Hook {MARKER}")
    owner = MembershipFactory.create(workspace=workspace, role=Role.OWNER).user_id
    asked = request_approval.execute(
        Actor.agent(agent.id), workspace.id, task.id, f"Ask {MARKER}?", None, "e1"
    )
    answer_approval.execute(Actor.person(owner), workspace.id, asked.pk, True, f"Yes {MARKER}")
    pending = request_approval.execute(
        Actor.agent(agent.id), workspace.id, other.id, f"Open {MARKER}?", None, "e2"
    )
    attachment = attach(task, name=f"{MARKER}.png")
    tag = create_tag.execute(
        workspace.id, secret, f"Tag {MARKER}", "red", actor=Actor.agent(agent.id)
    )
    open_board = BoardFactory.create(workspace=workspace, name="Open")
    open_column = ColumnFactory.create(board=open_board)
    return World(
        workspace_id=workspace.id,
        owner=owner,
        insider=insider,
        member=member,
        secret_board=secret,
        secret_column=column.id,
        secret_task=task.id,
        secret_agent=agent.id,
        secret_integration=integration.id,
        secret_request=pending.pk,
        secret_attachment=str(attachment.id),
        secret_tag=tag.id,
        open_board=open_board.id,
        open_column=open_column.id,
        open_task=TaskFactory.create(column=open_column, title="Open task").id,
        open_agent=AgentFactory.create(board=open_board, name="Open agent").id,
    )


def _session(world: World, person_id: int | None) -> McpSession:
    return McpSession(AuthContext.for_oauth(world.workspace_id, 1, person_id=person_id))


def _call(session: McpSession, name: str, arguments: JSONObject) -> JSONObject:
    message = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    response = handle_message(message, session, TOOLS)
    assert response is not None
    result: JSONObject = response["result"]
    return result


def _text(result: JSONObject) -> str:
    return str(result["content"][0]["text"])


Arguments = Callable[[World], JSONObject]

# Reads that name something on the private board: refused, as not found.
NAMED: dict[str, list[Arguments]] = {
    "get_agent_role": [lambda w: {"agent_id": w.secret_agent}],
    "list_agent_role_revisions": [lambda w: {"agent_id": w.secret_agent}],
    "list_deliveries": [lambda w: {"agent_id": w.secret_agent}],
    "list_my_inbox": [lambda w: {"agent_id": w.secret_agent, "since": 0}],
    "whoami": [lambda w: {"agent_id": w.secret_agent}],
    "get_board": [
        lambda w: {"board_id": w.secret_board},
        lambda w: {"board_id": w.open_board, "column_id": w.secret_column},
    ],
    "get_board_summary": [lambda w: {"board_id": w.secret_board}],
    # K410: a member reports on the boards they open; the hidden one reads as missing.
    "get_work_report": [lambda w: {"board_id": w.secret_board}],
    "get_board_version": [lambda w: {"board_id": w.secret_board}],
    "list_changes": [lambda w: {"board_id": w.secret_board, "since": 0}],
    "list_tags": [lambda w: {"board_id": w.secret_board}],
    "list_tasks": [
        lambda w: {"board_id": w.secret_board},
        lambda w: {"board_id": w.open_board, "assignee_agent_id": w.secret_agent},
    ],
    "get_task": [
        lambda w: {"task_id": w.secret_task},
        lambda w: {"board_id": w.secret_board, "key": "B1"},
    ],
    "list_activity": [lambda w: {"task_id": w.secret_task}],
    "list_attachments": [lambda w: {"task_id": w.secret_task}],
    "get_attachment": [lambda w: {"attachment_id": w.secret_attachment}],
    "get_approval_request": [lambda w: {"request_id": w.secret_request}],
    "list_integration_deliveries": [lambda w: {"integration_id": w.secret_integration}],
    "preview_integration": [
        lambda w: {"integration_id": w.secret_integration, "sample_payload": "{}"}
    ],
    "get_playbook": [lambda w: {"board_id": w.secret_board}],
    "list_playbook_revisions": [lambda w: {"board_id": w.secret_board}],
    "list_agents": [lambda w: {"board_id": w.secret_board}],
    "list_people": [lambda w: {"board_id": w.secret_board}],
    "list_integrations": [lambda w: {"board_id": w.secret_board}],
    "list_waiting": [
        lambda w: {"board_id": w.secret_board},
        lambda w: {"agent_id": w.secret_agent},
    ],
}

# Reads that name nothing: they answer, and the private board is not in it.
UNNAMED: dict[str, list[JSONObject]] = {
    "list_boards": [{}, {"archived": True}],
    "list_agents": [{}],
    "list_integrations": [{}],
    "list_waiting": [{}, {"state": "answered"}],
    "get_playbook": [{}],
    "list_playbook_revisions": [{}],
    "whoami": [{}],
    "list_people": [{}],
    "list_board_templates": [{}],
    "get_onboarding_guide": [{}],
}

NAMED_CASES = [(name, i) for name, cases in NAMED.items() for i in range(len(cases))]
UNNAMED_CASES = [(name, i) for name, cases in UNNAMED.items() for i in range(len(cases))]


def _as_missing(world: World, arguments: JSONObject) -> JSONObject:
    """The same arguments with every id on the private board replaced by
    one that does not exist."""
    hidden = {
        world.secret_board,
        world.secret_column,
        world.secret_task,
        world.secret_agent,
        world.secret_integration,
        world.secret_request,
    }
    missing: JSONObject = {}
    for name, value in arguments.items():
        if value == world.secret_attachment:
            missing[name] = MISSING_UUID
        elif name.endswith("_id") and value in hidden:
            missing[name] = MISSING
        else:
            missing[name] = value
    return missing


def _without_ids(text: str) -> str:
    return re.sub(r"\d+", "N", text.replace(MISSING_UUID, "UUID"))


class TestCoverage:
    def test_every_read_tool_has_a_case(self) -> None:
        assert set(NAMED) | set(UNNAMED) == set(READS)

    def test_every_write_tool_has_a_case(self) -> None:
        assert set(WRITE_NAMED) | set(NO_IDS) == set(WRITES)

    @pytest.mark.parametrize("name", sorted(TOOLS))
    def test_every_id_argument_is_classified(self, name: str) -> None:
        # A new id argument is checked (apps/mcp/reach.py, CHECKED) or says
        # why it needs no check (UNCHECKED); never silently trusted.
        arguments = TOOLS[name].input_schema.get("properties", {})
        ids = {a for a in arguments if a.endswith(("_id", "_ids")) or a in ID_LISTS}

        assert ids <= set(CHECKED) | set(UNCHECKED)


@pytest.mark.integration
class TestMemberConnection:
    @pytest.mark.parametrize(("name", "case"), NAMED_CASES)
    def test_an_id_on_a_private_board_reads_like_a_missing_one(
        self, world: World, name: str, case: int
    ) -> None:
        session = _session(world, world.member)
        arguments = NAMED[name][case](world)

        refused = _call(session, name, arguments)
        missing = _call(session, name, _as_missing(world, arguments))

        assert refused["isError"] is True, _text(refused)
        assert MARKER not in _text(refused)
        assert _without_ids(_text(refused)) == _without_ids(_text(missing))

    @pytest.mark.parametrize(("name", "case"), UNNAMED_CASES)
    def test_a_list_leaves_the_private_board_out(self, world: World, name: str, case: int) -> None:
        result = _call(_session(world, world.member), name, UNNAMED[name][case])

        assert result["isError"] is False, _text(result)
        assert MARKER not in json.dumps(result)


@pytest.mark.integration
class TestWhoReadsWhat:
    """The same private board through each kind of credential (K395,
    decisions 6 and 8)."""

    def _boards(self, session: McpSession) -> set[str]:
        result = _call(session, "list_boards", {})
        return {board["name"] for board in result["structuredContent"]["boards"]}

    def test_an_owner_reads_the_private_board(self, world: World) -> None:
        session = _session(world, world.owner)

        assert self._boards(session) == {f"Secret {MARKER}", "Open"}
        task = _call(session, "get_task", {"task_id": world.secret_task})
        assert task["structuredContent"]["task"]["title"] == f"Task {MARKER}"

    def test_a_member_added_to_the_board_reads_it(self, world: World) -> None:
        BoardMemberFactory.create(board_id=world.secret_board, person_id=world.member)
        session = _session(world, world.member)

        assert self._boards(session) == {f"Secret {MARKER}", "Open"}
        assert _call(session, "get_task", {"task_id": world.secret_task})["isError"] is False

    def test_the_insider_reads_the_hidden_board(self, world: World) -> None:
        """The other direction (K398.2): the rule that hides the board from
        the member lets the insider in (board member, team member or
        leader), so a filter hiding every board fails too."""
        session = _session(world, world.insider)

        assert self._boards(session) == {f"Secret {MARKER}", "Open"}
        task = _call(session, "get_task", {"task_id": world.secret_task})
        assert task["structuredContent"]["task"]["title"] == f"Task {MARKER}"

    def test_a_member_not_on_the_board_reads_only_the_open_one(self, world: World) -> None:
        assert self._boards(_session(world, world.member)) == {"Open"}

    def test_the_hidden_board_is_reported_only_to_who_opens_it(self, world: World) -> None:
        """K400.2/K400.3/K410: get_work_report counts every board for an
        Owner, the boards of their teams for a team leader and the boards
        they open for any other member: the insider (board member, team
        member or leader) gets the hidden board, the member never does."""
        owner = _call(_session(world, world.owner), "get_work_report", {})
        member = _call(_session(world, world.member), "get_work_report", {})
        insider = _call(_session(world, world.insider), "get_work_report", {})

        names = {board["name"] for board in owner["structuredContent"]["boards"]}
        assert names == {f"Secret {MARKER}", "Open"}
        assert member["isError"] is False
        assert MARKER not in json.dumps(member)
        assert insider["isError"] is False
        assert MARKER in json.dumps(insider)

    def test_a_member_gets_only_their_own_contributor_row(
        self, world: World, request: pytest.FixtureRequest
    ) -> None:
        """K410: on a board they all open, a member gets the board's whole
        numbers and only their own row; the Owner every row. A member who
        leads another team (other_leader) opens this board as a member
        (K415)."""
        leads = request.node.callspec.params["world"] == "other_leader"
        done = ColumnFactory.create(board_id=world.open_board, name="Done").id
        for who in (world.owner, world.insider, world.member):
            task = TaskFactory.create(
                column_id=world.open_column, board_id=world.open_board, title="Moved"
            )
            move_task.execute(world.workspace_id, task.id, done, actor=Actor.person(who))

        member = _call(_session(world, world.member), "get_work_report", {})["structuredContent"]
        owner = _call(_session(world, world.owner), "get_work_report", {})["structuredContent"]

        assert [row["id"] for row in member["contributors"]] == [world.member]
        assert member["scope"] == ("teams" if leads else "member")
        assert {row["id"] for row in owner["contributors"]} == {
            world.owner,
            world.insider,
            world.member,
        }

    def test_a_leader_gets_others_rows_only_on_their_teams_boards(self, world: World) -> None:
        """K415: the member leads team X and was added to team Z's board.
        On Z's board only their own row, though the insider and the Owner
        work there too; on X's board, the insider's row. The boards' numbers
        are whole, and the hidden board is never in the answer."""
        led, shared = led_and_shared(
            world.workspace_id, leader=world.member, colleague=world.insider
        )
        for board, who in (
            (led, world.insider),
            (shared, world.insider),
            (shared, world.owner),
            (shared, world.member),
        ):
            task = TaskFactory.create(column_id=board.first, board_id=board.id, title="Moved")
            move_task.execute(world.workspace_id, task.id, board.done, actor=Actor.person(who))

        result = _call(_session(world, world.member), "get_work_report", {})

        report = result["structuredContent"]
        rows = {row["id"]: {b["name"] for b in row["boards"]} for row in report["contributors"]}
        assert rows == {world.member: {"Shared"}, world.insider: {"Led"}}
        delivered = {b["name"]: b["delivered"] for b in report["boards"]}
        assert (delivered["Led"], delivered["Shared"]) == (1, 3)
        assert MARKER not in json.dumps(result)

    def test_a_static_workspace_token_reads_what_its_person_reads(self, world: World) -> None:
        auth = AuthContext.for_workspace_token(world.workspace_id, 1, person_id=world.member)

        assert self._boards(McpSession(auth)) == {"Open"}

    def test_a_credential_without_a_person_reads_the_workspace_boards(self, world: World) -> None:
        assert self._boards(_session(world, None)) == {"Open"}

    def test_an_agent_token_reads_its_agent_board_only(self, world: World) -> None:
        auth = AuthContext.for_agent_token(world.workspace_id, 1, world.secret_agent)
        session = McpSession(auth, get_agent.execute(world.secret_agent))

        assert self._boards(session) == {f"Secret {MARKER}"}
        assert _call(session, "get_board", {"board_id": world.open_board})["isError"] is True

    def test_an_open_board_reads_as_before(self, world: World) -> None:
        result = _call(_session(world, world.member), "get_board", {"board_id": world.open_board})

        assert result["isError"] is False
        assert result["structuredContent"]["board"]["name"] == "Open"


# Arguments that hold ids without saying so in their name.
ID_LISTS = {"depends_on"}

# Writes that name something on the private board: refused before they
# run, as not found, acting as an agent of the open board.
WRITE_NAMED: dict[str, list[Arguments]] = {
    "create_agent": [lambda w: {"name": "Spy", "color": "blue", "board_id": w.secret_board}],
    "update_playbook": [lambda w: {"board_id": w.secret_board, "content": "x"}],
    "revert_playbook": [lambda w: {"board_id": w.secret_board, "to_version": 1}],
    "archive_agent": [lambda w: {"agent_id": w.secret_agent}],
    "unarchive_agent": [lambda w: {"agent_id": w.secret_agent}],
    "update_agent": [lambda w: {"agent_id": w.secret_agent, "name": "Spy"}],
    "update_agent_role": [lambda w: {"agent_id": w.secret_agent, "content": "x"}],
    "revert_agent_role": [lambda w: {"agent_id": w.secret_agent, "to_version": 1}],
    "update_board": [lambda w: {"board_id": w.secret_board, "name": "Spy"}],
    "add_column": [lambda w: {"board_id": w.secret_board, "name": "Spy"}],
    "rename_column": [lambda w: {"column_id": w.secret_column, "name": "Spy"}],
    "reorder_columns": [
        lambda w: {"board_id": w.secret_board, "column_ids": [w.secret_column]},
        lambda w: {"board_id": w.open_board, "column_ids": [w.open_column, w.secret_column]},
    ],
    "remove_column": [
        lambda w: {"column_id": w.secret_column},
        lambda w: {"column_id": w.open_column, "target_column_id": w.secret_column},
    ],
    "create_tag": [lambda w: {"board_id": w.secret_board, "name": "Spy", "color": "red"}],
    "update_tag": [lambda w: {"tag_id": w.secret_tag, "name": "Spy"}],
    "delete_tag": [lambda w: {"tag_id": w.secret_tag}],
    "add_tag": [
        lambda w: {"task_id": w.secret_task, "tag_id": w.secret_tag},
        lambda w: {"task_id": w.open_task, "tag_id": w.secret_tag},
    ],
    "remove_tag": [lambda w: {"task_id": w.secret_task, "tag_id": w.secret_tag}],
    "add_comment": [lambda w: {"task_id": w.secret_task, "text": "Spy"}],
    "add_attachment": [
        lambda w: {"task_id": w.secret_task, "filename": "a.txt", "content_base64": "eA=="}
    ],
    "create_upload_link": [lambda w: {"task_id": w.secret_task}],
    "remove_attachment": [lambda w: {"attachment_id": w.secret_attachment}],
    "update_task": [lambda w: {"task_id": w.secret_task, "title": "Spy"}],
    "set_checklist_item": [
        lambda w: {"task_id": w.secret_task, "item": 1, "item_text": "x", "checked": True}
    ],
    "set_task_parent": [
        lambda w: {"task_id": w.secret_task, "parent_id": None},
        lambda w: {"task_id": w.open_task, "parent_id": w.secret_task},
    ],
    "set_task_dependencies": [
        lambda w: {"task_id": w.secret_task, "depends_on": []},
        lambda w: {"task_id": w.open_task, "depends_on": [w.secret_task]},
    ],
    "set_agent_status": [lambda w: {"task_id": w.secret_task, "status": "working"}],
    "create_task": [
        lambda w: {"title": "Spy", "column_id": w.secret_column},
        lambda w: {"title": "Spy", "board_id": w.secret_board},
        lambda w: {"title": "Spy", "board_id": w.open_board, "assignee_agent_id": w.secret_agent},
    ],
    "move_tasks": [
        lambda w: {"task_ids": [w.secret_task], "column_id": w.open_column},
        lambda w: {"task_ids": [w.open_task], "column_id": w.secret_column},
    ],
    "assign_task": [
        lambda w: {"task_id": w.secret_task, "agent_id": w.open_agent},
        lambda w: {"task_id": w.open_task, "agent_id": w.secret_agent},
    ],
    "transition_task": [
        lambda w: {"task_id": w.secret_task, "comment": "Spy"},
        lambda w: {"task_id": w.open_task, "comment": "x", "assign_agent_id": w.secret_agent},
        lambda w: {"task_id": w.open_task, "comment": "x", "column_id": w.secret_column},
    ],
    "unassign_task": [lambda w: {"task_id": w.secret_task, "agent_id": w.secret_agent}],
    "archive_tasks": [lambda w: {"task_ids": [w.secret_task]}],
    "unarchive_task": [lambda w: {"task_id": w.secret_task}],
    "set_column_trigger": [lambda w: {"column_id": w.secret_column, "is_trigger": True}],
    "create_integration": [lambda w: {"column_id": w.secret_column, "name": "Spy"}],
    "update_integration": [lambda w: {"integration_id": w.secret_integration, "name": "Spy"}],
    "set_integration_enabled": [
        lambda w: {"integration_id": w.secret_integration, "enabled": False}
    ],
    "request_approval": [lambda w: {"task_id": w.secret_task, "question": "Spy?"}],
    "approve": [lambda w: {"request_id": w.secret_request}],
    "reply": [lambda w: {"request_id": w.secret_request, "text": "Spy"}],
}

# Writes that take no id on a board, and why they cannot leak one.
NO_IDS: dict[str, str] = {
    "create_board": "creates a new board; names no existing one (K395.7 makes it private)",
}

WRITE_CASES = [(name, i) for name, cases in WRITE_NAMED.items() for i in range(len(cases))]


def _write(session: McpSession, name: str, arguments: JSONObject, as_agent: int) -> JSONObject:
    properties = TOOLS[name].input_schema["properties"]
    event = {"event_id": f"spy-{name}-{next(_events)}"} if "event_id" in properties else {}
    return _call(session, name, {**arguments, **event, "as_agent": as_agent})


_events = itertools.count(1)


def _private_state(world: World) -> str:
    """What the owner reads of the private board: any write that landed
    would change it."""
    owner = _session(world, world.owner)
    calls = [
        ("get_board", {"board_id": world.secret_board}),
        ("list_activity", {"task_id": world.secret_task}),
        ("list_agents", {"board_id": world.secret_board, "include_archived": True}),
        ("list_tags", {"board_id": world.secret_board}),
        ("list_integrations", {"board_id": world.secret_board}),
        ("list_attachments", {"task_id": world.secret_task}),
        ("get_playbook", {"board_id": world.secret_board}),
    ]
    return json.dumps([_call(owner, name, arguments) for name, arguments in calls])


@pytest.mark.integration
class TestMemberWrites:
    @pytest.mark.parametrize(("name", "case"), WRITE_CASES)
    def test_an_id_on_a_private_board_is_refused_like_a_missing_one_and_changes_nothing(
        self, world: World, name: str, case: int
    ) -> None:
        session = _session(world, world.member)
        before = _private_state(world)

        refused = _write(session, name, WRITE_NAMED[name][case](world), world.open_agent)
        missing = _write(session, name, WRITE_NAMED[name][case](world.missing()), world.open_agent)

        assert refused["isError"] is True, _text(refused)
        assert MARKER not in _text(refused)
        assert _without_ids(_text(refused)) == _without_ids(_text(missing))
        assert _private_state(world) == before

    def test_as_agent_of_a_private_board_reads_like_an_unknown_agent(self, world: World) -> None:
        # The K395.2 review's leak: a member's connection acting as the
        # private board's agent, on the open board.
        session = _session(world, world.member)
        arguments = {"task_id": world.open_task, "text": "Hello"}

        refused = _write(session, "add_comment", arguments, world.secret_agent)

        expected = UNKNOWN_AS_AGENT.format(agent_id=world.secret_agent)
        assert refused == {"content": [{"type": "text", "text": expected}], "isError": True}

    def test_as_an_archived_agent_of_a_private_board_reads_like_an_unknown_agent(
        self, world: World
    ) -> None:
        # The K395.3 review: "is archived" would tell the id exists.
        archived = AgentFactory.create(
            board_id=world.secret_board, name=f"Gone {MARKER}", archived_at=timezone.now()
        )
        session = _session(world, world.member)
        arguments = {"task_id": world.open_task, "text": "Hello"}

        refused = _write(session, "add_comment", arguments, archived.id)

        expected = UNKNOWN_AS_AGENT.format(agent_id=archived.id)
        assert refused == {"content": [{"type": "text", "text": expected}], "isError": True}

    def test_an_owner_acts_as_the_private_board_agent(self, world: World) -> None:
        session = _session(world, world.owner)
        arguments = {"task_id": world.secret_task, "text": "Hello"}

        result = _write(session, "add_comment", arguments, world.secret_agent)

        assert result["isError"] is False, _text(result)

    def test_a_member_writes_on_the_open_board_as_before(self, world: World) -> None:
        session = _session(world, world.member)
        arguments = {"task_id": world.open_task, "text": "Hello"}

        assert _write(session, "add_comment", arguments, world.open_agent)["isError"] is False

    def test_a_person_without_access_is_not_assigned(self, world: World) -> None:
        session = _session(world, world.owner)
        arguments = {"task_id": world.secret_task, "person_id": world.member}

        refused = _write(session, "assign_task", arguments, world.secret_agent)

        assert refused["isError"] is True
        assert _text(refused) == f"Person {world.member} has no access to this board."


@dataclass(frozen=True)
class TeamBoard:
    board: int
    column: int
    agent: int


def _team_board(
    workspace_id: int, name: str, visibility: BoardVisibility, team_id: int
) -> TeamBoard:
    board = BoardFactory.create(
        workspace_id=workspace_id, name=name, visibility=visibility, team_id=team_id
    )
    column = ColumnFactory.create(board=board)
    return TeamBoard(board.id, column.id, AgentFactory.create(board=board).id)


def _team_boards(workspace_id: int, person: int, *, leads: bool) -> dict[str, TeamBoard]:
    """Team X, with `person` in it (its leader when `leads`), and team X's
    Team and Private boards plus another team's Team board, by name."""
    mine, theirs = TeamFactory.create_batch(2, workspace_id=workspace_id)
    TeamMemberFactory.create(team=mine, person_id=person, is_leader=leads)
    shapes = {
        f"Ours {MARKER}": (BoardVisibility.TEAM, mine.id),
        f"Our private {MARKER}": (BoardVisibility.PRIVATE, mine.id),
        f"Theirs {MARKER}": (BoardVisibility.TEAM, theirs.id),
    }
    return {
        name: _team_board(workspace_id, name, visibility, team_id)
        for name, (visibility, team_id) in shapes.items()
    }


def _reaches(session: McpSession, boards: dict[str, TeamBoard]) -> set[str]:
    """The boards the session reads and writes on, checked to agree with
    list_boards: get_board answers and create_task lands, as one of the
    board's agents."""
    listed = _call(session, "list_boards", {})["structuredContent"]["boards"]
    reached = {board["name"] for board in listed} & set(boards)
    for name, team_board in boards.items():
        read = _call(session, "get_board", {"board_id": team_board.board})
        arguments = {"title": "Hi", "column_id": team_board.column}
        wrote = _write(session, "create_task", arguments, team_board.agent)
        assert (read["isError"], wrote["isError"]) == (name not in reached,) * 2, (
            name,
            _text(wrote),
        )
    return reached


@pytest.mark.integration
class TestTeams:
    """K398 (request 449, decision 5; request 464, default 1): the team
    reads its Team board, its leader also its Private one, nobody another
    team's board; through the person's connection, reading and writing."""

    @pytest.mark.parametrize("leads", [False, True], ids=["member", "leader"])
    def test_a_team_reaches_its_team_board_and_its_leader_every_board_of_it(
        self, db: None, leads: bool
    ) -> None:
        person = MembershipFactory.create(role=Role.MEMBER)
        boards = _team_boards(person.workspace_id, person.user_id, leads=leads)
        session = McpSession(
            AuthContext.for_oauth(person.workspace_id, 1, person_id=person.user_id)
        )

        expected = {f"Ours {MARKER}"} | ({f"Our private {MARKER}"} if leads else set())
        assert _reaches(session, boards) == expected

    def test_a_person_in_two_teams_reaches_the_team_boards_of_both(self, db: None) -> None:
        person = MembershipFactory.create(role=Role.MEMBER)
        boards = {}
        for name in (f"Growth {MARKER}", f"Dev {MARKER}"):
            team = TeamFactory.create(workspace_id=person.workspace_id)
            TeamMemberFactory.create(team=team, person_id=person.user_id)
            boards[name] = _team_board(person.workspace_id, name, BoardVisibility.TEAM, team.id)
        session = McpSession(
            AuthContext.for_oauth(person.workspace_id, 1, person_id=person.user_id)
        )

        assert _reaches(session, boards) == set(boards)

    def test_a_person_who_left_reaches_no_team_board_through_a_stale_team_row(
        self, db: None
    ) -> None:
        """Request 464, default 6: who leaves the workspace leaves its
        teams. Removing a member leaves their team rows behind today; a
        credential still naming them reads no board of the team, not even
        as its leader."""
        person = MembershipFactory.create(role=Role.MEMBER)
        owner = MembershipFactory.create(workspace_id=person.workspace_id, role=Role.OWNER)
        boards = _team_boards(person.workspace_id, person.user_id, leads=True)
        remove_member.execute(
            person.workspace_id, person.user_id, actor=Actor.person(owner.user_id)
        )
        session = McpSession(
            AuthContext.for_oauth(person.workspace_id, 1, person_id=person.user_id)
        )

        assert _reaches(session, boards) == set()
