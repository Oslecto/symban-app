from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import ColumnFactory
from apps.boards.gateways import board_gateway
from apps.dispatches.models import WebhookDelivery
from apps.integrations.domain.email import EmailSettings, ReplyMode, email_json
from apps.integrations.domain.email_content import (
    NOT_AUTHENTICATED,
    SENDER_NOT_ALLOWED,
    AttachmentLink,
    EmailAttachment,
    InboundEmail,
)
from apps.integrations.domain.exceptions import (
    DeliveryNotFound,
    EmailUnreadable,
    InvalidInboundEmail,
)
from apps.integrations.factories import EmailIntegrationFactory, IntegrationDeliveryFactory
from apps.integrations.gateways import inbound_email_gateway
from apps.integrations.models import Integration, IntegrationDelivery, IntegrationGroup
from apps.integrations.usecases import apply_email_delivery
from apps.tasks._activity_helpers import timeline
from apps.tasks.models import Attachment, Task
from apps.workspaces.factories import a_person

EMAIL_ID = "4ef9a417-02e9-4d39-ad75-9611e0fcc33c"
ALLOWED = email_json(EmailSettings(allowed_senders=("ana@example.com",)))
PDF = b"%PDF-1.4 report"
PNG = b"\x89PNG\r\n\x1a\n" + b"\x01" * 16
CDN = "https://inbound-cdn.resend.com/e"


def an_email(**fields: object) -> InboundEmail:
    email = InboundEmail(
        sender="Ana <ana@example.com>",
        subject="Re: Disk full on db-1",
        text="db-1 is at 98%.",
        reply_text="db-1 is at 98%.",
        message_key="m1@mail.example.com",
        thread_keys=(),
        authenticated=True,
        attachments=(),
    )
    return replace(email, **fields)  # type: ignore[arg-type]  # test override by name


@dataclass
class FakeResend:
    """Resend's Receiving API as the gateway answers it: the use case is
    tested, never the HTTP (CLAUDE.md, "Mock policy")."""

    email: InboundEmail = field(default_factory=an_email)
    files: dict[str, bytes | None] = field(default_factory=dict)
    failure: EmailUnreadable | InvalidInboundEmail | None = None
    download_failure: EmailUnreadable | None = None
    reads: list[str] = field(default_factory=list)
    downloads: list[str] = field(default_factory=list)
    # What happens elsewhere while Resend answers (another run of the job).
    meanwhile: Callable[[], object] | None = None

    def get_email(self, email_id: str) -> InboundEmail:
        self.reads.append(email_id)
        if self.meanwhile is not None:
            self.meanwhile()
        if self.failure is not None:
            raise self.failure
        return self.email

    def list_attachment_links(self, email_id: str) -> tuple[AttachmentLink, ...]:
        links = (AttachmentLink(name, f"{CDN}/{name}?s=1") for name in self.files)
        return (*links, AttachmentLink("elsewhere", "https://evil.example.com/x"))

    def download(self, url: str, *, max_bytes: int) -> bytes | None:
        self.downloads.append(url)
        if self.download_failure is not None:
            raise self.download_failure
        content = self.files[url.removeprefix(f"{CDN}/").split("?")[0]]
        return None if content is not None and len(content) > max_bytes else content


@pytest.fixture
def resend(monkeypatch: pytest.MonkeyPatch) -> FakeResend:
    fake = FakeResend()
    monkeypatch.setattr(inbound_email_gateway, "get_email", fake.get_email)
    monkeypatch.setattr(inbound_email_gateway, "list_attachment_links", fake.list_attachment_links)
    monkeypatch.setattr(inbound_email_gateway, "download", fake.download)
    return fake


@pytest.fixture
def inbox(db: None) -> Integration:
    integration = EmailIntegrationFactory.create(name="Alerts inbox", email=ALLOWED)
    # Its column is not the board's last: a task there is open.
    ColumnFactory.create(board=integration.board, name="Later", position=1000)
    return integration


def a_delivery(integration: Integration, key: str = "m1@mail.example.com") -> IntegrationDelivery:
    return IntegrationDeliveryFactory.create(
        integration=integration,
        key=key,
        extracted={
            "title": "Re: Disk full on db-1",
            "description": "",
            "group": "",
            "action": "create",
            "event": "",
            "sender": "ana@example.com",
            "email_id": EMAIL_ID,
        },
    )


