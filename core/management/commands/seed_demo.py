from argparse import ArgumentParser

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.urls import reverse

from apps.workspaces.usecases import seed_demo

DEFAULT_PASSWORD = (
    "kanban-demo"  # pragma: allowlist secret  # dev-only demo login, printed on purpose
)


class Command(BaseCommand):
    help = "Create (or refresh) a demo person, board and agent for local use. DEBUG only."

    def add_arguments(self, parser: ArgumentParser) -> None:
        parser.add_argument("--password", default=DEFAULT_PASSWORD)

    def handle(self, *args: object, password: str, **options: object) -> None:
        # A known login on a production database would be a backdoor.
        if not settings.DEBUG:
            raise CommandError("seed_demo only runs with DEBUG=True (local development).")
        seed = seed_demo.execute(password)
        self.stdout.write(f"Sign in at /login/ with {seed.email} / {password}")
        self.stdout.write(f"Board: {reverse('boards:board', args=[seed.board_id])}")
        self.stdout.write(f"Agent: {seed.agent_name}")
        self.stdout.write(f"MCP token (shown once, reissued on every run): {seed.token}")
