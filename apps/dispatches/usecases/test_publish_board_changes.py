"""Board and column changes published to the workspace webhook (K31.5.2),
through the use cases the UI and the MCP tools share. They have no
timeline entry yet (#100): the payload carries a `change` instead, keyed
by the subject's revision."""

from collections.abc import Callable
from typing import Any

import pytest
from django.conf import settings
from django.db import transaction
from django_q.models import OrmQ
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.events import workspace_token_event
from apps.agents.usecases import issue_workspace_token
from apps.boards._archive_helpers import archive_board
from apps.boards.domain.card_fields import FieldInput
from apps.boards.domain.entities import BoardData
from apps.boards.domain.links import board_path
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.usecases import (
    add_column,
    create_board,
    list_boards,
    remove_column,
    rename_column,
    reorder_columns,
    set_board_fields,
    set_column_trigger,
    update_board,
)
from apps.dispatches._routing_helpers import Workspace
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.dispatches.domain.payloads import Subject
from apps.dispatches.usecases import publish_change
from apps.integrations.factories import IntegrationFactory
from apps.mcp._mcp_helpers import FakeAgent
from apps.mcp.tools.update_board import TOOL as UPDATE_BOARD


@pytest.fixture
def ws() -> Workspace:
    workspace = Workspace()
    workspace.turn(on=True)
    return workspace


def _board_id(ws: Workspace) -> int:
    return ws.task.column.board_id


def _column_ids(ws: Workspace) -> list[int]:
    return [ws.task.column_id, ColumnFactory.create(board_id=_board_id(ws), name="Done").pk]


def _create_board(ws: Workspace, actor: Actor) -> None:
    create_board.execute(ws.id, BoardData(name="Roadmap", template="activities"), actor=actor)


def _rename_board(ws: Workspace, actor: Actor) -> None:
    update_board.execute(ws.id, _board_id(ws), "Launch v2", actor=actor)


def _archive_board(ws: Workspace, actor: Actor) -> None:
    BoardFactory.create(workspace_id=ws.id)
    update_board.execute(ws.id, _board_id(ws), archived=True, actor=actor)


def _unarchive_board(ws: Workspace, actor: Actor) -> None:
    archive_board(_board_id(ws))
    update_board.execute(ws.id, _board_id(ws), archived=False, actor=actor)


def _rotate_watch_url(ws: Workspace, actor: Actor) -> None:
    update_board.execute(ws.id, _board_id(ws), rotate_watch_url=True, actor=actor)


def _set_fields(ws: Workspace, actor: Actor) -> None:
    fields = [FieldInput(name="Deadline", type="date")]
    set_board_fields.execute(ws.id, _board_id(ws), fields, actor=actor)


def _add_column(ws: Workspace, actor: Actor) -> None:
    add_column.execute(ws.id, _board_id(ws), "QA", actor=actor)


def _rename_column(ws: Workspace, actor: Actor) -> None:
    rename_column.execute(ws.id, ws.task.column_id, "Doing", actor=actor)


def _reorder(ws: Workspace, actor: Actor) -> None:
    first, second = _column_ids(ws)
    reorder_columns.execute(ws.id, _board_id(ws), [second, first], actor=actor)


def _remove_column(ws: Workspace, actor: Actor) -> None:
    empty = ColumnFactory.create(board_id=_board_id(ws), name="Spare")
    remove_column.execute(ws.id, empty.pk, actor=actor)


def _trigger(ws: Workspace, actor: Actor) -> None:
    set_column_trigger.execute(ws.id, ws.task.column_id, is_trigger=True, actor=actor)


Action = Callable[[Workspace, Actor], None]

# (action, event, subject kind)
CASES: list[tuple[Action, str, str]] = [
    (_create_board, "board.created", "board"),
    (_rename_board, "board.renamed", "board"),
    (_archive_board, "board.archived", "board"),
    (_unarchive_board, "board.unarchived", "board"),
    (_reorder, "board.columns_reordered", "board"),
    (_set_fields, "board.fields_changed", "board"),
    (_rotate_watch_url, "board.watch_url_rotated", "board"),
    (_add_column, "column.added", "column"),
    (_rename_column, "column.renamed", "column"),
    (_remove_column, "column.removed", "column"),
    (_trigger, "column.trigger_changed", "column"),
]
IDS = [case[1] for case in CASES]


def _the_change(ws: Workspace) -> dict[str, Any]:
    [row] = ws.rows()
    payload: dict[str, Any] = row.payload
    return payload


