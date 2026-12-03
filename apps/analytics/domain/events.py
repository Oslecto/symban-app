"""Product analytics events (K206): what may go to Amplitude, and the shape
it goes in (HTTP API v2). Pure: no Django, no I/O."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime

from apps.analytics.domain.exceptions import InvalidAnalyticsEvent, UnknownAnalyticsEvent

type PropertyValue = str | int | float | bool

# `manage.py amplitude_check` (K206.2) sends it to prove the key and the
# region work.
CHECK_EVENT = "symban_check"
# K207: an anonymous visitor loaded a public page (apps/analytics/domain/page_views.py).
LANDING_VIEWED = "landing_viewed"
# K209: the first MCP call that names an agent (domain/agent_connections.py).
AGENT_CONNECTED = "agent_connected"
# K208: an account was made (domain/signups.py).
SIGNUP_COMPLETED = "signup_completed"
# K210: a write on a card (domain/card_writes.py).
CARD_WRITTEN = "card_written"
# K320: a person opened a step of the onboarding assistant
# (domain/onboarding_steps.py).
ONBOARDING_STEP_VIEWED = "onboarding_step_viewed"
# K274: names the event's `workspace` group (domain/workspace_groups.py).
# Amplitude's own event type for a group identify on HTTP API v2: it sets
# the group's properties and counts as no one's action.
GROUP_IDENTIFY = "$groupidentify"

# Every event the app may send, with the properties it may carry. An event
# or a property missing here is refused (UnknownAnalyticsEvent): a barrier
# against an email, a person's name or a card's text reaching Amplitude.
# Each event card (K207 to K210) adds its own line. `workspace_id` is not
# listed: it is added from the event's own field.
#
# The owner, K261 (approval request 259, option 4): the names of the workspace,
# the board and the agent go too, as the /privacy page says. They name the
# work, not a person; a person is only ever their internal id.
EVENTS: dict[str, frozenset[str]] = {
    CHECK_EVENT: frozenset(),
    LANDING_VIEWED: frozenset({"path", "referrer", "utm_source", "utm_medium", "utm_campaign"}),
    AGENT_CONNECTED: frozenset(
        {
            "agent_id",
            "board_id",
            "auth_kind",
            "mcp_client",
            "is_first_agent_in_workspace",
            "actor_kind",
            "workspace_name",
            "board_name",
            "agent_name",
        }
    ),
    SIGNUP_COMPLETED: frozenset({"signup_method", "is_workspace_owner", "workspace_name"}),
    CARD_WRITTEN: frozenset(
        {
            "board_id",
            "task_id",
            "action",
            "actor_kind",
            "agent_id",
            "source",
            "is_first_agent_write_in_workspace",
            "workspace_name",
            "board_name",
            "agent_name",
        }
    ),
    ONBOARDING_STEP_VIEWED: frozenset({"step", "app", "source"}),
    GROUP_IDENTIFY: frozenset(),
}

# What a group identify may set on the `workspace` group: its name, as the
# events' workspace_name already says (K274). Any other event sets none.
GROUP_PROPERTIES = frozenset({"name"})


@dataclass(frozen=True)
class AnalyticsEvent:
    """One thing a person (user_id, our own id, never an email) or a visitor
    (device_id) did, at `time` (timezone-aware), in a workspace when there
    is one. `group_properties`: only a group identify's, for the
    workspace's group."""

    event_type: str
    time: datetime
    user_id: int | None = None
    device_id: str | None = None
    workspace_id: int | None = None
    properties: Mapping[str, PropertyValue] = field(default_factory=dict)
    group_properties: Mapping[str, PropertyValue] = field(default_factory=dict)

    def __post_init__(self) -> None:
        allowed = EVENTS.get(self.event_type)
        if allowed is None:
            raise UnknownAnalyticsEvent(f"Event {self.event_type!r} is not registered.")
        unknown = sorted(set(self.properties) - allowed)
        if unknown:
            raise UnknownAnalyticsEvent(
                f"Event {self.event_type!r} does not allow properties {unknown}."
            )
        allowed_group = GROUP_PROPERTIES if self.event_type == GROUP_IDENTIFY else frozenset()
        unknown_group = sorted(set(self.group_properties) - allowed_group)
        if unknown_group:
            raise UnknownAnalyticsEvent(
                f"Event {self.event_type!r} does not allow group properties {unknown_group}."
            )
        if self.event_type == GROUP_IDENTIFY and self.workspace_id is None:
            raise InvalidAnalyticsEvent("A group identify needs the workspace it names.")
        if self.user_id is None and not self.device_id:
            raise InvalidAnalyticsEvent("An event needs a user_id or a device_id.")
        if self.time.tzinfo is None:
            raise InvalidAnalyticsEvent("An event's time must be timezone-aware.")


def amplitude_event(event: AnalyticsEvent, insert_id: str) -> dict[str, object]:
    """The event as HTTP API v2 takes it. Amplitude drops a second event
    with the same insert_id for 7 days, which makes a resend harmless.

    The workspace goes twice: as the `workspace` group (group analysis is a
    paid add-on) and as a property, which works on the free plan. No
    user_properties and no ip: nothing about the person but our id (the
    names an event carries are the workspace's, a board's and an agent's).
    """
    payload: dict[str, object] = {"event_type": event.event_type}
    if event.user_id is not None:
        payload["user_id"] = str(event.user_id)
    if event.device_id:
        payload["device_id"] = event.device_id
    # Whole seconds plus milliseconds: timestamp() * 1000 is a float and can
    # land a millisecond short.
    payload["time"] = int(event.time.timestamp()) * 1000 + event.time.microsecond // 1000
    payload["insert_id"] = insert_id
    properties: dict[str, PropertyValue] = dict(event.properties)
    if event.workspace_id is not None:
        properties["workspace_id"] = event.workspace_id
        payload["groups"] = {"workspace": str(event.workspace_id)}
    payload["event_properties"] = properties
    if event.group_properties:
        payload["group_properties"] = dict(event.group_properties)
    return payload
