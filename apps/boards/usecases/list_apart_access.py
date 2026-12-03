from apps.boards.domain.access import ApartAccess
from apps.boards.gateways import board_access_gateway
from core.user_action import user_action


@user_action(ui_only=True)
def execute(workspace_id: int, person_id: int) -> ApartAccess:
    """The boards a person opens only because of who they are, which the
    switcher lists apart and the board says so: as a workspace Owner
    ("Owner access", K395.6), when nothing else opens them; as a leader of
    the board's team ("Leader access", K398.5, request 464 default 4), the
    private boards of their teams they were not added to. Read-only, so it
    takes no actor."""
    owner, leader = board_access_gateway.apart_board_ids(workspace_id, person_id)
    return ApartAccess(owner=frozenset(owner), leader=frozenset(leader))
