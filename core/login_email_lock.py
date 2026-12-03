"""The advisory lock a new account (K146) and an email change (K156.3) share.

One key per login address, without case: Postgres ``hashtext(lower(email))``.
A collision only makes an unrelated address wait. The lock lasts until the
caller's transaction commits, including past a savepoint release.
"""

from django.db import connection


def lock_login_email(email: str) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext(lower(%s)))", [email])
