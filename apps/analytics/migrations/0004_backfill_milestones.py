"""K209: mark the agents that already used MCP, and their workspaces, as
connected, so the deploy does not send agent_connected (and a "first agent
in workspace") for agents that connected long ago.

An agent counts as connected when it wrote something (an Activity it
authored, a ProcessedEvent it owns) or its own token was used. An agent
that only read before the deploy is counted on its next call: accepted on
the card (K209).

Idempotent (ignore_conflicts on the unique constraint); reversing keeps the
rows, which reversing 0003 drops with the table.
"""

from django.db import migrations

AGENT_CONNECTED = "agent_connected"
WORKSPACE_FIRST_AGENT = "workspace_first_agent"


def _connected_agent_ids(apps):
    Activity = apps.get_model("tasks", "Activity")
    AgentToken = apps.get_model("agents", "AgentToken")
    ProcessedEvent = apps.get_model("agents", "ProcessedEvent")
    ids = set(
        Activity.objects.filter(actor_agent__isnull=False)
        .values_list("actor_agent_id", flat=True)
        .distinct()
    )
    ids |= set(
        AgentToken.objects.filter(last_used_at__isnull=False).values_list("agent_id", flat=True)
    )
    ids |= set(
        ProcessedEvent.objects.filter(agent__isnull=False)
        .values_list("agent_id", flat=True)
        .distinct()
    )
    return ids


def backfill(apps, schema_editor):
    Agent = apps.get_model("agents", "Agent")
    Milestone = apps.get_model("analytics", "Milestone")
    agent_ids = _connected_agent_ids(apps)
    workspace_ids = set(
        Agent.objects.filter(pk__in=agent_ids).values_list("workspace_id", flat=True).distinct()
    )
    rows = [Milestone(kind=AGENT_CONNECTED, subject_id=pk) for pk in sorted(agent_ids)]
    rows += [Milestone(kind=WORKSPACE_FIRST_AGENT, subject_id=pk) for pk in sorted(workspace_ids)]
    Milestone.objects.bulk_create(rows, batch_size=1000, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [
        ("analytics", "0003_milestone"),
        ("agents", "0017_agent_image_id"),
        ("tasks", "0021_assignee_agent_status_via"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
