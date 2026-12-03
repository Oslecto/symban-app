from typing import TYPE_CHECKING

from apps.boards.domain.exceptions import ColumnNotFound
from apps.boards.gateways import column_gateway
from core.user_action import user_action

if TYPE_CHECKING:
    from apps.boards.models import Column


@user_action("get_board")
def execute(workspace_id: int, column_id: int) -> "Column":
    """One column of a board of the caller's workspace; raises
    ColumnNotFound otherwise (also for another workspace's). Read-only, so
    it takes no actor. The column views use it to find their board."""
    column = column_gateway.find_column(workspace_id, column_id)
    if column is None:
        raise ColumnNotFound()
    return column
