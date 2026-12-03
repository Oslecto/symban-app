from collections.abc import Callable
from datetime import UTC, datetime
from io import StringIO
from typing import Any

import pytest
from django.core.management import CommandError, call_command
from django_q.models import Failure, Success, Task

# The job the tests fail and requeue: the dev settings run django-q inline
# (sync), so a requeued job lands here in the same process.
CALLS: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
JOB = "core.management.commands.test_failed_jobs.record"
AT = datetime(2026, 12, 3, 12, 0, tzinfo=UTC)


def record(*args: Any, **kwargs: Any) -> None:
    CALLS.append((args, kwargs))


@pytest.fixture(autouse=True)
def _no_calls() -> None:
    CALLS.clear()


def make_task(task_id: str, *, success: bool = False, **fields: Any) -> Task:
    values: dict[str, Any] = {
        "name": f"job-{task_id}",
        "func": JOB,
        "args": (7,),
        "kwargs": {"board_id": 1},
        "result": "Traceback (most recent call last):\n  ...\nValueError: boom\n",
        "started": AT,
        "stopped": AT,
        "success": success,
        **fields,
    }
    return Task.objects.create(id=task_id, **values)


def run(*args: str) -> str:
    out = StringIO()
    call_command("failed_jobs", *args, stdout=out)
    return out.getvalue()


@pytest.mark.integration
@pytest.mark.django_db
class TestListFailedJobs:
    def test_says_when_nothing_failed(self) -> None:
        make_task("a" * 32, success=True)

        assert run() == "No failed jobs.\n"

    def test_lists_failures_newest_first_with_their_error(self) -> None:
        make_task("a" * 32, stopped=AT)
        make_task("b" * 32, stopped=AT.replace(hour=13), result="KeyError: 'x'")
        make_task("c" * 32, success=True)

        assert run() == (
            f"{'b' * 32}  2026-12-03 13:00:00+00:00  {JOB}  KeyError: 'x'\n"
            f"{'a' * 32}  2026-12-03 12:00:00+00:00  {JOB}  ValueError: boom\n"
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestRequeueFailedJob:
    def test_requeues_the_job_with_its_arguments(
        self, django_capture_on_commit_callbacks: Callable[..., Any]
    ) -> None:
        make_task("a" * 32)

        with django_capture_on_commit_callbacks(execute=True):
            output = run("--requeue", "a" * 32)

        assert output == f"Requeued {'a' * 32} ({JOB}).\n"
        assert CALLS == [((7,), {"board_id": 1})]
        assert not Failure.objects.filter(pk="a" * 32).exists()
        assert Success.objects.filter(func=JOB).count() == 1

    def test_idempotent_requeue_runs_the_job_once(
        self, django_capture_on_commit_callbacks: Callable[..., Any]
    ) -> None:
        make_task("a" * 32)
        with django_capture_on_commit_callbacks(execute=True):
            run("--requeue", "a" * 32)

        with (
            django_capture_on_commit_callbacks(execute=True),
            pytest.raises(CommandError) as raised,
        ):
            run("--requeue", "a" * 32)

        assert str(raised.value) == (
            f"No failed job {'a' * 32}: it was requeued already or never failed. "
            "Run failed_jobs to list them."
        )
        assert CALLS == [((7,), {"board_id": 1})]

    def test_refuses_a_job_that_succeeded(self) -> None:
        make_task("a" * 32, success=True)

        with pytest.raises(CommandError, match="No failed job"):
            run("--requeue", "a" * 32)

        assert CALLS == []
