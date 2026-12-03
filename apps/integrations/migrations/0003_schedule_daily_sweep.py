"""K134.3: run apps.integrations.worker.sweep_deliveries once a day (django-q
Schedule): deliveries older than 7 days go, and rejected ones beyond the 50
newest of each integration (domain.deliveries).

Keyed by name, so applying it twice keeps one schedule; reversing removes it.
"""

from django.db import migrations

NAME = "integrations-daily-sweep"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.get_or_create(
        name=NAME,
        defaults={
            "func": "apps.integrations.worker.sweep_deliveries",
            "schedule_type": "D",
            "repeats": -1,
        },
    )


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("integrations", "0002_deliveries_and_groups"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]

    operations = [migrations.RunPython(add_schedule, remove_schedule)]
