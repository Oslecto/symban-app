"""Test helpers for the onboarding events (K326.5): a row as the sign-up
records it, and a local stand-in for the integration's public URL that
records each request and answers the scripted statuses (202 once they run
out)."""

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from django.utils.timezone import now
from django_q.models import OrmQ

from apps.lifecycle.gateways import onboarding_event_gateway
from apps.lifecycle.models import OnboardingEvent
from apps.workspaces.factories import MembershipFactory

SECRET = "symh_" + "o" * 43  # pragma: allowlist secret
EMAIL = "ana@example.com"


def an_event(kind: str = "signup", **fields: Any) -> OnboardingEvent:
    """A pending row of a person who owns their workspace. Any: model
    fields to override."""
    membership = MembershipFactory.create(role="owner", user__email=EMAIL)
    return OnboardingEvent.objects.create(
        **{
            "person": membership.user,
            "workspace": membership.workspace,
            "kind": kind,
            "method": "public",
            "occurred_at": now(),
            **fields,
        }
    )


def a_signed_up_owner(workspace_id: int) -> int:
    """An owner of the workspace whose sign-up was announced (a sent
    `signup` row): the person its milestones go to."""
    person_id: int = MembershipFactory.create(workspace_id=workspace_id, role="owner").user_id
    OnboardingEvent.objects.create(
        person_id=person_id,
        workspace_id=workspace_id,
        kind="signup",
        method="public",
        occurred_at=now(),
        status="sent",
    )
    return person_id


def milestone_events() -> list[tuple[str, int, int]]:
    """(kind, person, workspace) of each row that is not a sign-up, oldest
    first."""
    return [
        (kind, person, workspace)
        for kind, person, workspace, *_ in onboarding_events()
        if kind != "signup"
    ]


def onboarding_on(settings: Any, internal: tuple[int, ...] = ()) -> None:
    """The emitter on, pointed at an integration's URL. Any: pytest-django's
    settings wrapper."""
    settings.ONBOARDING_EVENTS_URL = "https://symban.example/hooks/ig_onboarding/"
    settings.ONBOARDING_EVENTS_SECRET = SECRET
    settings.INTERNAL_USER_IDS = list(internal)


def onboarding_events() -> list[tuple[str, int, int, str, Any, str]]:
    """(kind, person, workspace, method, occurred_at, status) of each row,
    oldest first. Any: a datetime."""
    return list(
        OnboardingEvent.objects.order_by("pk").values_list(
            "kind", "person_id", "workspace_id", "method", "occurred_at", "status"
        )
    )


def row_of(row: OnboardingEvent) -> OnboardingEvent:
    return OnboardingEvent.objects.get(pk=row.pk)


def queued_ids() -> list[int]:
    """The row ids of the send jobs in django-q's ORM broker, oldest first."""
    return [
        job.task["args"][0]
        for job in OrmQ.objects.order_by("pk")
        if job.task["func"] == onboarding_event_gateway.SEND
    ]


@dataclass
class FakeIntegration:
    url: str = ""
    statuses: list[int] = field(default_factory=list)
    # Seconds before answering: past the client's timeout, no answer.
    delay: float = 0.0
    # (headers, body) of each request, as sent.
    received: list[tuple[dict[str, str], bytes]] = field(default_factory=list)


def _handler(fake: FakeIntegration) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            body = self.rfile.read(int(self.headers["Content-Length"]))
            fake.received.append((dict(self.headers), body))
            status = fake.statuses.pop(0) if fake.statuses else 202
            time.sleep(fake.delay)
            # An error body that echoes the request: the client keeps none.
            reply = b'{"detail": "echo ' + EMAIL.encode() + b'"}'
            self.send_response(status)
            if 300 <= status < 400:
                self.send_header("Location", "/elsewhere/")
            self.send_header("Content-Length", str(len(reply)))
            self.end_headers()
            self.wfile.write(reply)

        def log_message(self, *args: object) -> None:
            return None

    return Handler


class _QuietServer(ThreadingHTTPServer):
    def handle_error(self, request: object, client_address: object) -> None:
        # A delayed reply writes to a client that already hung up: expected
        # in the timeout test.
        return None


@contextmanager
def serving() -> Iterator[FakeIntegration]:
    fake = FakeIntegration()
    httpd = _QuietServer(("127.0.0.1", 0), _handler(fake))
    fake.url = f"http://127.0.0.1:{httpd.server_address[1]}/hooks/ig_onboarding/"
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield fake
    finally:
        httpd.shutdown()
        httpd.server_close()
