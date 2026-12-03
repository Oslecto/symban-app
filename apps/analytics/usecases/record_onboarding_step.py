"""K320: a person opened a step of the onboarding assistant
(`onboarding_step_viewed`).

Called by core.onboarding_steps.tracks_onboarding_step after the page
rendered. Each opening is one event: going back to a step counts again,
which is how the funnel shows where people stop. Replaying the send job is
safe: send_event marks the row once and Amplitude drops a repeated
insert_id.
"""

from django.db import transaction
from django.utils.timezone import now

from apps.analytics.domain.events import ONBOARDING_STEP_VIEWED, AnalyticsEvent
from apps.analytics.domain.onboarding_steps import OnboardingStepView, onboarding_step_properties
from apps.analytics.gateways import amplitude_gateway, outbox_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Visitor analytics"): telemetry of the assistant's
# pages, not a capability of a person or an agent.
@user_action(ui_only=True)
def execute(user_id: int, workspace_id: int, view: OnboardingStepView) -> None:
    if not amplitude_gateway.is_configured():
        return
    event = AnalyticsEvent(
        ONBOARDING_STEP_VIEWED,
        time=now(),
        user_id=user_id,
        workspace_id=workspace_id,
        properties=onboarding_step_properties(view),
    )
    with transaction.atomic():
        outbox_gateway.record(event)
