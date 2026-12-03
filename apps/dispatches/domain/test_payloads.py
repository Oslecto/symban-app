import json
from dataclasses import replace

import pytest

from apps.dispatches.domain.events import DispatchEvent, SubjectKind
from apps.dispatches.domain.payloads import (
    AgentRef,
    AssigneeRef,
    BoardRef,
    Change,
    McpHint,
    Subject,
    TaskSnapshot,
    WorkspaceDispatch,
    WorkspaceRef,
    build_payload,
    build_workspace_payload,
    build_workspace_test_payload,
    encode,
)

AGENT = AgentRef(id=3, name="Code Agent")
TASK = TaskSnapshot(
    id=7,
    title="Write tests",
    description="All of them",
    column_id=2,
    column_name="Doing",
    position=0,
    url="https://symban.app/b/1-launch/t/7-l1-write-tests/",
)
BOARD = BoardRef(id=1, name="Launch", url="https://symban.app/b/1-launch/")


@pytest.mark.unit
class TestBuildPayload:
    def test_a_task_dispatch_carries_the_snapshot_and_the_mcp_hint(self) -> None:
        payload = build_payload(
            DispatchEvent.TASK_ASSIGNED, "d-1", "2026-11-04T10:00:00+00:00", AGENT, TASK, BOARD
        )

        assert payload == {
            "event": "task.assigned",
            "dispatch_id": "d-1",
            "created_at": "2026-11-04T10:00:00+00:00",
            "agent": {"id": 3, "name": "Code Agent"},
            "board": {"id": 1, "name": "Launch", "url": "https://symban.app/b/1-launch/"},
            "task": {
                "id": 7,
                "title": "Write tests",
                "description": "All of them",
                "column": {"id": 2, "name": "Doing"},
                "position": 0,
                "url": "https://symban.app/b/1-launch/t/7-l1-write-tests/",
            },
            "activity": None,
            "mcp": {"tool": "get_task", "arguments": {"task_id": 7}},
        }

    def test_carries_the_timeline_entry_that_caused_it(self) -> None:
        entry = {"id": 5, "kind": "assigned", "text": ""}

        payload = build_payload(
            DispatchEvent.TASK_ASSIGNED, "d-1", "t", AGENT, TASK, BOARD, activity=entry
        )

        assert payload["activity"] == entry

    def test_a_test_dispatch_has_no_task_board_or_hint(self) -> None:
        payload = build_payload(DispatchEvent.TEST, "d-2", "t", AGENT, None, None)

        assert (payload["event"], payload["task"], payload["board"], payload["mcp"]) == (
            "test",
            None,
            None,
            None,
        )

    def test_an_explicit_hint_replaces_get_task(self) -> None:
        hint = McpHint(tool="get_approval_request", arguments={"request_id": 9})

        payload = build_payload(
            DispatchEvent.APPROVAL_ANSWERED, "d-3", "t", AGENT, TASK, BOARD, hint=hint
        )

        assert payload["event"] == "approval.answered"
        assert payload["mcp"] == {"tool": "get_approval_request", "arguments": {"request_id": 9}}


@pytest.mark.unit
class TestEncode:
    def test_is_compact_sorted_utf8_json(self) -> None:
        body = encode({"b": "ação", "a": 1})

        assert body == '{"a":1,"b":"ação"}'.encode()
        assert json.loads(body) == {"a": 1, "b": "ação"}


MANAGER = AgentRef(id=9, name="Manager")
WORKSPACE = WorkspaceRef(id=4, name="Acme")
ACTOR = {"kind": "person", "id": 2, "name": "Ana"}
ENTRY = {"id": 41, "kind": "assigned", "actor": ACTOR, "text": "", "payload": {}}


DISPATCH = WorkspaceDispatch(
    event=DispatchEvent.TASK_ASSIGNED,
    event_id="e-41",
    dispatch_id="d-1",
    created_at="2026-11-06T10:00:00+00:00",
    workspace=WORKSPACE,
    recipient=MANAGER,
    task=TASK,
    board=BOARD,
    assignees=(
        AssigneeRef(kind="agent", id=3, name="Code Agent", status="none"),
        AssigneeRef(kind="person", id=2, name="Ana", status=None),
    ),
    target_agents=(AGENT,),
    activity=ENTRY,
)


