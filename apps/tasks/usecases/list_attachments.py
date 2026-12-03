from apps.tasks.domain.attachments import AttachmentInfo
from apps.tasks.domain.exceptions import TaskNotFound
from apps.tasks.gateways import attachment_gateway, task_gateway
from apps.tasks.usecases._attachments import attachment_info
from core.user_action import user_action


@user_action("list_attachments", "get_task")
def execute(workspace_id: int, task_id: int) -> list[AttachmentInfo]:
    """The attachments of a task of the caller's workspace, oldest first,
    without the removed ones (K85). Read-only, so it takes no actor.

    Shared by the task modal (K85.3), the MCP `list_attachments` tool and
    `get_task`, which embeds them.

    Raises TaskNotFound, also for another workspace.
    """
    if task_gateway.find_task(workspace_id, task_id) is None:
        raise TaskNotFound()
    return [attachment_info(row) for row in attachment_gateway.list_for_task(task_id)]
