import re
from collections.abc import Callable
from datetime import timedelta

import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts._reset_helpers import a_user, sent_to
from apps.accounts.domain.exceptions import BlankResetEmail
from apps.accounts.models import PasswordResetEmail
from apps.accounts.usecases import request_password_reset

# Every way an email can relate to an account. The request must not be
# able to tell them apart: same writes, same enqueue, same queries.
CASES: dict[str, Callable[[], object]] = {
    "eligible": lambda: a_user(),
    "no-account": lambda: None,
    "inactive": lambda: a_user(is_active=False),
    "unusable-password": lambda: a_user(usable_password=False),
    "shared-email": lambda: (a_user(), a_user("ANA@example.com")),
    "inside-the-window": lambda: sent_to(a_user(), ago=timedelta(minutes=1)),
}


def _shape(sql: str) -> str:
    """A statement without its values, ids, timestamps or savepoint names."""
    return re.sub(r"'[^']*'|\b\d+\b|\"s\d+_x\d+\"", "?", sql)


@pytest.mark.integration
@pytest.mark.django_db
class TestRequestPasswordReset:
    @pytest.mark.parametrize("case", sorted(CASES))
    def test_writes_one_row_for_the_typed_email_and_queues_it(
        self, case: str, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        CASES[case]()
        before = set(PasswordResetEmail.objects.values_list("pk", flat=True))

        with django_capture_on_commit_callbacks() as callbacks:
            request_password_reset.execute(" Ana@Example.com ")

        [row] = PasswordResetEmail.objects.exclude(pk__in=before)
        assert (row.email, row.user_id, row.sent_at) == ("ana@example.com", None, None)
        assert len(callbacks) == 1

    def test_does_the_same_work_whatever_the_account(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # Timing (#203 review): an eligible account must not make the
        # request slower, so every case runs the same statements.
        work = {}
        for case, make in CASES.items():
            PasswordResetEmail.objects.all().delete()
            make()
            with (
                CaptureQueriesContext(connection) as queries,
                django_capture_on_commit_callbacks() as callbacks,
            ):
                request_password_reset.execute("ana@example.com")
            work[case] = ([_shape(q["sql"]) for q in queries.captured_queries], len(callbacks))

        assert len({repr(w) for w in work.values()}) == 1, work

    def test_the_queued_job_sends_the_email(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # Dev settings run django-q jobs inline (Q_CLUSTER sync): the
        # committed request reaches the worker and the outbox.
        a_user("ana@example.com")

        with django_capture_on_commit_callbacks(execute=True):
            request_password_reset.execute("ana@example.com")

        assert [m.to for m in mail.outbox] == [["ana@example.com"]]

    def test_refuses_a_blank_email(
        self, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        with django_capture_on_commit_callbacks() as callbacks, pytest.raises(BlankResetEmail):
            request_password_reset.execute("  ")

        assert (PasswordResetEmail.objects.count(), len(callbacks)) == (0, 0)
