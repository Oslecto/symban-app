"""K117: run apps.accounts.worker.purge_reset_emails once a day (django-q
Schedule): rows older than a day (domain.reset.KEEP_FOR) are deleted.

Keyed by name, so applying it twice keeps one schedule; reversing removes it.
"""

from django.db import migrations

NAME = "accounts-daily-purge"


def add_schedule(apps, schema_editor):
    Schedule = apps.get_model("django_q", "Schedule")
    Schedule.objects.get_or_create(
        name=NAME,
        defaults={
            "func": "apps.accounts.worker.purge_reset_emails",
            "schedule_type": "D",
            "repeats": -1,
        },
    )


def remove_schedule(apps, schema_editor):
    apps.get_model("django_q", "Schedule").objects.filter(name=NAME).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0002_reset_email_without_account"),
        ("django_q", "0019_alter_task_options_alter_ormq_key_alter_ormq_lock_and_more"),
    ]

    operations = [migrations.RunPython(add_schedule, remove_schedule)]
