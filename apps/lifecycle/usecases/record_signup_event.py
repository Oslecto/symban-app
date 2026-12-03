"""K326.5: announce an external sign-up to the onboarding integration, as
any outside system would (K326, option D). The sign-up use cases call it
inside the transaction that makes the account, right after
signup_completed: the row commits with the account and rolls back with it,
and its job is queued on commit, so a failed sign-up announces nothing and
a failed POST never undoes an account.

Not a capability of a person or an agent: a side effect of signing up, so
it has no MCP tool (as record_signup_completed).
"""

from datetime import datetime

from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.domain.signups import SignupCompletion
from apps.analytics.gateways import milestone_gateway
from apps.lifecycle.domain.onboarding import OnboardingKind, is_external_signup
from apps.lifecycle.gateways import onboarding_event_gateway
from apps.workspaces.gateways import membership_gateway

# The workspace milestones (K209, K210) each onboarding event announces.
_MILESTONES = (
    (MilestoneKind.WORKSPACE_FIRST_AGENT, OnboardingKind.AGENT_CONNECTED),
    (MilestoneKind.WORKSPACE_FIRST_AGENT_WRITE, OnboardingKind.FIRST_CARD),
)


def execute(completion: SignupCompletion, at: datetime) -> bool:
    """Record the `signup` event of `completion`, made at `at`. True when
    this call wrote it. Nothing without ONBOARDING_EVENTS_URL and
    ONBOARDING_EVENTS_SECRET, nor for a sign-up that is not external
    (INTERNAL_USER_IDS); once per person (UNIQUE(person, kind)).

    Someone who joins a workspace past its milestones (K326.6) gets them
    too, right after the sign-up, each its own row at `at`: the workspace
    announced them before this person was there to be told."""
    if not onboarding_event_gateway.is_configured():
        return False
    owner_id = membership_gateway.oldest_owner_id(completion.workspace_id)
    internal = onboarding_event_gateway.internal_user_ids()
    if not is_external_signup(completion.person_id, owner_id, internal):
        return False
    person_id, workspace_id = completion.person_id, completion.workspace_id
    method = completion.method.value
    if not onboarding_event_gateway.record(
        person_id, workspace_id, OnboardingKind.SIGNUP, method, at
    ):
        return False
    for milestone, kind in _MILESTONES:
        if milestone_gateway.reached(milestone, workspace_id):
            onboarding_event_gateway.record(person_id, workspace_id, kind, method, at)
    return True
