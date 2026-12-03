from apps.boards.domain.card_fields import FieldType
from apps.boards.gateways import board_field_gateway
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.domain.field_values import CardField, CardFields
from apps.tasks.gateways import field_value_gateway, task_gateway
from core.user_action import user_action


@user_action("get_task")
def execute(workspace_id: int, task_id: int) -> CardFields:
    """The open card's Fields editors (K257.3): each active field of the
    task's board, in order, with the task's stored value ("" when empty).
    The MCP `get_task` answers the same values as `fields`. Raises
    TaskNotFound, also for a task of another workspace. Read-only, so it
    takes no actor."""
    board_id = task_gateway.find_board_id(workspace_id, task_id)
    if board_id is None:
        raise TaskNotFound()
    values = field_value_gateway.current_values(task_id)
    fields = [
        CardField(spec, values.get(spec.key, ""))
        for spec in board_field_gateway.list_fields(board_id)
    ]
    return CardFields(
        rail=tuple(f for f in fields if f.spec.type is not FieldType.LONG_TEXT),
        long=tuple(f for f in fields if f.spec.type is FieldType.LONG_TEXT),
    )
