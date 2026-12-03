"""K208: signup_completed, once per person. The sign-up use cases call it
inside the transaction that makes the account, so the event commits with
the account and rolls back with it. Once comes from the account itself:
its link works once (compare-and-set) and a replay makes no account, so it
never gets here; no milestone is needed for a second key to the same rule.
"""

from django.utils.timezone import now

from apps.analytics.domain.signups import SignupCompletion, signup_completed_event
from apps.analytics.gateways import amplitude_gateway
from apps.analytics.usecases import _workspace_group
from apps.workspaces.gateways import membership_gateway


def execute(completion: SignupCompletion) -> None:
    """The workspace's name (K261) is read here, with analytics on only,
    and kept in the outbox row."""
    if not amplitude_gateway.is_configured():
        return
    workspace_name = membership_gateway.workspace_name(completion.workspace_id)
    _workspace_group.record(
        signup_completed_event(completion, workspace_name, now()),
        completion.workspace_id,
        workspace_name,
    )
