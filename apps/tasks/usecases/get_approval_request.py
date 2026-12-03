from apps.tasks.domain.answered import ApprovalDetails
from apps.tasks.domain.exceptions import ApprovalRequestNotFound
from apps.tasks.gateways import approval_gateway
from apps.tasks.usecases._waiting import approval_details, recipients
from core.user_action import user_action


@user_action("get_approval_request")
def execute(workspace_id: int, request_id: int) -> ApprovalDetails:
    """One approval request of the workspace, in whatever state it is: an
    agent polls it to learn whether it was answered or superseded, when
    and by whom (K67). Raises ApprovalRequestNotFound, with the same
    message for one of another workspace. Read-only, so it takes no actor.
    """
    request = approval_gateway.find_request(workspace_id, request_id)
    if request is None:
        raise ApprovalRequestNotFound()
    return approval_details(request, to=recipients(workspace_id, [request]).get(request.pk))
