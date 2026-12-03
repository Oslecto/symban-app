import pytest

from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import approval_gateway, task_gateway


@pytest.mark.integration
@pytest.mark.django_db
class TestOpenCountsByBoard:
    def test_open_requests_on_cards_not_archived_by_board(self) -> None:
        column = ColumnFactory.create()
        agent = AgentFactory.create(board=column.board)
        for _ in range(2):
            card = TaskFactory.create(column=column)
            approval_gateway.create_request(card.pk, agent.pk, "Ship?", "Approve")
        answered = TaskFactory.create(column=column)
        approval_gateway.create_request(answered.pk, agent.pk, "Ship?", "Approve")
        approval_gateway.supersede_open(answered.pk)
        archived = TaskFactory.create(column=column)
        approval_gateway.create_request(archived.pk, agent.pk, "Ship?", "Approve")
        task_gateway.archive_task(archived.pk)
        quiet = ColumnFactory.create()

        counts = approval_gateway.open_counts_by_board([column.board_id, quiet.board_id])

        assert counts == {column.board_id: 2}
