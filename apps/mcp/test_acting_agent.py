"""K31.2: every MCP write names the agent it acts as (`as_agent`), but
create_board and create_agent, where it is optional (K65).

The credential (an agent token or a workspace token) only decides the
workspace; `as_agent` decides who a change is attributed to and keys its
event_id. These tests drive every write tool over HTTP, with real tokens,
so the contract holds for the registry as it is, not for a sample.
"""

import itertools
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest
from django.apps import apps as django_apps
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.domain.exceptions import EventIdUsedByAnotherAction
from apps.agents.factories import AgentFactory
from apps.agents.usecases import archive_agent, generate_agent_token, issue_workspace_token
from apps.boards._archive_helpers import archive_board, unarchive_board
from apps.boards._column_helpers import new_board
from apps.boards.usecases import add_column, list_columns
from apps.integrations.factories import IntegrationFactory
from apps.integrations.usecases import create_integration
from apps.mcp.acting import INVALID_AS_AGENT, MISSING_AS_AGENT, UNKNOWN_AS_AGENT
from apps.mcp.tools.base import WRITE_TOOLS
from apps.mcp.tools.registry import TOOLS
from apps.playbooks.usecases import update_agent_role, update_playbook
from apps.tasks._activity_helpers import timeline
from apps.tasks._attachment_helpers import PNG
from apps.tasks.domain.attachments import MCP_MAX_BYTES
from apps.tasks.domain.entities import TaskData
from apps.tasks.factories import TaskAssigneeFactory
from apps.tasks.usecases import (
    add_attachment,
    add_tag,
    answer_approval,
    archive_task,
    assign_task,
    create_tag,
    create_task,
    request_approval,
)
from apps.workspaces.factories import MembershipFactory, a_person

JSONObject = dict[str, Any]
_unique = itertools.count(1)


@dataclass(frozen=True)
class World:
    """One workspace with a To do / Doing / Done board, a task in To do,
    a member person and three agents: A and B act, C asks for approvals."""

    workspace_id: int
    board_id: int
    columns: list[int]
    task_id: int
    person_id: int
    a: int
    b: int
    c: int


@pytest.fixture
def world(db: None) -> World:
    workspace_id, board_id, columns = new_board()
    task = create_task.execute(workspace_id, columns[0], TaskData(title="T"), actor=a_person())
    a, b, c = (AgentFactory.create(workspace_id=workspace_id, name=n) for n in "ABC")
    person = MembershipFactory.create(workspace_id=workspace_id).user
    return World(workspace_id, board_id, columns, task.id, person.pk, a.id, b.id, c.id)


def _workspace_token(world: World) -> str:
    # Issued by a person of the workspace: create_board makes them the new
    # board's member, and refuses a credential with nobody behind it (K395.7).
    return issue_workspace_token.execute(
        world.workspace_id, "Claude", Actor.person(world.person_id)
    ).raw


def _agent_token(world: World, agent_id: int) -> str:
    return generate_agent_token.execute(world.workspace_id, agent_id)


