import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.links import card_path
from apps.dispatches.usecases import list_deliveries
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.schema import InvalidArguments, validate_arguments
from apps.mcp.tools import get_task, list_activity
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.registry import TOOLS
from apps.tasks._attachment_helpers import attach
from apps.tasks._stalled_helpers import newest_entry_at, status_changed_at
from apps.tasks._subtask_helpers import a_family
from apps.tasks.domain.statuses import AgentStatus
from apps.tasks.factories import TaskFactory
from apps.tasks.usecases import (
    add_comment,
    assign_task,
    request_approval,
    set_agent_status,
    set_task_dependencies,
)
from apps.workspaces.factories import WorkspaceFactory, a_person
from core.canonical import public_url


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTask:
    def test_returns_the_task_in_full(self) -> None:
        task = TaskFactory.create(
            title="Call Acme", description="Before noon", position=0, column__name="Lead"
        )
        workspace_id = task.column.board.workspace_id
        board = task.column.board
        agent = AgentFactory.create(
            workspace_id=workspace_id, name="SDR", webhook_url="https://sdr.example/h"
        )
        assign_task.execute(workspace_id, task.pk, Actor.agent(agent.pk), actor=a_person())
        set_agent_status.execute(Actor.agent(agent.pk), task.pk, AgentStatus.WORKING)
        request = request_approval.execute(
            Actor.agent(agent.pk), workspace_id, task.pk, "Send the quote?", "Send", "e-1"
        )

        result = get_task.TOOL.handler(FakeAgent(workspace_id=workspace_id), {"task_id": task.pk})

        # Assigning the agent dispatched task.assigned to it (#27).
        deliveries = result["task"].pop("deliveries")
        assert [(d["agent"]["name"], d["event"]) for d in deliveries] == [("SDR", "task.assigned")]
        activity = result["task"].pop("activity")
        assert [(e["kind"], e["actor"]["name"], e["text"]) for e in activity] == [
            ("assigned", activity[0]["actor"]["name"], ""),
            ("status_changed", "SDR", ""),
            ("approval_requested", "SDR", "Send the quote?"),
        ]
        since = status_changed_at(task.pk, agent.pk)
        assert since is not None
        assert result == {
            "task": {
                "id": task.pk,
                "key": task.key,
                "title": "Call Acme",
                "description": "Before noon",
                "board_id": task.column.board_id,
                "column_id": task.column_id,
                "column": {"id": task.column_id, "name": "Lead"},
                "position": 0,
                "archived": False,
                "tags": [],
                "parent": None,
                "subtasks": [],
                "progress": None,
                "depends_on": [],
                "blocks": [],
                "blocked": False,
                "last_activity_at": newest_entry_at(task.pk).isoformat(),
                "stalled": False,
                "assignees": [
                    {
                        "kind": "agent",
                        "id": agent.pk,
                        "name": "SDR",
                        "status": "working",
                        "status_since": since.isoformat(),
                        "archived": False,
                        "via": None,
                    }
                ],
                "approval_request": {
                    "id": request.pk,
                    "question": "Send the quote?",
                    "action_label": "Send",
                    "agent": {"id": agent.pk, "name": "SDR"},
                    "to": None,
                },
                "attachments": [],
                "fields": {},
                "url": public_url(card_path(board.id, board.name, task.pk, task.key, "Call Acme")),
            }
        }

    def test_includes_the_newest_webhook_delivery_of_each_agent(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        coder = AgentFactory.create(
            workspace_id=workspace_id, name="Coder", webhook_url="https://coder.example/h"
        )
        assign_task.execute(workspace_id, task.pk, Actor.agent(coder.pk), actor=a_person())

        result = get_task.TOOL.handler(FakeAgent(workspace_id=workspace_id), {"task_id": task.pk})

        [delivery] = result["task"]["deliveries"]
        [summary] = list_deliveries.execute(coder.pk, task_id=task.pk)
        assert delivery == {
            "agent": {"id": coder.pk, "name": "Coder"},
            "dispatch_id": summary.dispatch_id,
            "event": "task.assigned",
            "task_id": task.pk,
            "status": "pending",
            "attempts": 0,
            "last_status_code": None,
            "last_error": "",
            "created_at": summary.created_at.isoformat(),
            "next_attempt_at": None,
            "delivered_at": None,
        }

    def test_a_task_nobody_works_on_has_no_assignees_request_nor_deliveries(self) -> None:
        task = TaskFactory.create()
        agent = FakeAgent(workspace_id=task.column.board.workspace_id)

        result = get_task.TOOL.handler(agent, {"task_id": task.pk})

        found = result["task"]
        assert (found["assignees"], found["approval_request"], found["deliveries"]) == (
            [],
            None,
            [],
        )

    def test_embeds_only_the_newest_activity(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        person = a_person()
        for number in range(get_task.RECENT_ACTIVITY + 1):
            add_comment.execute(workspace_id, task.pk, f"Note {number}", actor=person)

        result = get_task.TOOL.handler(FakeAgent(workspace_id=workspace_id), {"task_id": task.pk})

        texts = [entry["text"] for entry in result["task"]["activity"]]
        assert len(texts) == get_task.RECENT_ACTIVITY == 20
        assert (texts[0], texts[-1]) == ("Note 1", "Note 20")

    def test_cuts_a_long_timeline_text_to_280_and_list_activity_keeps_it_whole(self) -> None:
        # K203.5: a card with long comments no longer floods the agent.
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        person = a_person()
        long_text = "a" * 280 + "b"
        add_comment.execute(workspace_id, task.pk, long_text, actor=person)
        add_comment.execute(workspace_id, task.pk, "Short", actor=person)
        scope = FakeAgent(workspace_id=workspace_id)

        embedded = get_task.TOOL.handler(scope, {"task_id": task.pk})["task"]["activity"]
        full = list_activity.TOOL.handler(scope, {"task_id": task.pk})["activity"]

        assert [(e["text"], e.get("text_truncated")) for e in embedded[-2:]] == [
            ("a" * 280, True),
            ("Short", None),
        ]
        assert [e["text"] for e in full[-2:]] == [long_text, "Short"]

    def test_get_task_and_list_activity_name_each_mention_as_it_is_now(self) -> None:
        # K115: agents read who a comment mentioned without another lookup.
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        coder = AgentFactory.create(board=task.column.board, name="Coder")
        add_comment.execute(
            workspace_id, task.pk, f"cc @[Coder](agent:{coder.pk})", actor=a_person()
        )
        coder.name = "Builder"
        coder.save()
        scope = FakeAgent(workspace_id=workspace_id)

        embedded = get_task.TOOL.handler(scope, {"task_id": task.pk})["task"]["activity"]
        full = list_activity.TOOL.handler(scope, {"task_id": task.pk})["activity"]

        named = {"mentions": [{"kind": "agent", "id": coder.pk, "name": "Builder"}]}
        assert (embedded[-1]["payload"], full[-1]["payload"]) == (named, named)

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        task = TaskFactory.create()
        agent = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=r"^Task not found\.$"):
            get_task.TOOL.handler(agent, {"task_id": task.pk})

    def test_is_registered(self) -> None:
        assert TOOLS["get_task"] is get_task.TOOL


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTaskByKey:
    """K68: `key` + `board_id` instead of `task_id`."""

    def test_finds_the_task_of_that_board_with_that_key(self) -> None:
        task = TaskFactory.create(key="K68")
        TaskFactory.create(key="K68")  # another board's K68
        agent = FakeAgent(workspace_id=task.board.workspace_id)

        by_key = get_task.TOOL.handler(agent, {"key": "K68", "board_id": task.board_id})

        assert by_key == get_task.TOOL.handler(agent, {"task_id": task.pk})
        assert (by_key["task"]["id"], by_key["task"]["key"]) == (task.pk, "K68")

    def test_a_missing_key_names_the_key_and_the_board(self) -> None:
        task = TaskFactory.create(key="K1", column__board__name="Kanban IA")
        agent = FakeAgent(workspace_id=task.board.workspace_id)

        with pytest.raises(ToolError, match=r'^Task K999 not found on board "Kanban IA"\.$'):
            get_task.TOOL.handler(agent, {"key": "K999", "board_id": task.board_id})

    def test_a_board_of_another_workspace_is_not_found(self) -> None:
        task = TaskFactory.create(key="K1")
        agent = FakeAgent(workspace_id=WorkspaceFactory.create().id)

        with pytest.raises(ToolError, match=rf"^Board {task.board_id} not found in this workspace"):
            get_task.TOOL.handler(agent, {"key": "K1", "board_id": task.board_id})

    @pytest.mark.parametrize(
        "arguments",
        [{}, {"key": "K1"}, {"board_id": 1}, {"task_id": 1, "key": "K1", "board_id": 1}],
    )
    def test_takes_a_task_id_or_a_key_with_its_board(self, arguments: dict[str, object]) -> None:
        with pytest.raises(ToolError, match=r"^Give task_id, or key and board_id\.$"):
            get_task.TOOL.handler(FakeAgent(workspace_id=1), arguments)


@pytest.mark.unit
class TestGetTaskSchema:
    def test_a_key_is_a_string(self) -> None:
        with pytest.raises(InvalidArguments):
            validate_arguments(get_task.TOOL.input_schema, {"key": 68, "board_id": 1})


@pytest.mark.integration
@pytest.mark.django_db
class TestSubtasks:
    def test_a_parent_returns_its_subtasks_and_progress(self) -> None:
        family = a_family()
        shipped = family.subtask("K54.1", family.done)
        waiting = family.subtask("K54.2", family.doing)
        dropped = family.subtask("K54.3", family.todo, archived=True)
        family.wait_on(waiting)

        result = get_task.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id), {"task_id": family.parent.pk}
        )

        task = result["task"]
        assert task["parent"] is None
        assert task["subtasks"] == [
            {
                "id": shipped.pk,
                "key": "K54.1",
                "title": "K54.1",
                "column": {"id": family.done.pk, "name": "Pronto"},
                "archived": False,
                "waiting": False,
                "done": True,
            },
            {
                "id": waiting.pk,
                "key": "K54.2",
                "title": "K54.2",
                "column": {"id": family.doing.pk, "name": "Doing"},
                "archived": False,
                "waiting": True,
                "done": False,
            },
            {
                "id": dropped.pk,
                "key": "K54.3",
                "title": "K54.3",
                "column": {"id": family.todo.pk, "name": "To do"},
                "archived": True,
                "waiting": False,
                "done": False,
            },
        ]
        assert task["progress"] == {"done": 1, "total": 2, "waiting": 1}

    def test_a_subtask_returns_its_parent(self) -> None:
        family = a_family()
        child = family.subtask("K54.1", family.doing)

        result = get_task.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id), {"task_id": child.pk}
        )

        assert result["task"]["parent"] == {
            "id": family.parent.pk,
            "key": "K54",
            "title": "K54",
            "column": {"id": family.todo.pk, "name": "To do"},
        }
        assert (result["task"]["subtasks"], result["task"]["progress"]) == ([], None)

    def test_returns_what_it_depends_on_what_it_blocks_and_blocked(self) -> None:
        family = a_family()
        task = TaskFactory.create(title="Ship", key="K231", column=family.todo)
        building = TaskFactory.create(title="Build", key="K230", column=family.doing)
        tested = TaskFactory.create(title="Test", key="K232", column=family.done)
        later = TaskFactory.create(key="K233", column=family.todo)
        set_task_dependencies.execute(
            family.workspace_id, task.pk, [building.pk, tested.pk], actor=a_person()
        )
        set_task_dependencies.execute(family.workspace_id, later.pk, [task.pk], actor=a_person())

        result = get_task.TOOL.handler(
            FakeAgent(workspace_id=family.workspace_id), {"task_id": task.pk}
        )

        found = result["task"]
        assert found["depends_on"] == [
            {
                "id": building.pk,
                "key": "K230",
                "title": "Build",
                "column": {"id": family.doing.pk, "name": "Doing"},
                "done": False,
            },
            {
                "id": tested.pk,
                "key": "K232",
                "title": "Test",
                "column": {"id": family.done.pk, "name": "Pronto"},
                "done": True,
            },
        ]
        assert (found["blocks"], found["blocked"]) == (["K233"], True)


@pytest.mark.integration
@pytest.mark.django_db
class TestGetTaskAttachments:
    def test_lists_the_tasks_attachments_without_their_bytes(self) -> None:
        task = TaskFactory.create()
        workspace_id = task.column.board.workspace_id
        stored = attach(task, "build.log", b"ok\n")

        result = get_task.TOOL.handler(FakeAgent(workspace_id=workspace_id), {"task_id": task.pk})

        [attachment] = result["task"]["attachments"]
        assert (attachment["id"], attachment["url"], attachment["markdown"]) == (
            str(stored.id),
            f"/files/{stored.id}/build.log",
            f"[build.log](/files/{stored.id}/build.log)",
        )
        assert "content_base64" not in attachment