def _row(delivery: IntegrationDelivery) -> tuple[str, str, str, str]:
    row = IntegrationDelivery.objects.get(pk=delivery.pk)
    return row.status, row.effect, row.reason, row.key


def _tasks(integration: Integration) -> list[Task]:
    return list(Task.objects.filter(board=integration.board).order_by("pk"))


def _groups(integration: Integration) -> dict[str, int]:
    return dict(
        IntegrationGroup.objects.filter(integration=integration).values_list("key", "task_id")
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestCreates:
    def test_makes_the_task_in_its_column_as_the_integration(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)

        [task] = _tasks(inbox)
        assert (task.title, task.column_id) == ("Disk full on db-1", inbox.column_id)
        assert task.description == "From: Ana \\<ana@example\\.com\\>\n\ndb\\-1 is at 98%\\."
        assert resend.reads == [EMAIL_ID]
        assert _row(delivery) == ("applied", "created", "", "m1@mail.example.com")
        row = IntegrationDelivery.objects.get(pk=delivery.pk)
        assert (row.task_id, row.extracted) == (task.pk, {})
        assert [entry[:2] for entry in timeline(task.pk)] == [
            ("created", Actor.integration(inbox.pk))
        ]
        assert _groups(inbox) == {"m1@mail.example.com": task.pk}

    def test_never_assigns_nor_wakes_an_agent(self, resend: FakeResend, db: None) -> None:
        trigger = ColumnFactory.create(is_trigger=True)
        inbox = EmailIntegrationFactory.create(column=trigger, email=ALLOWED)
        AgentFactory.create(
            workspace=trigger.board.workspace,
            board=trigger.board,
            webhook_url="https://agent.example.com/hook",
        )

        apply_email_delivery.execute(a_delivery(inbox).pk)

        [task] = _tasks(inbox)
        assert list(task.assignees.all()) == []
        assert WebhookDelivery.objects.count() == 0

    def test_an_email_without_a_message_id_starts_no_thread(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        resend.email = an_email(message_key="")

        apply_email_delivery.execute(a_delivery(inbox).pk)

        assert len(_tasks(inbox)) == 1
        assert _groups(inbox) == {}


@pytest.mark.integration
@pytest.mark.django_db
class TestThread:
    def test_a_reply_comments_on_the_threads_open_task_without_the_quote(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        apply_email_delivery.execute(a_delivery(inbox).pk)
        [task] = _tasks(inbox)
        resend.email = an_email(
            message_key="m2@mail.example.com",
            thread_keys=("m1@mail.example.com",),
            text="Fixed.\n\nOn Mon, Ana wrote:\n> Disk full",
            reply_text="Fixed.",
        )
        reply = a_delivery(inbox, key="m2@mail.example.com")

        apply_email_delivery.execute(reply.pk)

        assert len(_tasks(inbox)) == 1
        assert _row(reply) == ("applied", "commented", "", "m2@mail.example.com")
        assert timeline(task.pk)[-1] == (
            "comment",
            Actor.integration(inbox.pk),
            "From: Ana \\<ana@example\\.com\\>\n\nFixed\\.",
            {},
        )
        assert _groups(inbox) == {"m1@mail.example.com": task.pk, "m2@mail.example.com": task.pk}

    def test_a_reply_to_a_reply_finds_the_task_through_references(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        apply_email_delivery.execute(a_delivery(inbox).pk)
        resend.email = an_email(
            message_key="m3@x.com", thread_keys=("unknown@x.com", "m1@mail.example.com")
        )

        apply_email_delivery.execute(a_delivery(inbox, key="m3@x.com").pk)

        assert len(_tasks(inbox)) == 1

    def test_with_replies_as_new_tasks_a_reply_makes_its_own(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        inbox.email = email_json(
            EmailSettings(allowed_senders=("ana@example.com",), replies=ReplyMode.NEW)
        )
        inbox.save()
        apply_email_delivery.execute(a_delivery(inbox).pk)
        resend.email = an_email(message_key="m2@x.com", thread_keys=("m1@mail.example.com",))

        apply_email_delivery.execute(a_delivery(inbox, key="m2@x.com").pk)

        first, second = _tasks(inbox)
        assert _groups(inbox) == {"m1@mail.example.com": first.pk, "m2@x.com": second.pk}

    def test_a_reply_to_a_done_task_reopens_it(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        done = ColumnFactory.create(board=inbox.board, name="Done", position=2000)
        apply_email_delivery.execute(a_delivery(inbox).pk)
        [task] = _tasks(inbox)
        Task.objects.filter(pk=task.pk).update(column=done)
        resend.email = an_email(message_key="m2@x.com", thread_keys=("m1@mail.example.com",))
        reply = a_delivery(inbox, key="m2@x.com")

        apply_email_delivery.execute(reply.pk)

        assert Task.objects.get(pk=task.pk).column_id == inbox.column_id
        assert _row(reply)[:2] == ("applied", "reopened")

    def test_a_reply_to_a_done_task_makes_a_new_one_when_so_set(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        inbox.on_grouped_done = "new"
        inbox.save()
        done = ColumnFactory.create(board=inbox.board, name="Done", position=2000)
        apply_email_delivery.execute(a_delivery(inbox).pk)
        Task.objects.update(column=done)
        resend.email = an_email(message_key="m2@x.com", thread_keys=("m1@mail.example.com",))

        apply_email_delivery.execute(a_delivery(inbox, key="m2@x.com").pk)

        assert len(_tasks(inbox)) == 2


@pytest.mark.integration
@pytest.mark.django_db
class TestRefused:
    def test_an_unauthenticated_sender_is_rejected_with_nothing_made(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        resend.email = an_email(authenticated=False)
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)

        assert _tasks(inbox) == []
        assert _row(delivery) == ("rejected", "", NOT_AUTHENTICATED, "")
        # Kept for the log's "Allow sender", like a refusal at the door.
        assert IntegrationDelivery.objects.get(pk=delivery.pk).extracted["sender"] == (
            "ana@example.com"
        )

    def test_the_sender_is_checked_again_against_the_authenticated_from(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        # The webhook said ana@example.com; the email read from Resend is
        # someone else's.
        resend.email = an_email(sender="Eve <eve@evil.example.com>")
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)

        assert _tasks(inbox) == []
        assert _row(delivery) == ("rejected", "", SENDER_NOT_ALLOWED, "")

    def test_an_integration_turned_off_meanwhile_applies_nothing(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        Integration.objects.filter(pk=inbox.pk).update(enabled=False)
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)

        assert _tasks(inbox) == []
        assert _row(delivery)[:3] == (
            "failed",
            "",
            "The integration was turned off before this delivery was applied.",
        )

    def test_replay_on_a_board_archived_meanwhile_applies_nothing(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        board_gateway.set_archived(inbox.board_id, a_person())
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)
        apply_email_delivery.execute(delivery.pk)

        assert _tasks(inbox) == []
        assert _row(delivery)[:3] == (
            "failed",
            "",
            "The board was archived before this delivery was applied.",
        )
        assert Integration.objects.get(pk=inbox.pk).enabled is True

    def test_a_delivery_that_is_gone_raises(self, db: None, resend: FakeResend) -> None:
        with pytest.raises(DeliveryNotFound):
            apply_email_delivery.execute(0)


@pytest.mark.integration
@pytest.mark.django_db
class TestResendFailures:
    def test_a_transient_failure_fails_the_delivery_keeps_the_email_id_and_raises(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        resend.failure = EmailUnreadable(503, "", transient=True)
        delivery = a_delivery(inbox)

        with pytest.raises(EmailUnreadable):
            apply_email_delivery.execute(delivery.pk)

        assert _row(delivery) == ("failed", "", "Resend answered 503.", "m1@mail.example.com")
        assert IntegrationDelivery.objects.get(pk=delivery.pk).extracted["email_id"] == EMAIL_ID

    def test_after_a_transient_failure_running_again_applies_it(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        resend.failure = EmailUnreadable(None, "timeout", transient=True)
        delivery = a_delivery(inbox)
        with pytest.raises(EmailUnreadable):
            apply_email_delivery.execute(delivery.pk)
        resend.failure = None

        apply_email_delivery.execute(delivery.pk)

        assert len(_tasks(inbox)) == 1
        assert _row(delivery)[:3] == ("applied", "created", "")

    @pytest.mark.parametrize(
        "failure",
        [EmailUnreadable(404, "not_found", transient=False), InvalidInboundEmail()],
    )
    def test_a_permanent_failure_fails_it_for_good(
        self, inbox: Integration, resend: FakeResend, failure: Exception
    ) -> None:
        resend.failure = failure  # type: ignore[assignment]  # both kinds raised by the gateway
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)
        apply_email_delivery.execute(delivery.pk)

        assert resend.reads == [EMAIL_ID]
        assert _row(delivery)[:3] == ("failed", "", str(failure))
        assert IntegrationDelivery.objects.get(pk=delivery.pk).extracted == {}


@pytest.mark.integration
@pytest.mark.django_db
class TestAttachments:
    def _with_files(self, resend: FakeResend, **files: bytes | None) -> None:
        resend.files = dict(files)
        resend.email = an_email(
            attachments=(
                *(
                    EmailAttachment(name, f"{name}.bin", len(content or b"x"), False)
                    for name, content in files.items()
                ),
                EmailAttachment("logo", "logo.png", 10, inline=True),
            )
        )

    def test_files_become_the_tasks_attachments_and_the_rest_is_named(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        page = b"<html><script>x</script>"
        self._with_files(resend, report=PDF, shot=PNG, page=page, logo_svg=b"<svg onload=x>")
        resend.email = replace(
            resend.email,
            attachments=(
                EmailAttachment("report", "report.pdf", len(PDF), False),
                EmailAttachment("shot", "shot.png", len(PNG), False),
                # K312: HTML is kept like an upload (previewed only in a sandbox).
                EmailAttachment("page", "page.html", len(page), False),
                EmailAttachment("logo_svg", "logo.svg", 14, False),
                EmailAttachment("huge", "huge.zip", 6 * 1024 * 1024, False),
                EmailAttachment("logo", "logo.png", 10, True),
            ),
        )

        apply_email_delivery.execute(a_delivery(inbox).pk)

        [task] = _tasks(inbox)
        stored = list(
            Attachment.objects.filter(task=task)
            .order_by("filename")
            .values_list("filename", "content_type", "uploaded_by_kind", "uploaded_by_integration")
        )
        assert stored == [
            ("page.html", "text/html; charset=utf-8", "integration", inbox.pk),
            ("report.pdf", "application/pdf", "integration", inbox.pk),
            ("shot.png", "image/png", "integration", inbox.pk),
        ]
        assert task.description.endswith("\n\n2 attachments skipped \\(limit\\)\\.")
        assert resend.downloads == [
            f"{CDN}/report?s=1",
            f"{CDN}/shot?s=1",
            f"{CDN}/page?s=1",
            f"{CDN}/logo_svg?s=1",
        ]

    def test_a_link_off_resend_or_an_expired_one_is_skipped(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        resend.email = an_email(
            attachments=(
                EmailAttachment("elsewhere", "x.pdf", 10, False),
                EmailAttachment("missing", "y.pdf", 10, False),
            )
        )

        apply_email_delivery.execute(a_delivery(inbox).pk)

        [task] = _tasks(inbox)
        assert Attachment.objects.count() == 0
        assert resend.downloads == []
        assert task.description.endswith("2 attachments skipped \\(limit\\)\\.")

    def test_a_file_larger_than_it_said_is_skipped(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        resend.files = {"report": None}
        resend.email = an_email(attachments=(EmailAttachment("report", "r.pdf", 10, False),))

        apply_email_delivery.execute(a_delivery(inbox).pk)

        assert Attachment.objects.count() == 0
        assert _tasks(inbox)[0].description.endswith("1 attachment skipped \\(limit\\)\\.")

    def test_a_link_that_expired_is_skipped_but_an_outage_retries(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        self._with_files(resend, report=PDF)
        resend.download_failure = EmailUnreadable(403, "", transient=False)
        apply_email_delivery.execute(a_delivery(inbox).pk)
        assert Attachment.objects.count() == 0

        resend.download_failure = EmailUnreadable(None, "timeout", transient=True)
        other = a_delivery(inbox, key="m9@x.com")
        with pytest.raises(EmailUnreadable):
            apply_email_delivery.execute(other.pk)
        assert _row(other)[:3] == ("failed", "", "Resend could not be reached: timeout.")

    def test_a_reply_brings_its_files_to_the_threads_task(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        apply_email_delivery.execute(a_delivery(inbox).pk)
        [task] = _tasks(inbox)
        self._with_files(resend, report=PDF)
        resend.email = replace(
            resend.email, message_key="m2@x.com", thread_keys=("m1@mail.example.com",)
        )

        apply_email_delivery.execute(a_delivery(inbox, key="m2@x.com").pk)

        assert list(Attachment.objects.values_list("task_id", flat=True)) == [task.pk]

    def test_without_keep_attachments_nothing_is_downloaded(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        inbox.email = email_json(
            EmailSettings(allowed_senders=("ana@example.com",), keep_attachments=False)
        )
        inbox.save()
        self._with_files(resend, report=PDF)

        apply_email_delivery.execute(a_delivery(inbox).pk)

        assert (Attachment.objects.count(), resend.downloads) == (0, [])
        assert _tasks(inbox)[0].description.endswith("98%\\.")

    def test_without_a_storage_the_files_are_skipped(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        self._with_files(resend, report=PDF)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            apply_email_delivery.execute(a_delivery(inbox).pk)

        assert (Attachment.objects.count(), resend.downloads) == (0, [])
        assert _tasks(inbox)[0].description.endswith("1 attachment skipped \\(limit\\)\\.")


@pytest.mark.integration
@pytest.mark.django_db
class TestIdempotency:
    def test_replay_of_the_same_delivery_makes_one_task_one_attachment_and_one_read(
        self, inbox: Integration, resend: FakeResend, attachments_storage: Path
    ) -> None:
        resend.files = {"report": PDF}
        resend.email = an_email(attachments=(EmailAttachment("report", "r.pdf", len(PDF), False),))
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)
        apply_email_delivery.execute(delivery.pk)

        assert len(_tasks(inbox)) == 1
        assert Attachment.objects.count() == 1
        assert resend.reads == [EMAIL_ID]

    def test_replay_racing_a_run_that_applied_it_first_does_nothing(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        delivery = a_delivery(inbox)
        # Another run claims and applies it while this one reads the email.
        resend.meanwhile = lambda: IntegrationDelivery.objects.filter(pk=delivery.pk).update(
            status="applied", effect="created", extracted={}
        )

        apply_email_delivery.execute(delivery.pk)

        assert _tasks(inbox) == []
        assert _row(delivery)[:2] == ("applied", "created")

    def test_replay_of_a_rejected_delivery_reads_nothing_again(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        resend.email = an_email(authenticated=False)
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)
        apply_email_delivery.execute(delivery.pk)

        assert resend.reads == [EMAIL_ID]
        assert _row(delivery)[0] == "rejected"

    def test_replay_of_a_reply_comments_once(self, inbox: Integration, resend: FakeResend) -> None:
        apply_email_delivery.execute(a_delivery(inbox).pk)
        [task] = _tasks(inbox)
        resend.email = an_email(message_key="m2@x.com", thread_keys=("m1@mail.example.com",))
        reply = a_delivery(inbox, key="m2@x.com")

        apply_email_delivery.execute(reply.pk)
        apply_email_delivery.execute(reply.pk)

        assert [kind for kind, *_ in timeline(task.pk)].count("comment") == 1


def _mentions(inbox: Integration) -> str:
    """A mention of nobody and one of a real agent of the board: from an
    email, both are plain text (K115.2)."""
    agent = AgentFactory.create(workspace=inbox.board.workspace, board=inbox.board)
    return f"Ping @[x](agent:999999) and @[{agent.name}](agent:{agent.pk})"


@pytest.mark.integration
@pytest.mark.django_db
class TestMentions:
    def test_a_body_with_mentions_makes_the_task_and_records_none(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        text = _mentions(inbox)
        resend.email = an_email(text=text, reply_text=text)
        delivery = a_delivery(inbox)

        apply_email_delivery.execute(delivery.pk)

        [task] = _tasks(inbox)
        assert "agent:999999" in task.description
        [(kind, _, _, payload)] = timeline(task.pk)
        assert (kind, "mentions_added" in payload) == ("created", False)
        assert _row(delivery)[:2] == ("applied", "created")

    def test_replay_of_a_reply_with_mentions_comments_once_and_records_none(
        self, inbox: Integration, resend: FakeResend
    ) -> None:
        apply_email_delivery.execute(a_delivery(inbox).pk)
        [task] = _tasks(inbox)
        text = _mentions(inbox)
        resend.email = an_email(
            message_key="m2@x.com", thread_keys=("m1@mail.example.com",), text=text, reply_text=text
        )
        reply = a_delivery(inbox, key="m2@x.com")

        apply_email_delivery.execute(reply.pk)
        apply_email_delivery.execute(reply.pk)

        comments = [entry for entry in timeline(task.pk) if entry[0] == "comment"]
        [(_, _, comment, payload)] = comments
        assert ("agent:999999" in comment, payload) == (True, {})
        assert _row(reply)[:2] == ("applied", "commented")
