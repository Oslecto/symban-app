import threading

import pytest
from django.core.management import call_command
from django.db import connection, connections

from core.management.commands.migrate_locked import MIGRATE_LOCK_KEY


def _run_in_thread(errors: list[BaseException]) -> threading.Event:
    done = threading.Event()

    def run() -> None:
        try:
            call_command("migrate_locked", verbosity=0)
        except BaseException as error:  # reported to the test thread, asserted empty
            errors.append(error)
        finally:
            connection.close()
            done.set()

    threading.Thread(target=run, daemon=True).start()
    return done


@pytest.mark.integration
@pytest.mark.django_db(transaction=True)
class TestMigrateLockedCommand:
    def test_waits_while_another_deploy_process_is_migrating(self) -> None:
        # Web (entrypoint.sh) and worker (worker.sh) both migrate on deploy
        # (SYMBAN-5): the second one must wait, not apply the same AddField.
        other = connections.create_connection("default")
        try:
            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_lock(%s)", [MIGRATE_LOCK_KEY])

            errors: list[BaseException] = []
            done = _run_in_thread(errors)
            assert done.wait(timeout=3) is False

            with other.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s)", [MIGRATE_LOCK_KEY])
            assert done.wait(timeout=60) is True
            assert errors == []
        finally:
            other.close()

    def test_releases_the_lock_when_done(self) -> None:
        call_command("migrate_locked", verbosity=0)

        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND objid = %s",
                [MIGRATE_LOCK_KEY],
            )
            assert cursor.fetchone() == (0,)