@pytest.mark.unit
class TestBuildWorkspacePayload:
    def test_carries_the_whole_event_for_the_manager(self) -> None:
        payload = build_workspace_payload(DISPATCH)

        assert payload == {
            "version": 2,
            "event": "task.assigned",
            "event_id": "e-41",
            "dispatch_id": "d-1",
            "created_at": "2026-11-06T10:00:00+00:00",
            "workspace": {"id": 4, "name": "Acme"},
            "recipient": {"id": 9, "name": "Manager"},
            "actor": ACTOR,
            "board": {"id": 1, "name": "Launch", "url": "https://symban.app/b/1-launch/"},
            "task": {
                "id": 7,
                "title": "Write tests",
                "description": "All of them",
                "column": {"id": 2, "name": "Doing"},
                "position": 0,
                "url": "https://symban.app/b/1-launch/t/7-l1-write-tests/",
            },
            "assignees": [
                {"kind": "agent", "id": 3, "name": "Code Agent", "status": "none"},
                {"kind": "person", "id": 2, "name": "Ana", "status": None},
            ],
            "target_agents": [{"id": 3, "name": "Code Agent"}],
            "activity": ENTRY,
            "change": None,
            "mcp": {"tool": "get_task", "arguments": {"task_id": 7}},
        }

    def test_an_explicit_hint_replaces_get_task(self) -> None:
        hint = McpHint(tool="get_approval_request", arguments={"request_id": 9})

        payload = build_workspace_payload(replace(DISPATCH, hint=hint))

        assert payload["mcp"] == {"tool": "get_approval_request", "arguments": {"request_id": 9}}

    def test_no_target_agent_is_an_empty_list(self) -> None:
        payload = build_workspace_payload(replace(DISPATCH, target_agents=()))

        assert payload["target_agents"] == []

    def test_the_direct_payload_stays_version_1_without_a_version_key(self) -> None:
        assert "version" not in build_payload(
            DispatchEvent.TASK_ASSIGNED, "d-1", "t", AGENT, TASK, BOARD
        )


@pytest.mark.unit
class TestBuildWorkspaceTestPayload:
    def test_is_version_2_with_nothing_to_route(self) -> None:
        payload = build_workspace_test_payload(
            "e-test",
            "d-2",
            "2026-11-06T10:00:00+00:00",
            WorkspaceRef(id=4, name="Acme"),
            AgentRef(id=9, name="Manager"),
        )

        assert payload == {
            "version": 2,
            "event": "test",
            "event_id": "e-test",
            "dispatch_id": "d-2",
            "created_at": "2026-11-06T10:00:00+00:00",
            "workspace": {"id": 4, "name": "Acme"},
            "recipient": {"id": 9, "name": "Manager"},
            "actor": None,
            "board": None,
            "task": None,
            "assignees": [],
            "target_agents": [],
            "activity": None,
            "change": None,
            "mcp": None,
        }

    def test_has_the_same_keys_as_any_version_2_body(self) -> None:
        test = build_workspace_test_payload("e", "d", "t", DISPATCH.workspace, DISPATCH.recipient)

        assert test.keys() == build_workspace_payload(DISPATCH).keys()


RENAME = Change(
    subject=Subject(kind=SubjectKind.BOARD, id=1, name="Launch v2"),
    revision=3,
    actor=ACTOR,
    details={"from": "Launch", "to": "Launch v2"},
)
CHANGE = replace(
    DISPATCH,
    event=DispatchEvent.BOARD_RENAMED,
    task=None,
    assignees=(),
    target_agents=(),
    activity=None,
    change=RENAME,
    hint=McpHint(tool="get_board", arguments={"board_id": 1}),
)


@pytest.mark.unit
class TestBuildWorkspacePayloadOfAChange:
    def test_carries_the_change_and_its_actor_with_no_task(self) -> None:
        payload = build_workspace_payload(CHANGE)

        assert {k: payload[k] for k in ("actor", "board", "task", "assignees", "activity")} == {
            "actor": ACTOR,
            "board": {"id": 1, "name": "Launch", "url": "https://symban.app/b/1-launch/"},
            "task": None,
            "assignees": [],
            "activity": None,
        }
        assert payload["change"] == {
            "subject": {"kind": "board", "id": 1, "name": "Launch v2"},
            "revision": 3,
            "details": {"from": "Launch", "to": "Launch v2"},
        }
        assert payload["mcp"] == {"tool": "get_board", "arguments": {"board_id": 1}}
        assert payload["version"] == 2

    def test_without_a_board_hint_or_actor_they_are_null(self) -> None:
        change = replace(RENAME, actor=None, details={})

        payload = build_workspace_payload(replace(CHANGE, board=None, hint=None, change=change))

        assert (payload["board"], payload["mcp"], payload["actor"]) == (None, None, None)

    def test_names_the_credential_of_a_change_with_no_actor(self) -> None:
        # K65.2: a workspace token's create_board/create_agent without as_agent.
        credential = {"kind": "workspace_token", "id": 5}
        change = replace(RENAME, actor=None, credential=credential)

        payload = build_workspace_payload(replace(CHANGE, change=change))

        assert payload["actor"] is None
        assert payload["change"]["credential"] == {"kind": "workspace_token", "id": 5}

    def test_a_change_without_a_credential_has_no_credential_key(self) -> None:
        assert "credential" not in build_workspace_payload(CHANGE)["change"]

    def test_has_the_same_keys_as_a_task_event(self) -> None:
        assert build_workspace_payload(CHANGE).keys() == build_workspace_payload(DISPATCH).keys()

    @pytest.mark.parametrize("change", [None, RENAME])
    def test_needs_exactly_one_of_activity_or_change(self, change: Change | None) -> None:
        activity = None if change is None else ENTRY
        with pytest.raises(ValueError, match="either an activity or a change"):
            replace(CHANGE, activity=activity, change=change)
