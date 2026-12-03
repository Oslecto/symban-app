from apps.boards.gateways import board_access_gateway
from apps.workspaces.domain.entities import Member
from apps.workspaces.gateways import membership_gateway
from apps.workspaces.usecases._members import to_member
from core.user_action import user_action


@user_action("list_people")
def execute(workspace_id: int, board_id: int | None = None) -> list[Member]:
    """The members of a workspace with their role, sorted by display name
    (case-insensitive); with `board_id`, only those who open that board
    (K412), none for a board of another workspace.

    Read-only, so it takes no actor. Shared by the Members page (K141.1),
    the assignee picker, the @ autocomplete and the MCP `list_people` tool
    (#10).
    """
    members = [to_member(m) for m in membership_gateway.list_members(workspace_id)]
    if board_id is not None:
        openers = board_access_gateway.opener_ids(workspace_id, board_id)
        members = [member for member in members if member.person.id in openers]
    return sorted(members, key=lambda member: member.person.display_name.casefold())
