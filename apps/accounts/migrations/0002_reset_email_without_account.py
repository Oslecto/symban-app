"""#203 review: a row per request, whatever the email (no account, user
resolved by the worker), so the request does the same work in every case."""

import django.db.models.deletion
from django.conf import settings
from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0001_password_reset_email"),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]

    operations = [
        # No row exists yet in any deployment (K117.2 is not deployed); the
        # default only satisfies NOT NULL for the column add.
        migrations.AddField(
            model_name="passwordresetemail",
            name="email",
            field=models.CharField(default="", max_length=254),
            preserve_default=False,
        ),
        migrations.AlterField(
            model_name="passwordresetemail",
            name="user",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.CASCADE,
                related_name="+",
                to=settings.AUTH_USER_MODEL,
            ),
        ),
        migrations.AddIndex(
            model_name="passwordresetemail",
            index=models.Index(fields=["created_at"], name="accounts_reset_created"),
        ),
    ]
