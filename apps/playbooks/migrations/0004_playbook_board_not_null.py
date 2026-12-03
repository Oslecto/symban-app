import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """K57.1, step 3 of 3: every version has a board, and the playbook's
    version is unique per board instead of per workspace. Not destructive:
    reads still go by workspace in K57.1, and all of a workspace's playbook
    versions share one board, so the new rule allows nothing the old one
    refused."""

    dependencies = [
        ("playbooks", "0003_playbookrevision_board_backfill"),
    ]

    operations = [
        migrations.AlterField(
            model_name="playbookrevision",
            name="board",
            field=models.ForeignKey(
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="boards.board",
            ),
        ),
        migrations.RemoveConstraint(
            model_name="playbookrevision",
            name="unique_playbook_version",
        ),
        migrations.AddConstraint(
            model_name="playbookrevision",
            constraint=models.UniqueConstraint(
                condition=models.Q(("agent__isnull", True)),
                fields=("board", "version"),
                name="unique_playbook_version_per_board",
            ),
        ),
    ]
