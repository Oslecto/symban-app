"""K206.2: run apps.analytics.worker.sweep_outbox every 15 minutes (django-q
Schedule): pending rows that lost their job are queued again, rows older
than 7 days go (domain.outbox).

Keyed by name, so applying it twice keeps one schedule; reversing removes it.
"""

from django.db import migrations

NAME = "analytics-sweep"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.get_or_create(
        name=NAME,
        defaults={
            "func": "apps.analytics.worker.sweep_outbox",
            "schedule_type": "I",
            "minutes": 15,
            "repeats": -1,
        },
    )


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("analytics", "0001_outbox_event"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]

    operations = [migrations.RunPython(add_schedule, remove_schedule)]
