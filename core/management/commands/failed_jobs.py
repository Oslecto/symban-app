"""List the django-q jobs that failed and requeue one by id (K448).

The admin used to be the way to reprocess a failure; it is off in
production now. `Q_CLUSTER` records a failed job and never retries it
(`max_attempts: 1`), and every job is idempotent (CLAUDE.md, "Idempotency"),
so running one again is safe.

Requeueing deletes the failure row and enqueues the job in the same
transaction (the enqueue on commit): a second requeue of the same id finds
no failure and refuses, so the job runs once. If it fails again, it comes
back as a new failure with a new id.
"""

from typing import Any

from django.core.management.base import BaseCommand, CommandError, CommandParser
from django.db import transaction
from django_q.models import Failure
from django_q.tasks import async_task


def last_line(result: object) -> str:
    """The error a failure stored: a traceback's last line says what broke."""
    lines = [line for line in str(result).splitlines() if line.strip()]
    return lines[-1].strip() if lines else ""


class Command(BaseCommand):
    help = "List the django-q jobs that failed, or requeue one with --requeue <id>."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--requeue", metavar="ID", help="The failed job to run again.")

    def handle(self, *args: Any, **options: Any) -> None:  # Any: Django's BaseCommand signature
        if options["requeue"]:
            self.requeue(options["requeue"])
        else:
            self.list_failures()

    def list_failures(self) -> None:
        failures = Failure.objects.order_by("-stopped")
        if not failures:
            self.stdout.write("No failed jobs.")
        for job in failures:
            self.stdout.write(f"{job.id}  {job.stopped}  {job.func}  {last_line(job.result)}")

    def requeue(self, job_id: str) -> None:
        with transaction.atomic():
            job = Failure.objects.select_for_update().filter(pk=job_id).first()
            if job is None:
                raise CommandError(
                    f"No failed job {job_id}: it was requeued already or never failed. "
                    "Run failed_jobs to list them."
                )
            job.delete()
            transaction.on_commit(
                lambda: async_task(
                    job.func,
                    *(job.args or ()),
                    hook=job.hook,
                    group=job.group,
                    **(job.kwargs or {}),
                )
            )
        self.stdout.write(f"Requeued {job_id} ({job.func}).")
