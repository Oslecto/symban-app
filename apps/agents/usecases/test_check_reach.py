"""K395.2: what an MCP credential reaches. A workspace credential reaches
the boards its person opens; one with no person, the workspace boards; an
agent token, its agent's board. Anything on a board out of reach is
reported exactly like an id that does not exist."""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import pytest

from apps.agents.domain.actors import Actor
from apps.agents.domain.credentials import AuthContext
from apps.agents.domain.exceptions import AgentNotFound
from apps.agents.factories import AgentFactory
from apps.agents.usecases import check_reach
from apps.boards.domain.access import BoardVisibility, Viewer
from apps.boards.domain.exceptions import BoardNotFound, ColumnNotFound
from apps.boards.factories import BoardFactory, ColumnFactory
from apps.boards.gateways import board_access_gateway
from apps.integrations.domain.exceptions import IntegrationNotFound
from apps.integrations.factories import IntegrationFactory
from apps.tasks.domain.exceptions import (
    ApprovalRequestNotFound,
    AttachmentNotFound,
    TagNotFound,
    TaskNotFound,
)
from apps.tasks.factories import AttachmentFactory, TaskFactory
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases import create_tag
from apps.workspaces.domain.entities import Role
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


@dataclass(frozen=True)
class Things:
    """One board's column, task, agent, integration, approval request and
    attachment: everything a read tool names by id."""

    board_id: int
    column_id: int
    task_id: int
    agent_id: int
    integration_id: int
    request_id: int
    attachment_id: uuid.UUID
    tag_id: int


def _things(workspace_id: int, visibility: BoardVisibility) -> Things:
    board = BoardFactory.create(workspace_id=workspace_id, visibility=visibility)
    column = ColumnFactory.create(board=board)
    task = TaskFactory.create(column=column)
    agent = AgentFactory.create(workspace_id=workspace_id, board=board)
    integration = IntegrationFactory.create(column=column)
    request = approval_gateway.create_request(task.id, agent.id, "Ship?", "Ship")
    attachment = AttachmentFactory.create(task=task)
    tag = create_tag.execute(workspace_id, board.id, "Bug", "red", actor=Actor.agent(agent.id))
    return Things(
        board.id, column.id, task.id, agent.id, integration.id, request.id, attachment.id, tag.id
    )


CHECKS: list[tuple[Callable[[Viewer, Any], None], str, type[Exception]]] = [
    (check_reach.board, "board_id", BoardNotFound),
    (check_reach.column, "column_id", ColumnNotFound),
    (check_reach.task, "task_id", TaskNotFound),
    (check_reach.agent, "agent_id", AgentNotFound),
    (check_reach.integration, "integration_id", IntegrationNotFound),
    (check_reach.approval_request, "request_id", ApprovalRequestNotFound),
    (check_reach.attachment, "attachment_id", AttachmentNotFound),
    (check_reach.tag, "tag_id", TagNotFound),
]
MISSING: dict[str, Any] = {
    "board_id": 999_999,
    "column_id": 999_999,
    "task_id": 999_999,
    "agent_id": 999_999,
    "integration_id": 999_999,
    "request_id": 999_999,
    "attachment_id": uuid.UUID(int=1),
    "tag_id": 999_999,
}


def _oauth(workspace_id: int, person_id: int | None) -> Viewer:
    return AuthContext.for_oauth(workspace_id, 1, person_id=person_id).viewer


def _member(workspace_id: int, role: Role = Role.MEMBER) -> int:
    return MembershipFactory.create(workspace_id=workspace_id, role=role).user_id


