import pytest
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, BoardMemberFactory, ColumnFactory
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases import request_approval
from apps.tasks.usecases._waiting import recipients
from apps.workspaces.domain.people import build_person
from apps.workspaces.factories import MembershipFactory


@pytest.mark.integration
@pytest.mark.django_db
def test_recipients_reads_each_person_once_and_keeps_only_the_boards_they_open(
    django_assert_num_queries: DjangoAssertNumQueries,
) -> None:
    """K413 (D4): one person asked on a board they open and on a private
    board they were since taken off: only the first names them."""
    membership = MembershipFactory.create(user__first_name="Ana")
    ana, workspace_id = membership.user, membership.workspace_id
    private = BoardFactory.create(workspace_id=workspace_id)
    member = BoardMemberFactory.create(board=private, person=ana)
    asked = {}
    for board in (BoardFactory.create(workspace_id=workspace_id), private):
        task = TaskFactory.create(column=ColumnFactory.create(board=board))
        agent = AgentFactory.create(board=board)
        asked[board.pk] = request_approval.execute(
            Actor.agent(agent.id), workspace_id, task.id, "Go?", None, "e1", to_person_id=ana.pk
        ).pk
    private.visibility = "private"
    private.save(update_fields=["visibility"])
    member.delete()
    requests = approval_gateway.open_in_workspace(workspace_id, within=None)

    # Ana's membership, role and boards: once for both requests.
    with django_assert_num_queries(3):
        found = recipients(workspace_id, requests)

    shared = next(pk for board, pk in asked.items() if board != private.pk)
    assert found == {shared: build_person(ana.pk, "Ana", "", ana.username)}
