"""K210: mark the workspaces where an agent already wrote on a card, so the
deploy does not send card_written with is_first_agent_write_in_workspace
true for a workspace whose agents wrote long ago.

Any timeline entry an agent authored counts: every agent write on a card
leaves one. Idempotent (ignore_conflicts on the unique constraint);
reversing keeps the rows, which reversing 0003 drops with the table.
"""

from django.db import migrations

WORKSPACE_FIRST_AGENT_WRITE = "workspace_first_agent_write"


def backfill(apps, schema_editor):
    Activity = apps.get_model("tasks", "Activity")
    Milestone = apps.get_model("analytics", "Milestone")
    workspace_ids = (
        Activity.objects.filter(actor_agent__isnull=False)
        .values_list("actor_agent__workspace_id", flat=True)
        .distinct()
    )
    rows = [
        Milestone(kind=WORKSPACE_FIRST_AGENT_WRITE, subject_id=pk) for pk in sorted(workspace_ids)
    ]
    Milestone.objects.bulk_create(rows, batch_size=1000, ignore_conflicts=True)


class Migration(migrations.Migration):
    dependencies = [
        ("analytics", "0004_backfill_milestones"),
        ("agents", "0017_agent_image_id"),
        ("tasks", "0021_assignee_agent_status_via"),
    ]

    operations = [migrations.RunPython(backfill, migrations.RunPython.noop)]
