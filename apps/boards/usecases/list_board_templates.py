from apps.boards.domain.templates import BOARD_TEMPLATES, BoardTemplate
from core.user_action import user_action


@user_action("list_board_templates")
def execute() -> tuple[BoardTemplate, ...]:
    """The templates a new board can start from, with their columns (#12).
    Read-only, so it takes no actor.

    Shared by the "New board" form and the MCP `list_board_templates` tool.
    """
    return BOARD_TEMPLATES
