"""`migrate` behind a Postgres advisory lock, for the deploy scripts (SYMBAN-5).

Web (`scripts/entrypoint.sh`) and worker (`scripts/worker.sh`) deploy from the
same commit and both migrate at boot. Run at the same moment, both saw the new
migration unapplied, and the loser failed on the AddField with "column ...
already exists". With the lock the second one waits, then finds nothing to do.

The lock is per session, not per transaction: migrate commits each migration
on its own, and the lock must outlive all of them.
"""

from typing import Any

from django.core.management import call_command
from django.core.management.base import BaseCommand
from django.db import connection

# Any fixed bigint works; it only has to be the same in every process.
MIGRATE_LOCK_KEY = 5_000_005


class Command(BaseCommand):
    help = "Run migrate, waiting for any other process running this command."

    def handle(self, *args: Any, **options: Any) -> None:  # Any: Django's BaseCommand signature
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_lock(%s)", [MIGRATE_LOCK_KEY])
        try:
            call_command("migrate", interactive=False, verbosity=options["verbosity"])
        finally:
            with connection.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [MIGRATE_LOCK_KEY])
