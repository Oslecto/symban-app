import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """K57.1, step 1 of 3: the column, nullable until 0010 fills it."""

    dependencies = [
        ("agents", "0008_revision"),
        ("boards", "0008_revision"),
    ]

    operations = [
        migrations.AddField(
            model_name="agent",
            name="board",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="agents",
                to="boards.board",
            ),
        ),
    ]
