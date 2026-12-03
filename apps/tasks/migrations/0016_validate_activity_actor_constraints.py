# K134.2, step 2 of 2: validate the constraints 0015 added NOT VALID.
# VALIDATE CONSTRAINT scans tasks_activity under SHARE UPDATE EXCLUSIVE, so
# reads and writes go on meanwhile. Nothing to undo: reversing 0015 drops
# and re-adds them.

from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [("tasks", "0015_activity_actor_integration")]

    operations = [
        migrations.RunSQL(
            """
            ALTER TABLE "tasks_activity" VALIDATE CONSTRAINT "activity_actor_kind_is_known";
            ALTER TABLE "tasks_activity" VALIDATE CONSTRAINT "activity_actor_matches_kind";
            """,
            reverse_sql=migrations.RunSQL.noop,
        ),
    ]
