"""K326.6: announce a workspace's milestone (its first agent connected,
its agents' first write on a card) to the onboarding integration, one event
per person whose sign-up into that workspace was announced: the owner and
the external people who joined it. Someone who signed up before the
emitter was on has no `signup` event and gets none (no backfill).

The analytics use cases call it inside the transaction of the claim that
won the milestone: the rows commit with it and roll back with it, and
their jobs are queued on commit (robust), so the emitter never fails the
agent's call.

Not a capability of a person or an agent: a side effect of the milestone,
so it has no MCP tool (as record_signup_event).
"""

from datetime import datetime

from apps.lifecycle.domain.onboarding import OnboardingKind
from apps.lifecycle.gateways import onboarding_event_gateway


def execute(workspace_id: int, kind: OnboardingKind, at: datetime) -> int:
    """Record the `kind` event, reached at `at`, of each person announced
    as signed up in the workspace. Returns how many rows this call wrote:
    once per person and kind (UNIQUE(person, kind)), so a repeat writes
    none. Nothing without ONBOARDING_EVENTS_URL and
    ONBOARDING_EVENTS_SECRET."""
    if not onboarding_event_gateway.is_configured():
        return 0
    return sum(
        onboarding_event_gateway.record(person_id, workspace_id, kind, method, at)
        for person_id, method in onboarding_event_gateway.signed_up_in(workspace_id)
    )