def _call(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    params = {"name": tool, "arguments": arguments}
    call = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": params}
    response = client.post(
        "/mcp",
        data=json.dumps(call),
        content_type="application/json",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.content
    result: JSONObject = response.json()["result"]
    return result


def _ok(client: Client, token: str, tool: str, arguments: JSONObject) -> JSONObject:
    result = _call(client, token, tool, arguments)
    assert result["isError"] is False, result["content"]
    content: JSONObject = result["structuredContent"]
    return content


# --- One valid call per write tool -------------------------------------------
# Each builder prepares what its tool needs (through the use cases, as a
# person would in the UI) and returns the arguments, without as_agent, and
# the task whose timeline the call writes to (None for board and agent
# changes, which keep no history yet, #100).

Prepared = tuple[JSONObject, int | None]
Builder = Callable[[World, int], Prepared]


def _event() -> str:
    return f"evt-{next(_unique)}"


def _fresh_task(world: World) -> int:
    task = create_task.execute(
        world.workspace_id, world.columns[0], TaskData(title="Fresh"), actor=a_person()
    )
    return task.id


def _checklist_task(world: World) -> int:
    task = create_task.execute(
        world.workspace_id,
        world.columns[0],
        TaskData(title="Fresh", description="- [ ] Ship"),
        actor=a_person(),
    )
    return task.id


def _fresh_column(world: World) -> int:
    return add_column.execute(world.workspace_id, world.board_id, f"Extra {next(_unique)}").id


def _open_request(world: World) -> int:
    request = request_approval.execute(
        Actor.agent(world.c), world.workspace_id, _fresh_task(world), "Ship?", None, _event()
    )
    return request.id


def _assigned(world: World, agent_id: int) -> int:
    task_id = _fresh_task(world)
    assign_task.execute(world.workspace_id, task_id, Actor.agent(agent_id), actor=a_person())
    return task_id


def _archived(world: World) -> int:
    task_id = _fresh_task(world)
    archive_task.execute(world.workspace_id, task_id, actor=a_person())
    return task_id


def _reordered(world: World) -> list[int]:
    return [c.id for c in list_columns.execute(world.workspace_id, world.board_id)][::-1]


def _playbook_versions(world: World) -> int:
    """Two more playbook versions, so version 1 differs from the current."""
    for _ in range(2):
        update_playbook.execute(world.workspace_id, f"P {next(_unique)}", actor=a_person())
    return 1


def _role_versions(world: World) -> int:
    """Two more versions of agent c's role, so version 1 differs from the
    current one."""
    for _ in range(2):
        update_agent_role.execute(
            world.workspace_id, world.c, f"R {next(_unique)}", actor=a_person()
        )
    return 1


def _attachment(world: World) -> str:
    attachment = add_attachment.execute(
        world.workspace_id, world.task_id, "a.png", PNG, limit=MCP_MAX_BYTES, actor=a_person()
    )
    return str(attachment.id)


def _archived_agent(world: World) -> int:
    agent = AgentFactory.create(workspace_id=world.workspace_id)
    archive_agent.execute(world.workspace_id, agent.id, actor=a_person())
    return agent.id


def _integration(world: World) -> int:
    return create_integration.execute(
        world.workspace_id,
        world.columns[0],
        f"Hook {next(_unique)}",
        "generic_json",
        actor=a_person(),
    ).id


def _approve(world: World, agent_id: int) -> Prepared:
    request_id = _open_request(world)
    return {"request_id": request_id, "text": "Go"}, None


def _reply(world: World, agent_id: int) -> Prepared:
    return {"request_id": _open_request(world), "text": "Not yet"}, None


def _new_tag(world: World) -> int:
    return create_tag.execute(
        world.workspace_id,
        world.board_id,
        f"T{next(_unique)}",
        "red",
        actor=a_person(),
    ).id


def _attached_tag(world: World) -> int:
    tag_id = _new_tag(world)
    add_tag.execute(world.workspace_id, world.task_id, tag_id, actor=a_person())
    return tag_id


BUILDERS: dict[str, Builder] = {
    "update_playbook": lambda w, _: (
        {"content": f"Rules {next(_unique)}", "event_id": _event()},
        None,
    ),
    "archive_agent": lambda w, _: (
        {"agent_id": AgentFactory.create(workspace_id=w.workspace_id).id, "event_id": _event()},
        None,
    ),
    "unarchive_agent": lambda w, _: (
        {"agent_id": _archived_agent(w), "event_id": _event()},
        None,
    ),
    "update_agent": lambda w, _: (
        {"agent_id": w.c, "name": f"C {next(_unique)}", "event_id": _event()},
        None,
    ),
    "update_agent_role": lambda w, _: (
        {"agent_id": w.c, "content": f"Role {next(_unique)}", "event_id": _event()},
        None,
    ),
    "revert_agent_role": lambda w, _: (
        {"agent_id": w.c, "to_version": _role_versions(w), "event_id": _event()},
        None,
    ),
    "revert_playbook": lambda w, _: (
        {"to_version": _playbook_versions(w), "event_id": _event()},
        None,
    ),
    "create_agent": lambda w, _: (
        {"name": f"Agent {next(_unique)}", "color": "olive", "event_id": _event()},
        None,
    ),
    "create_board": lambda w, _: (
        {"name": f"Board {next(_unique)}", "template": "blank", "event_id": _event()},
        None,
    ),
    "update_board": lambda w, _: (
        {"board_id": w.board_id, "name": f"Dev {next(_unique)}", "event_id": _event()},
        None,
    ),
    "add_column": lambda w, _: (
        {"board_id": w.board_id, "name": "QA", "event_id": _event()},
        None,
    ),
    "rename_column": lambda w, _: (
        {"column_id": w.columns[1], "name": f"Doing {next(_unique)}"},
        None,
    ),
    "reorder_columns": lambda w, _: (
        {"board_id": w.board_id, "column_ids": _reordered(w)},
        None,
    ),
    "remove_column": lambda w, _: ({"column_id": _fresh_column(w), "event_id": _event()}, None),
    "set_column_trigger": lambda w, _: ({"column_id": w.columns[2], "is_trigger": True}, None),
    "create_integration": lambda w, _: (
        {"column_id": w.columns[0], "name": f"Hook {next(_unique)}", "event_id": _event()},
        None,
    ),
    "update_integration": lambda w, _: (
        {"integration_id": _integration(w), "name": f"Hook {next(_unique)}", "event_id": _event()},
        None,
    ),
    "set_integration_enabled": lambda w, _: (
        {"integration_id": _integration(w), "enabled": False, "event_id": _event()},
        None,
    ),
    "create_task": lambda w, _: (
        {"column_id": w.columns[0], "title": "New", "event_id": _event()},
        None,
    ),
    "update_task": lambda w, _: (
        {"task_id": w.task_id, "title": f"T {next(_unique)}"},
        w.task_id,
    ),
    "set_checklist_item": lambda w, _: (
        {
            "task_id": (t := _checklist_task(w)),
            "item": 0,
            "item_text": "Ship",
            "checked": True,
            "event_id": _event(),
        },
        t,
    ),
    "set_task_parent": lambda w, _: (
        {"task_id": (t := _fresh_task(w)), "parent_id": w.task_id, "event_id": _event()},
        t,
    ),
    "set_task_dependencies": lambda w, _: (
        {"task_id": (t := _fresh_task(w)), "depends_on": [w.task_id], "event_id": _event()},
        t,
    ),
    "move_tasks": lambda w, _: (
        {"task_ids": [(t := _fresh_task(w))], "column_id": w.columns[1], "event_id": _event()},
        t,
    ),
    "assign_task": lambda w, _: (
        {"task_id": (t := _fresh_task(w)), "person_id": w.person_id},
        t,
    ),
    "transition_task": lambda w, _: (
        {
            "task_id": (t := _fresh_task(w)),
            "column_id": w.columns[1],
            "comment": "Passing it on",
            "event_id": _event(),
        },
        t,
    ),
    "unassign_task": lambda w, agent_id: (
        {"task_id": (t := _assigned(w, w.c)), "agent_id": w.c},
        t,
    ),
    "archive_tasks": lambda w, _: (
        {"task_ids": [(t := _fresh_task(w))], "event_id": _event()},
        t,
    ),
    "unarchive_task": lambda w, _: ({"task_id": (t := _archived(w))}, t),
    "add_comment": lambda w, _: (
        {"task_id": w.task_id, "text": "On it", "event_id": _event()},
        w.task_id,
    ),
    "add_attachment": lambda w, _: (
        {
            "task_id": w.task_id,
            "filename": "a.png",
            "content_base64": "iVBORw0KGgoAAAAA",
            "event_id": _event(),
        },
        w.task_id,
    ),
    # K434: no timeline entry until a file is sent to the link (the link
    # row's agent is asserted in tasks/usecases/test_create_upload_link.py).
    "create_upload_link": lambda w, _: ({"task_id": w.task_id, "event_id": _event()}, None),
    "remove_attachment": lambda w, _: (
        {"attachment_id": _attachment(w), "event_id": _event()},
        w.task_id,
    ),
    "set_agent_status": lambda w, agent_id: (
        {"task_id": (t := _assigned(w, agent_id)), "status": "working"},
        t,
    ),
    "request_approval": lambda w, _: (
        {"task_id": w.task_id, "question": "Ship?", "event_id": _event()},
        w.task_id,
    ),
    "approve": _approve,
    "reply": _reply,
    "create_tag": lambda w, _: (
        {
            "board_id": w.board_id,
            "name": f"T{next(_unique)}",
            "color": "red",
            "event_id": _event(),
        },
        None,
    ),
    "update_tag": lambda w, _: (
        {"tag_id": _new_tag(w), "name": f"U{next(_unique)}", "event_id": _event()},
        None,
    ),
    "delete_tag": lambda w, _: ({"tag_id": _new_tag(w), "event_id": _event()}, None),
    "add_tag": lambda w, _: ({"task_id": w.task_id, "tag_id": _new_tag(w)}, None),
    "remove_tag": lambda w, _: ({"task_id": w.task_id, "tag_id": _attached_tag(w)}, None),
}

WRITES = sorted(BUILDERS)
# K65: as_agent is optional in the workspace writes; without it an agent
# token acts as its own agent and a workspace token as no agent
# (test_optional_as_agent.py). Every other write still refuses a call
# without it.
OPTIONAL_AS_AGENT = {"create_board", "create_agent"}
REQUIRED_AS_AGENT = sorted(set(WRITES) - OPTIONAL_AS_AGENT)
# set_my_status, its deprecated alias, left in K175 (approval 149).
STATUS_TOOLS = ["set_agent_status"]


# The writes keyed by an event_id (CLAUDE.md, "Idempotency").
EVENT_WRITES = sorted(
    name for name in WRITES if "event_id" in TOOLS[name].input_schema["properties"]
)


def _snapshot() -> JSONObject:
    """Every row of the domain tables: a refused call must leave all of them
    as they were. Token tables are left out: authenticating may touch them."""
    labels = ("boards", "tasks", "agents", "dispatches", "playbooks", "integrations")
    return {
        model._meta.label: list(model._default_manager.order_by("pk").values())
        for label in labels
        for model in django_apps.get_app_config(label).get_models()
        if not model.__name__.endswith("Token")
    }


def _task_of(tool: str, content: JSONObject, prepared_task: int | None) -> int | None:
    """The task whose timeline the call wrote to."""
    if tool == "create_task":
        task_id: int = content["task"]["id"]
        return task_id
    if tool in ("approve", "reply"):
        answered: int = content["approval_request"]["task_id"]
        return answered
    return prepared_task


@pytest.mark.integration
@pytest.mark.django_db
class TestTheWriteToolsAreTheRegistrysWriteTools:
    def test_every_write_tool_is_covered_here(self) -> None:
        registered = sorted(name for name, tool in TOOLS.items() if isinstance(tool, WRITE_TOOLS))

        assert registered == WRITES


@pytest.mark.integration
@pytest.mark.django_db
class TestRefusedWrites:
    @pytest.mark.parametrize("kind", ["workspace_token", "agent_token"])
    @pytest.mark.parametrize("tool", REQUIRED_AS_AGENT)
    def test_a_write_without_as_agent_is_refused_and_changes_nothing(
        self, client: Client, world: World, tool: str, kind: str
    ) -> None:
        token = (
            _workspace_token(world) if kind == "workspace_token" else _agent_token(world, world.a)
        )
        arguments, _ = BUILDERS[tool](world, world.a)
        before = _snapshot()

        result = _call(client, token, tool, arguments)

        assert result == {"content": [{"type": "text", "text": MISSING_AS_AGENT}], "isError": True}
        assert _snapshot() == before

    @pytest.mark.parametrize("bad", [0, -3, None, "2", True])
    @pytest.mark.parametrize("tool", REQUIRED_AS_AGENT)
    def test_a_malformed_as_agent_is_refused_and_changes_nothing(
        self, client: Client, world: World, tool: str, bad: object
    ) -> None:
        arguments, _ = BUILDERS[tool](world, world.a)
        before = _snapshot()

        result = _call(client, _workspace_token(world), tool, {**arguments, "as_agent": bad})

        expected = MISSING_AS_AGENT if bad is None else INVALID_AS_AGENT
        assert result == {"content": [{"type": "text", "text": expected}], "isError": True}
        assert _snapshot() == before

    @pytest.mark.parametrize("kind", ["workspace_token", "agent_token"])
    @pytest.mark.parametrize("tool", WRITES)
    def test_an_agent_of_another_workspace_is_refused_and_changes_nothing(
        self, client: Client, world: World, tool: str, kind: str
    ) -> None:
        token = (
            _workspace_token(world) if kind == "workspace_token" else _agent_token(world, world.a)
        )
        foreign = AgentFactory.create().id
        arguments, _ = BUILDERS[tool](world, world.a)
        before = _snapshot()

        result = _call(client, token, tool, {**arguments, "as_agent": foreign})

        message = UNKNOWN_AS_AGENT.format(agent_id=foreign)
        assert result == {"content": [{"type": "text", "text": message}], "isError": True}
        assert _snapshot() == before

    @pytest.mark.parametrize("kind", ["workspace_token", "agent_token"])
    @pytest.mark.parametrize("tool", WRITES)
    def test_no_token_acts_as_an_integration(
        self, client: Client, world: World, tool: str, kind: str
    ) -> None:
        # K134.2, ADR-002: as_agent names agents only. An integration of the
        # workspace (with an id no agent has) is an unknown agent, and
        # nothing is written in its name.
        token = (
            _workspace_token(world) if kind == "workspace_token" else _agent_token(world, world.a)
        )
        integration = IntegrationFactory.create(
            id=987_654, column_id=world.columns[0], board_id=world.board_id, name="Sentry"
        )
        arguments, _ = BUILDERS[tool](world, world.a)
        before = _snapshot()

        result = _call(client, token, tool, {**arguments, "as_agent": integration.pk})

        message = UNKNOWN_AS_AGENT.format(agent_id=integration.pk)
        assert result == {"content": [{"type": "text", "text": message}], "isError": True}
        assert _snapshot() == before

    def test_an_unknown_agent_reads_like_a_foreign_one(self, client: Client, world: World) -> None:
        # One message for both, so a caller cannot probe other workspaces.
        arguments, _ = BUILDERS["add_comment"](world, world.a)

        result = _call(
            client, _workspace_token(world), "add_comment", {**arguments, "as_agent": 999_999}
        )

        assert result["content"][0]["text"] == UNKNOWN_AS_AGENT.format(agent_id=999_999)


@pytest.mark.integration
@pytest.mark.django_db
class TestActingAs:
    @pytest.mark.parametrize("tool", WRITES)
    def test_one_workspace_token_acts_as_each_agent_it_names(
        self, client: Client, world: World, tool: str
    ) -> None:
        token = _workspace_token(world)

        for agent_id in (world.a, world.b):
            arguments, task_id = BUILDERS[tool](world, agent_id)
            content = _ok(client, token, tool, {**arguments, "as_agent": agent_id})

            written_to = _task_of(tool, content, task_id)
            if written_to is not None:
                _, actor, _, payload = timeline(written_to)[-1]
                assert actor == Actor.agent(agent_id)
                assert payload["credential"]["kind"] == "workspace_token"

    # K395.7: an agent token creates no board (no person to make its member).
    @pytest.mark.parametrize("tool", [tool for tool in WRITES if tool != "create_board"])
    def test_an_agent_token_acts_as_the_agent_it_names_not_its_owner(
        self, client: Client, world: World, tool: str
    ) -> None:
        # The owner (K31 #6): as_agent always, whatever the token; the owner of
        # an agent token is not a default and does not win over as_agent.
        token = _agent_token(world, world.a)
        arguments, task_id = BUILDERS[tool](world, world.b)

        content = _ok(client, token, tool, {**arguments, "as_agent": world.b})

        written_to = _task_of(tool, content, task_id)
        if written_to is not None:
            _, actor, _, payload = timeline(written_to)[-1]
            assert actor == Actor.agent(world.b)
            assert payload["credential"]["kind"] == "agent_token"

    def test_an_agent_token_may_name_its_own_agent(self, client: Client, world: World) -> None:
        token = _agent_token(world, world.a)

        _ok(
            client,
            token,
            "add_comment",
            {"task_id": world.task_id, "text": "Hi", "event_id": "e", "as_agent": world.a},
        )

        assert timeline(world.task_id)[-1][1] == Actor.agent(world.a)

    @pytest.mark.parametrize("tool", STATUS_TOOLS)
    def test_status_is_set_for_as_agent_who_is_also_the_actor(
        self, client: Client, world: World, tool: str
    ) -> None:
        # Two agents on one task, one workspace token: each call changes
        # only the status of the agent it names, and the timeline says so.
        task_id = _assigned(world, world.a)
        assign_task.execute(world.workspace_id, task_id, Actor.agent(world.b), actor=a_person())
        token = _workspace_token(world)

        _ok(client, token, tool, {"task_id": task_id, "status": "working", "as_agent": world.b})
        _ok(
            client,
            token,
            tool,
            {"task_id": task_id, "status": "error", "message": "**Boom**", "as_agent": world.a},
        )

        task = _ok(client, token, "get_task", {"task_id": task_id})["task"]
        assert [(a["id"], a["status"]) for a in task["assignees"]] == [
            (world.a, "error"),
            (world.b, "working"),
        ]
        changes = [e for e in timeline(task_id) if e[0] == "status_changed"]
        assert [
            (actor, payload["agent"]["id"], payload["to"]) for _, actor, _, payload in changes
        ] == [
            (Actor.agent(world.b), world.b, "working"),
            (Actor.agent(world.a), world.a, "error"),
        ]
        # The message stays raw: Markdown is rendered on display (K32).
        assert changes[-1][2] == "**Boom**"

    @pytest.mark.parametrize("tool", STATUS_TOOLS)
    def test_status_refuses_an_as_agent_not_on_the_task_and_changes_nothing(
        self, client: Client, world: World, tool: str
    ) -> None:
        # The token's owner is assigned; as_agent is not: as_agent decides.
        task_id = _assigned(world, world.a)
        before = _snapshot()

        result = _call(
            client,
            _agent_token(world, world.a),
            tool,
            {"task_id": task_id, "status": "working", "as_agent": world.b},
        )

        assert result == {
            "content": [{"type": "text", "text": "This agent is not assigned to the task."}],
            "isError": True,
        }
        assert _snapshot() == before

    def test_approve_refuses_the_agent_that_asked(self, client: Client, world: World) -> None:
        # "An agent cannot answer its own request" applies to as_agent.
        request_id = _open_request(world)

        result = _call(
            client,
            _workspace_token(world),
            "approve",
            {"request_id": request_id, "as_agent": world.c},
        )

        assert result["isError"] is True
        assert result["content"][0]["text"] == "An agent cannot answer its own approval request."


@pytest.mark.integration
@pytest.mark.django_db
class TestIdempotencyIsKeyedByAsAgent:
    def test_replay_of_the_same_as_agent_and_event_id_returns_the_first_comment(
        self, client: Client, world: World
    ) -> None:
        # The same key through two credentials is still one call: the key is
        # the effective actor, not the token.
        arguments = {
            "task_id": world.task_id,
            "text": "Once",
            "event_id": "c-1",
            "as_agent": world.a,
        }

        first = _ok(client, _workspace_token(world), "add_comment", arguments)
        second = _ok(client, _agent_token(world, world.b), "add_comment", arguments)

        assert first == second
        assert [e[0] for e in timeline(world.task_id)] == ["created", "comment"]

    def test_the_same_event_id_as_another_agent_is_another_call(
        self, client: Client, world: World
    ) -> None:
        token = _workspace_token(world)
        arguments = {"task_id": world.task_id, "text": "Twice", "event_id": "c-1"}

        _ok(client, token, "add_comment", {**arguments, "as_agent": world.a})
        _ok(client, token, "add_comment", {**arguments, "as_agent": world.b})

        comments = [e[1] for e in timeline(world.task_id) if e[0] == "comment"]
        assert comments == [Actor.agent(world.a), Actor.agent(world.b)]

    def test_replay_of_create_task_creates_one_task_per_as_agent(
        self, client: Client, world: World
    ) -> None:
        token = _workspace_token(world)
        arguments = {"column_id": world.columns[1], "title": "Once", "event_id": "t-1"}

        as_a = [_ok(client, token, "create_task", {**arguments, "as_agent": world.a}) for _ in "12"]
        as_b = _ok(client, token, "create_task", {**arguments, "as_agent": world.b})

        assert as_a[0] == as_a[1]
        assert as_b["task"]["id"] != as_a[0]["task"]["id"]
        listed = _ok(
            client, token, "list_tasks", {"board_id": world.board_id, "column_id": world.columns[1]}
        )
        assert len(listed["tasks"]) == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestReadsNeedNoAgent:
    @pytest.mark.parametrize("kind", ["workspace_token", "agent_token"])
    def test_reads_run_without_as_agent(self, client: Client, world: World, kind: str) -> None:
        token = (
            _workspace_token(world) if kind == "workspace_token" else _agent_token(world, world.a)
        )
        request_id = _open_request(world)
        reads: list[tuple[str, JSONObject]] = [
            ("whoami", {}),
            ("list_boards", {}),
            ("list_people", {}),
            ("list_agents", {}),
            ("list_board_templates", {}),
            ("get_board", {"board_id": world.board_id}),
            ("list_tasks", {"board_id": world.board_id}),
            ("get_task", {"task_id": world.task_id}),
            ("list_activity", {"task_id": world.task_id}),
            ("get_approval_request", {"request_id": request_id}),
            ("list_waiting", {}),
        ]

        for tool, arguments in reads:
            _ok(client, token, tool, arguments)

        boards = _ok(client, token, "list_boards", {})["boards"]
        assert [b["id"] for b in boards] == [world.board_id]

    def test_a_read_refuses_as_agent_as_an_unknown_argument(
        self, client: Client, world: World
    ) -> None:
        # Reads are identity-free: naming an agent there would suggest it
        # filters something.
        result = _call(client, _workspace_token(world), "list_boards", {"as_agent": world.a})

        assert result == {
            "content": [{"type": "text", "text": "Unknown argument 'as_agent'."}],
            "isError": True,
        }


def _ask(client: Client, token: str, world: World, as_agent: int, event_id: str) -> JSONObject:
    arguments = {
        "task_id": world.task_id,
        "question": "**Ship** it?",
        "event_id": event_id,
        "as_agent": as_agent,
    }
    request: JSONObject = _ok(client, token, "request_approval", arguments)["approval_request"]
    return request


@pytest.mark.integration
@pytest.mark.django_db
class TestApprovalsFollowAsAgent:
    """K31.3: the requester and the answerer of an approval request are the
    agents the calls name, whatever the token. An agent's answer is
    coordination between agents (human-in-the-loop through a bot), recorded
    as that agent's, never as a person's."""

    @pytest.mark.parametrize("answer", ["approve", "reply"])
    def test_one_token_asks_as_one_agent_and_answers_as_another(
        self, client: Client, world: World, answer: str
    ) -> None:
        token = _workspace_token(world)
        asked = _ask(client, token, world, world.a, "q-1")

        answered = _ok(
            client,
            token,
            answer,
            {"request_id": asked["id"], "text": "_Go_", "as_agent": world.b},
        )["approval_request"]

        polled = _ok(client, token, "get_approval_request", {"request_id": asked["id"]})
        # The poll also names who answered and says when (K67).
        assert polled["approval_request"]["answered_by"] == {**answered["answered_by"], "name": "B"}
        assert {k: v for k, v in polled["approval_request"].items() if k in answered} == {
            **answered,
            "answered_by": polled["approval_request"]["answered_by"],
        }
        assert (answered["agent_id"], answered["answered_by"]) == (
            world.a,
            {"kind": "agent", "id": world.b},
        )
        # Question and answer stay raw: Markdown is rendered on display (K32).
        assert (answered["question"], answered["answer"]) == ("**Ship** it?", "_Go_")
        kind = "approved" if answer == "approve" else "replied"
        entries = [(e[0], e[1], e[2]) for e in timeline(world.task_id)][1:]
        assert entries == [
            ("approval_requested", Actor.agent(world.a), "**Ship** it?"),
            (kind, Actor.agent(world.b), "_Go_"),
        ]

    @pytest.mark.parametrize("answer", ["approve", "reply"])
    def test_the_agent_that_asked_cannot_answer_through_any_token(
        self, client: Client, world: World, answer: str
    ) -> None:
        # The agent token of B does not make A's own request answerable by A.
        asked = _ask(client, _workspace_token(world), world, world.a, "q-1")
        before = _snapshot()

        result = _call(
            client,
            _agent_token(world, world.b),
            answer,
            {"request_id": asked["id"], "text": "Go", "as_agent": world.a},
        )

        assert result == {
            "content": [
                {"type": "text", "text": "An agent cannot answer its own approval request."}
            ],
            "isError": True,
        }
        assert _snapshot() == before

    def test_the_first_answer_wins_whoever_answers_next(self, client: Client, world: World) -> None:
        token = _workspace_token(world)
        asked = _ask(client, token, world, world.a, "q-1")
        first = _ok(client, token, "approve", {"request_id": asked["id"], "as_agent": world.b})

        late = _ok(
            client,
            token,
            "reply",
            {"request_id": asked["id"], "text": "No", "as_agent": world.c},
        )

        assert late == first
        assert first["approval_request"]["state"] == "approved"
        assert first["approval_request"]["answered_by"] == {"kind": "agent", "id": world.b}
        kinds = [e[0] for e in timeline(world.task_id)]
        assert kinds == ["created", "approval_requested", "approved"]

    def test_a_person_answering_after_a_bot_gets_the_bot_answer(
        self, client: Client, world: World
    ) -> None:
        token = _workspace_token(world)
        asked = _ask(client, token, world, world.a, "q-1")
        _ok(client, token, "approve", {"request_id": asked["id"], "as_agent": world.b})

        request = answer_approval.execute(
            Actor.person(world.person_id), world.workspace_id, asked["id"], False, "No"
        )

        assert (request.state, request.answered_by_agent_id) == ("approved", world.b)
        assert [e[0] for e in timeline(world.task_id)][-1] == "approved"

    def test_replay_of_request_approval_is_keyed_by_as_agent(
        self, client: Client, world: World
    ) -> None:
        first = _ask(client, _workspace_token(world), world, world.a, "q-1")
        replay = _ask(client, _agent_token(world, world.b), world, world.a, "q-1")
        as_b = _ask(client, _workspace_token(world), world, world.b, "q-1")

        assert replay == first
        assert (as_b["agent_id"], as_b["id"] != first["id"]) == (world.b, True)
        superseded = _ok(
            client, _workspace_token(world), "get_approval_request", {"request_id": first["id"]}
        )
        assert superseded["approval_request"]["state"] == "superseded"


# --- K57.4: as_agent must be an agent of the board the write acts on ---------
# A write on a board (its columns, tasks, approvals, playbook, or its agents'
# roles) refuses an agent of another board. Workspace writes accept any.

WORKSPACE_WRITES = ["create_agent", "create_board"]
BOARD_WRITES = [tool for tool in WRITES if tool not in WORKSPACE_WRITES]


def _outsider(world: World) -> tuple[int, int]:
    """(board id, agent id): a second board of the workspace and its agent."""
    _, board_id, _ = new_board(world.workspace_id, name="Security")
    return board_id, AgentFactory.create(workspace_id=world.workspace_id, board_id=board_id).id


def _on_another_board(world: World, agent_id: int, board_id: int) -> str:
    return (
        f'as_agent {agent_id} belongs to board "Security" (board_id={board_id}), '
        f"not to board_id={world.board_id}, where this write acts. Act as an agent of "
        f"that board (list_agents with board_id={world.board_id})."
    )


def _board_write(world: World, tool: str, agent_id: int) -> JSONObject:
    """The arguments of a valid call of `tool` on the world's board, as
    `agent_id`. A status is set on a task the agent was assigned to before
    K57.3 refused assignments across boards (the Claude 5 of production)."""
    if tool in STATUS_TOOLS:
        task_id = _fresh_task(world)
        TaskAssigneeFactory.create(task_id=task_id, agent_id=agent_id)
        return {"task_id": task_id, "status": "working"}
    arguments, _ = BUILDERS[tool](world, agent_id)
    return arguments


@pytest.mark.integration
@pytest.mark.django_db
class TestAsAgentOfTheBoard:
    def test_every_write_is_either_a_board_or_a_workspace_write(self) -> None:
        assert sorted(BOARD_WRITES + WORKSPACE_WRITES) == WRITES

    @pytest.mark.parametrize("kind", ["workspace_token", "agent_token"])
    @pytest.mark.parametrize("tool", BOARD_WRITES)
    def test_an_agent_of_another_board_is_refused_and_changes_nothing(
        self, client: Client, world: World, tool: str, kind: str
    ) -> None:
        # The agent token of a board-1 agent does not widen as_agent either.
        board_id, outsider = _outsider(world)
        token = (
            _workspace_token(world) if kind == "workspace_token" else _agent_token(world, world.a)
        )
        arguments = _board_write(world, tool, outsider)
        before = _snapshot()

        result = _call(client, token, tool, {**arguments, "as_agent": outsider})

        # K395.3 (decision 8): an agent token reaches its own agent's board
        # only, so another board's agent is refused as unknown, earlier.
        message = (
            _on_another_board(world, outsider, board_id)
            if kind == "workspace_token"
            else UNKNOWN_AS_AGENT.format(agent_id=outsider)
        )
        assert result == {"content": [{"type": "text", "text": message}], "isError": True}
        assert _snapshot() == before

    @pytest.mark.parametrize("tool", WORKSPACE_WRITES)
    def test_a_workspace_write_accepts_an_agent_of_any_board(
        self, client: Client, world: World, tool: str
    ) -> None:
        _, outsider = _outsider(world)
        arguments, _ = BUILDERS[tool](world, outsider)

        _ok(client, _workspace_token(world), tool, {**arguments, "as_agent": outsider})

    def test_create_agent_may_create_on_another_board(self, client: Client, world: World) -> None:
        # A new board has no agent yet: its first one is created by an agent
        # of another board, which may then act as the new one.
        _, outsider = _outsider(world)

        created = _ok(
            client,
            _workspace_token(world),
            "create_agent",
            {
                "name": "First",
                "color": "olive",
                "board_id": world.board_id,
                "event_id": "a-1",
                "as_agent": outsider,
            },
        )

        assert created["agent"]["board"]["id"] == world.board_id

    def test_the_playbook_of_another_board_is_refused(self, client: Client, world: World) -> None:
        board_id, _ = _outsider(world)
        before = _snapshot()

        result = _call(
            client,
            _workspace_token(world),
            "update_playbook",
            {"board_id": board_id, "content": "Rules", "event_id": "p-1", "as_agent": world.a},
        )

        assert result["isError"] is True
        assert result["content"][0]["text"].startswith(f"as_agent {world.a} belongs to board ")
        assert _snapshot() == before

    def test_the_playbook_of_its_own_board_is_written(self, client: Client, world: World) -> None:
        board_id, outsider = _outsider(world)

        written = _ok(
            client,
            _workspace_token(world),
            "update_playbook",
            {"board_id": board_id, "content": "Rules", "event_id": "p-1", "as_agent": outsider},
        )

        assert (written["board"]["id"], written["version"]) == (board_id, 1)

    def test_the_role_of_an_agent_of_another_board_is_refused(
        self, client: Client, world: World
    ) -> None:
        # The role belongs to its agent's board: here board 2's agent, edited
        # as a board-1 agent.
        _, outsider = _outsider(world)
        before = _snapshot()

        result = _call(
            client,
            _workspace_token(world),
            "update_agent_role",
            {"agent_id": outsider, "content": "Role", "event_id": "r-1", "as_agent": world.a},
        )

        assert result["isError"] is True
        assert result["content"][0]["text"].startswith(f"as_agent {world.a} belongs to board ")
        assert _snapshot() == before

    def test_replay_after_a_refusal_is_still_refused_and_claims_nothing(
        self, client: Client, world: World
    ) -> None:
        # The check runs inside the use case's transaction, after the event
        # claim: the refusal rolls the claim back, so the key stays unused.
        board_id, outsider = _outsider(world)
        arguments = {
            "task_id": world.task_id,
            "text": "Hi",
            "event_id": "c-1",
            "as_agent": outsider,
        }
        before = _snapshot()

        results = [_call(client, _workspace_token(world), "add_comment", arguments) for _ in "12"]

        message = _on_another_board(world, outsider, board_id)
        assert results == [{"content": [{"type": "text", "text": message}], "isError": True}] * 2
        assert _snapshot() == before


# --- K157.4: no write lands on an archived board ------------------------------
# The refusal sits next to the board check above (check_acting_board), so
# every board write gets it without a line in its tool. Reads still answer.

ARCHIVED = "This board is archived. Unarchive it first."


@pytest.mark.integration
@pytest.mark.django_db
class TestArchivedBoard:
    @pytest.mark.parametrize("tool", BOARD_WRITES)
    def test_every_board_write_is_refused_and_changes_nothing(
        self, client: Client, world: World, tool: str
    ) -> None:
        # Prepared while the board is active, as a person would have left it.
        arguments = _board_write(world, tool, world.a)
        archive_board(world.board_id)
        before = _snapshot()

        result = _call(client, _workspace_token(world), tool, {**arguments, "as_agent": world.a})

        assert result == {"content": [{"type": "text", "text": ARCHIVED}], "isError": True}
        assert _snapshot() == before

    def test_the_refusal_leaves_the_event_id_unused(self, client: Client, world: World) -> None:
        # The check runs after the event claim, inside the transaction: the
        # refusal rolls the claim back, so the same call works once unarchived.
        arguments = {"task_id": world.task_id, "text": "Hi", "event_id": "c-1", "as_agent": world.a}
        archive_board(world.board_id)

        refused = _call(client, _workspace_token(world), "add_comment", arguments)
        unarchive_board(world.board_id)
        _ok(client, _workspace_token(world), "add_comment", arguments)

        assert refused == {"content": [{"type": "text", "text": ARCHIVED}], "isError": True}
        assert [e[0] for e in timeline(world.task_id)] == ["created", "comment"]

    def test_reads_still_answer(self, client: Client, world: World) -> None:
        archive_board(world.board_id)
        token = _workspace_token(world)

        board = _ok(client, token, "get_board", {"board_id": world.board_id})
        listed = _ok(client, token, "list_tasks", {"board_id": world.board_id})

        assert board["board"]["id"] == world.board_id
        assert [task["id"] for task in listed["tasks"]] == [world.task_id]


@pytest.mark.integration
@pytest.mark.django_db
class TestEventIdSpentOnAnotherAction:
    """K431: an event_id replays only the action that spent it. Sent to
    another write, it used to answer with that one's stored result: a
    KeyError (an HTTP 500 the agent retried forever) or the wrong answer
    with the change silently skipped."""

    @pytest.mark.parametrize("tool", EVENT_WRITES)
    def test_replay_from_another_action_is_a_tool_error_and_changes_nothing(
        self, client: Client, world: World, tool: str
    ) -> None:
        token = _workspace_token(world)
        arguments, _ = BUILDERS[tool](world, world.a)
        event_id = arguments["event_id"]
        spender = "update_board" if tool == "add_comment" else "add_comment"
        spent, _ = BUILDERS[spender](world, world.a)
        _ok(client, token, spender, {**spent, "event_id": event_id, "as_agent": world.a})
        before = _snapshot()

        result = _call(client, token, tool, {**arguments, "as_agent": world.a})

        message = str(EventIdUsedByAnotherAction(event_id, spender))
        assert result == {"content": [{"type": "text", "text": message}], "isError": True}
        assert _snapshot() == before

    def test_replay_of_the_same_action_still_answers_the_first_result(
        self, client: Client, world: World
    ) -> None:
        token = _workspace_token(world)
        arguments = {"task_id": world.task_id, "text": "Hi", "event_id": "c-1", "as_agent": world.a}

        first = _ok(client, token, "add_comment", arguments)
        second = _ok(client, token, "add_comment", arguments)

        assert second == first
        assert [e[0] for e in timeline(world.task_id)] == ["created", "comment"]
