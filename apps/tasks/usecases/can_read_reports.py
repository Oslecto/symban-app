from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


@user_action("get_work_report")
def execute(person_id: int) -> bool:
    """Whether the signed-in person reads the work report: the avatar menu
    shows "Reports" only then. Every member of a workspace does (K410),
    each on their own scope (get_work_report). One query that creates
    nothing: the menu renders on every page, including pages of someone
    with no workspace yet (K400.2 review). An agent learns it from
    get_work_report, which refuses a credential with no person behind it."""
    return membership_gateway.role_and_leadership(person_id) is not None