@pytest.mark.integration
@pytest.mark.django_db
class TestBoardIds:
    def test_a_person_reaches_the_boards_they_open(self) -> None:
        workspace = WorkspaceFactory.create()
        person = _member(workspace.id)
        open_board = BoardFactory.create(workspace=workspace)
        mine = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        board_access_gateway.add_member(mine.id, person)

        assert check_reach.board_ids(_oauth(workspace.id, person)) == {open_board.id, mine.id}

    def test_a_static_workspace_token_reaches_what_its_person_opens(self) -> None:
        workspace = WorkspaceFactory.create()
        open_board = BoardFactory.create(workspace=workspace)
        BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        auth = AuthContext.for_workspace_token(
            workspace.id, 1, person_id=_member(workspace.id)
        ).viewer

        assert check_reach.board_ids(auth) == {open_board.id}

    def test_an_owner_reaches_every_board(self) -> None:
        workspace = WorkspaceFactory.create()
        boards = {
            BoardFactory.create(workspace=workspace).id,
            BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE).id,
        }
        owner = _member(workspace.id, Role.OWNER)

        assert check_reach.board_ids(_oauth(workspace.id, owner)) == boards

    def test_a_credential_without_a_person_reaches_the_workspace_boards(self) -> None:
        workspace = WorkspaceFactory.create()
        open_board = BoardFactory.create(workspace=workspace)
        BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)

        assert check_reach.board_ids(_oauth(workspace.id, None)) == {open_board.id}

    def test_an_agent_token_reaches_only_its_agent_board(self) -> None:
        # Its board even when private: the token is the agent (K395, 8).
        workspace = WorkspaceFactory.create()
        BoardFactory.create(workspace=workspace)
        board = BoardFactory.create(workspace=workspace, visibility=BoardVisibility.PRIVATE)
        agent = AgentFactory.create(workspace_id=workspace.id, board=board)
        auth = AuthContext.for_agent_token(workspace.id, 1, agent.id).viewer

        assert check_reach.board_ids(auth) == {board.id}


@pytest.mark.integration
@pytest.mark.django_db
class TestChecks:
    @pytest.mark.parametrize(("check", "name", "error"), CHECKS)
    def test_passes_on_a_board_in_reach(
        self, check: Callable[[Viewer, Any], None], name: str, error: type[Exception]
    ) -> None:
        workspace = WorkspaceFactory.create()
        things = _things(workspace.id, BoardVisibility.PRIVATE)
        person = _member(workspace.id)
        board_access_gateway.add_member(things.board_id, person)

        check(_oauth(workspace.id, person), getattr(things, name))

    @pytest.mark.parametrize(("check", "name", "error"), CHECKS)
    def test_out_of_reach_reads_exactly_like_a_missing_id(
        self, check: Callable[[Viewer, Any], None], name: str, error: type[Exception]
    ) -> None:
        workspace = WorkspaceFactory.create()
        things = _things(workspace.id, BoardVisibility.PRIVATE)
        auth = _oauth(workspace.id, _member(workspace.id))
        with pytest.raises(error) as missing:
            check(auth, MISSING[name])
        hidden = getattr(things, name)
        expected = str(missing.value).replace(str(MISSING[name]), str(hidden))

        with pytest.raises(error) as refused:
            check(auth, hidden)

        assert str(refused.value) == expected

    @pytest.mark.parametrize(("check", "name", "error"), CHECKS)
    def test_another_workspace_is_out_of_reach_even_for_an_owner(
        self, check: Callable[[Viewer, Any], None], name: str, error: type[Exception]
    ) -> None:
        things = _things(WorkspaceFactory.create().id, BoardVisibility.WORKSPACE)
        workspace = WorkspaceFactory.create()

        with pytest.raises(error):
            check(_oauth(workspace.id, _member(workspace.id, Role.OWNER)), getattr(things, name))

    def test_an_agent_token_reaches_nothing_on_another_board(self) -> None:
        workspace = WorkspaceFactory.create()
        things = _things(workspace.id, BoardVisibility.WORKSPACE)
        agent = AgentFactory.create(
            workspace_id=workspace.id, board=BoardFactory.create(workspace=workspace)
        )

        with pytest.raises(TaskNotFound):
            check_reach.task(
                AuthContext.for_agent_token(workspace.id, 1, agent.id).viewer, things.task_id
            )


@pytest.mark.integration
@pytest.mark.django_db
def test_an_agent_token_whose_agent_is_gone_reaches_nothing() -> None:
    workspace = WorkspaceFactory.create()

    with pytest.raises(AgentNotFound):
        check_reach.board_ids(AuthContext.for_agent_token(workspace.id, 1, 999_999).viewer)
