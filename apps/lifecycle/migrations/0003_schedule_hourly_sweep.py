"""K322: run apps.lifecycle.worker.sweep_lifecycle_emails every hour
(django-q Schedule). The sweep does nothing while LIFECYCLE_EMAILS_ENABLED
is off, so the schedule is harmless until then.

Keyed by name, so applying it twice keeps one schedule; reversing removes it.
"""

from django.db import migrations

NAME = "lifecycle-hourly-sweep"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.get_or_create(
        name=NAME,
        defaults={
            "func": "apps.lifecycle.worker.sweep_lifecycle_emails",
            "schedule_type": "H",
            "repeats": -1,
        },
    )


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("lifecycle", "0002_onboarding_event"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]

    operations = [migrations.RunPython(add_schedule, remove_schedule)]