@pytest.mark.integration
@pytest.mark.django_db
class TestOn:
    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_one_version_2_change_to_the_manager(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        action(ws, ws.person)

        [row] = ws.rows()
        payload = row.payload
        assert (row.event, row.subscription_id, row.agent_id, row.task_id) == (
            event,
            ws.subscription.pk,
            ws.manager.id,
            None,
        )
        assert (payload["version"], payload["event"], payload["task"]) == (2, event, None)
        assert (payload["activity"], payload["assignees"]) == (None, [])
        change = payload["change"]
        assert change["subject"]["kind"] == kind
        assert payload["actor"]["kind"] == "person"
        assert payload["actor"]["id"] == ws.person.id
        expected_id = change_event_id(
            DispatchEvent(event), SubjectKind(kind), change["subject"]["id"], change["revision"]
        )
        assert payload["event_id"] == row.event_id == expected_id

    def test_a_new_board_names_its_columns_and_hints_get_board(self, ws: Workspace) -> None:
        _create_board(ws, ws.person)

        payload = _the_change(ws)
        board = payload["board"]
        assert payload["change"]["subject"] == {
            "kind": "board",
            "id": board["id"],
            "name": "Roadmap",
        }
        assert payload["change"]["revision"] == 0
        details = payload["change"]["details"]
        assert details["template"] == "activities"
        assert [c["name"] for c in details["columns"]] == ["To do", "Doing", "Done"]
        assert payload["mcp"] == {"tool": "get_board", "arguments": {"board_id": board["id"]}}

    def test_a_rename_says_from_and_to(self, ws: Workspace) -> None:
        old = ws.task.column.board.name

        _rename_board(ws, ws.person)

        change = _the_change(ws)["change"]
        assert change["details"] == {"from": old, "to": "Launch v2"}
        assert change["revision"] == 1

    @pytest.mark.parametrize("action", [_archive_board, _unarchive_board])
    def test_an_archive_or_unarchive_names_the_board_and_hints_get_board(
        self, ws: Workspace, action: Action
    ) -> None:
        board_id = _board_id(ws)

        action(ws, ws.person)

        payload = _the_change(ws)
        assert payload["change"]["subject"] == {
            "kind": "board",
            "id": board_id,
            "name": ws.task.column.board.name,
        }
        assert payload["change"]["details"] == {}
        assert payload["mcp"] == {"tool": "get_board", "arguments": {"board_id": board_id}}

    def test_idempotent_archive_twice_publishes_one_event(self, ws: Workspace) -> None:
        _archive_board(ws, ws.person)

        update_board.execute(ws.id, _board_id(ws), archived=True, actor=ws.person)

        assert [row.event for row in ws.rows()] == ["board.archived"]

    def test_a_rotation_tells_no_key_and_hints_get_board_version(self, ws: Workspace) -> None:
        board_id = _board_id(ws)

        _rotate_watch_url(ws, ws.person)

        payload = _the_change(ws)
        assert payload["change"]["details"] == {}
        assert payload["mcp"] == {"tool": "get_board_version", "arguments": {"board_id": board_id}}

    def test_a_column_change_names_its_board(self, ws: Workspace) -> None:
        _rename_column(ws, ws.person)

        payload = _the_change(ws)
        board = ws.task.column.board
        assert payload["board"] == {
            "id": board.id,
            "name": board.name,
            "url": f"{settings.PUBLIC_BASE_URL}{board_path(board.id, board.name)}",
        }
        assert payload["change"]["details"] == {"from": "To do", "to": "Doing"}

    def test_a_reorder_names_the_new_order(self, ws: Workspace) -> None:
        first, second = _column_ids(ws)

        reorder_columns.execute(ws.id, _board_id(ws), [second, first], actor=ws.person)

        assert _the_change(ws)["change"]["details"] == {"column_ids": [second, first]}

    def test_a_removed_column_names_where_its_tasks_went(self, ws: Workspace) -> None:
        target = ColumnFactory.create(board_id=_board_id(ws), name="Later")

        remove_column.execute(ws.id, ws.task.column_id, target.pk, actor=ws.person)

        change = _the_change(ws)["change"]
        assert change["subject"] == {"kind": "column", "id": ws.task.column_id, "name": "To do"}
        assert change["details"] == {"target_column_id": target.pk, "moved_task_ids": [ws.task.id]}

    def test_a_trigger_change_says_the_new_value(self, ws: Workspace) -> None:
        _trigger(ws, ws.person)

        assert _the_change(ws)["change"]["details"] == {"is_trigger": True}

    def test_changing_back_is_a_new_event(self, ws: Workspace) -> None:
        old = ws.task.column.board.name

        _rename_board(ws, ws.person)
        update_board.execute(ws.id, _board_id(ws), old, actor=ws.person)
        _rename_board(ws, ws.person)

        rows = ws.rows()
        assert [r.payload["change"]["revision"] for r in rows] == [1, 2, 3]
        assert len({r.event_id for r in rows}) == 3

    def test_the_mcp_tool_publishes_as_the_calling_agent(self, ws: Workspace) -> None:
        caller = FakeAgent(id=ws.worker.id, name=ws.worker.name, workspace_id=ws.id)

        UPDATE_BOARD.handler(
            caller, {"board_id": _board_id(ws), "name": "Launch v2", "event_id": "e-1"}
        )

        assert _the_change(ws)["actor"] == {
            "kind": "agent",
            "id": ws.worker.id,
            "name": ws.worker.name,
        }

    def test_an_integration_is_published_as_itself(self, ws: Workspace) -> None:
        # K134.2 review: actor_json named any non-agent as a person, so an
        # integration's id would have been published as some user's name.
        integration = IntegrationFactory.create(column=ws.task.column, name="Sentry")

        update_board.execute(
            ws.id, _board_id(ws), "Launch v2", actor=Actor.integration(integration.pk)
        )

        assert _the_change(ws)["actor"] == {
            "kind": "integration",
            "id": integration.pk,
            "name": "Sentry",
        }

    def test_an_unknown_actor_is_published_as_null(self, ws: Workspace) -> None:
        update_board.execute(ws.id, _board_id(ws), "Launch v2")

        assert _the_change(ws)["actor"] is None

    def test_a_person_that_no_longer_exists_is_published_as_null(self, ws: Workspace) -> None:
        # An agent that no longer exists cannot get here: a board write
        # checks its board first and raises AgentNotFound (K57.4).
        update_board.execute(ws.id, _board_id(ws), "Launch v2", actor=Actor.person(999_999))

        assert _the_change(ws)["actor"] is None

    def test_queues_the_delivery_on_commit(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with django_capture_on_commit_callbacks(execute=True):
            _rename_board(ws, ws.person)

        [row] = ws.rows()
        [job] = OrmQ.objects.all()
        assert job.task["args"] == (str(row.dispatch_id),)


@pytest.mark.integration
@pytest.mark.django_db
class TestNotSent:
    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_with_the_webhook_off(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        ws.turn(on=False)

        action(ws, ws.person)

        assert ws.rows() == []

    @pytest.mark.parametrize(("action", "event", "kind"), CASES, ids=IDS)
    def test_when_the_manager_did_it(
        self, ws: Workspace, action: Action, event: str, kind: str
    ) -> None:
        action(ws, Actor.agent(ws.manager.id))

        assert ws.rows() == []

    @pytest.mark.parametrize(
        "action", [_rename_board, _rename_column, _trigger], ids=lambda a: a.__name__
    )
    def test_when_a_replay_changes_nothing(self, ws: Workspace, action: Action) -> None:
        action(ws, ws.person)
        action(ws, ws.person)

        assert len(ws.rows()) == 1

    def test_when_the_order_is_unchanged(self, ws: Workspace) -> None:
        reorder_columns.execute(ws.id, _board_id(ws), _column_ids(ws), actor=ws.person)

        assert ws.rows() == []

    def test_when_the_change_rolls_back(
        self, ws: Workspace, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with (
            django_capture_on_commit_callbacks(execute=True) as callbacks,
            pytest.raises(RuntimeError),
            transaction.atomic(),
        ):
            _rename_board(ws, ws.person)
            raise RuntimeError("the surrounding work failed")

        assert (ws.rows(), callbacks, OrmQ.objects.count()) == ([], [], 0)


@pytest.mark.integration
@pytest.mark.django_db
class TestDedupe:
    def test_the_same_change_published_twice_is_queued_once(self, ws: Workspace) -> None:
        subject = Subject(kind=SubjectKind.BOARD, id=_board_id(ws), name="Launch")

        for _ in range(2):
            publish_change.execute(
                ws.person,
                DispatchEvent.BOARD_RENAMED,
                ws.id,
                subject,
                revision=7,
                details={"from": "A", "to": "B"},
                board_id=_board_id(ws),
            )

        assert [r.event for r in ws.rows()] == ["board.renamed"]


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardCreatedByAWorkspaceTokenWithoutAsAgent:
    """K65: no agent acts, so the change has a null actor and names the
    workspace token; the replay is keyed by that token."""

    def test_replay_publishes_once_with_no_actor_and_the_credential(self, ws: Workspace) -> None:
        token = issue_workspace_token.execute(ws.id, "Claude", ws.person)
        # The person who issued it, a member: create_board makes the board
        # theirs and refuses a token with nobody behind it (K395.7).
        auth = AuthContext.for_workspace_token(ws.id, token.id, person_id=ws.person.id)
        event = workspace_token_event(token.id, "evt-1")
        data = BoardData(name="Roadmap", template="activities")

        first = create_board.execute(ws.id, data, event, credential=auth)
        second = create_board.execute(ws.id, data, event, credential=auth)

        assert second.pk == first.pk
        assert [b.pk for b in list_boards.execute(ws.id, "Roadmap", within=None)] == [first.pk]
        [row] = [r for r in ws.rows() if r.event == "board.created"]
        assert row.payload["actor"] is None
        assert row.payload["change"]["subject"]["id"] == first.pk
        assert row.payload["change"]["credential"] == {"kind": "workspace_token", "id": token.id}
