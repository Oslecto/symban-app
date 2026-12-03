from django.db import migrations, models
import django.db.models.deletion

# Step 1 of 2: add the column as nullable and backfill it. Boards created
# before workspaces existed (#5) go to one "Default workspace", created only
# when there is something to move and reused when the migration is replayed
# after a rollback (which drops the column but keeps the workspace). Step 2 (0003) makes the column NOT NULL in
# its own transaction: on Postgres, updating rows and then altering the same
# table in one transaction fails with "pending trigger events".

DEFAULT_WORKSPACE_NAME = "Default workspace"


def assign_orphan_boards(apps, schema_editor):
    Board = apps.get_model("boards", "Board")
    Workspace = apps.get_model("workspaces", "Workspace")
    orphans = Board.objects.filter(workspace__isnull=True)
    if orphans.exists():
        workspace = Workspace.objects.filter(name=DEFAULT_WORKSPACE_NAME).order_by(
            "pk"
        ).first() or Workspace.objects.create(name=DEFAULT_WORKSPACE_NAME)
        orphans.update(workspace=workspace)


class Migration(migrations.Migration):

    dependencies = [
        ("boards", "0001_initial"),
        ("workspaces", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="board",
            name="workspace",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="boards",
                to="workspaces.workspace",
            ),
        ),
        # Reverse is a no-op: unapplying 0002 drops the column anyway.
        migrations.RunPython(assign_orphan_boards, migrations.RunPython.noop),
    ]
