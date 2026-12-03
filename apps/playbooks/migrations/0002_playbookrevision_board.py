import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """K57.1, step 1 of 3: the column, nullable until 0003 fills it."""

    dependencies = [
        ("boards", "0008_revision"),
        ("playbooks", "0001_initial"),
    ]

    operations = [
        migrations.AddField(
            model_name="playbookrevision",
            name="board",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to="boards.board",
            ),
        ),
    ]
