# K136.2, step 2 of 2: validate the constraints 0017 added NOT VALID.
# VALIDATE CONSTRAINT scans tasks_attachment under SHARE UPDATE EXCLUSIVE, so
# reads and writes go on meanwhile. Nothing to undo: reversing 0017 drops
# and re-adds them.

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("tasks", "0017_attachment_uploader_integration")]

    operations = [
        migrations.RunSQL(
            """
            ALTER TABLE "tasks_attachment" VALIDATE CONSTRAINT "attachment_uploader_kind_is_known";
            ALTER TABLE "tasks_attachment" VALIDATE CONSTRAINT "attachment_uploader_matches_kind";
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
