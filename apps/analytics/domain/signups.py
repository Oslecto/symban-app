"""The signup_completed event (K208): an account was made, on the public
sign-up (/signup/) or on an invitation's link. Pure: no Django, no I/O.

The owner, K208 (approval request 241, option A): no utm here. The visit's
origin comes from the device_id, which ties the account to the visitor's
landing_viewed events (K207). Nothing about the person but our id.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from apps.analytics.domain.events import SIGNUP_COMPLETED, AnalyticsEvent
from apps.analytics.domain.page_views import device_id_from, opted_out


class SignupMethod(StrEnum):
    """The door the account came in by: /signup/ is public even when the
    person joined a team's pending invitation there."""

    PUBLIC = "public"
    INVITE = "invite"


@dataclass(frozen=True)
class SignupCompletion:
    """`workspace_owner`: the sign-up made the workspace (an invited owner
    made nothing). `device_id`: the visitor's, when we may send it."""

    person_id: int
    workspace_id: int
    method: SignupMethod
    workspace_owner: bool
    device_id: str | None = None


def signup_completed_event(
    completion: SignupCompletion, workspace_name: str, time: datetime
) -> AnalyticsEvent:
    """Under the person's id, as agent_connected and card_written are, so
    the funnel closes per user; the device_id joins it to the visit.
    `workspace_name` is the workspace's name when the account was made
    (K261)."""
    return AnalyticsEvent(
        SIGNUP_COMPLETED,
        time=time,
        user_id=completion.person_id,
        device_id=completion.device_id,
        workspace_id=completion.workspace_id,
        properties={
            "signup_method": completion.method.value,
            "is_workspace_owner": completion.workspace_owner,
            "workspace_name": workspace_name,
        },
    )


def sendable_device_id(cookie: str | None, *, gpc: str, dnt: str) -> str | None:
    """The device cookie (K207) of a browser that did not opt out, and only
    a UUID, in its canonical form."""
    return None if opted_out(gpc, dnt) else device_id_from(cookie)
