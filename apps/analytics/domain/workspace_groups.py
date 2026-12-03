"""The `workspace` group's name (K274). Every event in a workspace joins
its `workspace` group by id (domain.events.amplitude_event); this group
identify gives the group the workspace's name, once per workspace
(usecases/_workspace_group.py). Pure: no Django, no I/O."""

from dataclasses import replace

from apps.analytics.domain.events import GROUP_IDENTIFY, AnalyticsEvent


def workspace_group_event(event: AnalyticsEvent, workspace_name: str) -> AnalyticsEvent:
    """The group identify that goes with `event`: same time, same user or
    device (never an anonymous one of its own), same workspace. Only the
    name: the workspace's members, owner or emails never go."""
    return replace(
        event,
        event_type=GROUP_IDENTIFY,
        properties={},
        group_properties={"name": workspace_name},
    )
