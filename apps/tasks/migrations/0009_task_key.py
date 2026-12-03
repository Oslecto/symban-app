import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):
    """K68, step 1 of 3: the task's board, key and subtask counter, empty
    until tasks 0010 fills them."""

    dependencies = [
        ("boards", "0010_board_key_prefix"),
        ("tasks", "0008_task_archived_with"),
    ]

    operations = [
        migrations.AddField(
            model_name="task",
            name="board",
            field=models.ForeignKey(
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="tasks",
                to="boards.board",
            ),
        ),
        migrations.AddField(
            model_name="task",
            name="key",
            field=models.CharField(max_length=40, null=True),
        ),
        migrations.AddField(
            model_name="task",
            name="next_child_number",
            field=models.PositiveIntegerField(default=1),
        ),
    ]
