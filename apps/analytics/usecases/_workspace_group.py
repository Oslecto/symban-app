"""The `workspace` group's name (K274): Amplitude shows a group by its id
until a group identify gives it properties. The producers that carry the
workspace's name (sign-up, card_written) record their event through here,
and the workspace's first one after analytics is on also records the group
identify. A workspace that existed before goes the same way on its next
event. There is no renaming a workspace yet: when there is, it records a
new group identify too.

Once per workspace, by a milestone claimed in the producer's transaction:
a write that rolls back takes the claim along, and a replay, which never
gets here, claims nothing."""

from apps.analytics.domain.events import AnalyticsEvent
from apps.analytics.domain.milestones import MilestoneKind
from apps.analytics.domain.workspace_groups import workspace_group_event
from apps.analytics.gateways import milestone_gateway, outbox_gateway


def record(event: AnalyticsEvent, workspace_id: int, workspace_name: str) -> None:
    """Call with analytics on only: the claim must wait for the key, or the
    workspaces active before it would never get their name."""
    outbox_gateway.record(event)
    if milestone_gateway.claim(MilestoneKind.WORKSPACE_GROUP_IDENTIFIED, workspace_id):
        outbox_gateway.record(workspace_group_event(event, workspace_name))
