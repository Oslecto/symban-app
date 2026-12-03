from django.db import migrations

# Boards created before 0005 have no columns. Give each one the default
# template so every board can hold tasks.
#
# A frozen copy of DEFAULT_COLUMNS: a migration must keep doing what it did
# when it shipped, even if the template changes later.
#
# Only boards without columns are touched, so re-applying after a rollback
# adds nothing. The reverse is a no-op: unapplying 0005 drops the table.
DEFAULT_COLUMNS = ("To do", "Doing", "Done")


def add_default_columns(apps, schema_editor):
    Board = apps.get_model("boards", "Board")
    Column = apps.get_model("boards", "Column")
    Column.objects.bulk_create(
        Column(board_id=board_id, name=name, position=position)
        for board_id in Board.objects.filter(columns__isnull=True).values_list("pk", flat=True)
        for position, name in enumerate(DEFAULT_COLUMNS)
    )


class Migration(migrations.Migration):
    dependencies = [
        ("boards", "0005_column"),
    ]

    operations = [
        migrations.RunPython(add_default_columns, migrations.RunPython.noop),
    ]
