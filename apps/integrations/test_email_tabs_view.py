"""Email to a board in the Integrations area (K136.3, K140 prototype screen
4): "New integration" makes an email address, and an email integration has
its Address, Senders, Rules and Deliveries tabs. Thin views over the use
cases the MCP tools call (create_integration, update_integration,
list_integration_deliveries); creating and changing the address stays
UI-only (issue_email_address). Nothing about Resend's quota is shown
(approval #55).
"""

import re
import secrets
from typing import Any

import pytest
from django.test import Client
from django.urls import reverse

from apps.boards.factories import ColumnFactory
from apps.integrations._delivery_helpers import rejected_email
from apps.integrations._email_helpers import INBOUND_SETTINGS
from apps.integrations.domain.email import (
    ADDRESS_ALPHABET,
    ADDRESS_TOKEN_LENGTH,
    EmailSettings,
    ReplyMode,
    email_json,
)
from apps.integrations.domain.email_content import NOT_AUTHENTICATED, SENDER_NOT_ALLOWED
from apps.integrations.factories import (
    EmailIntegrationFactory,
    FormIntegrationFactory,
    IntegrationDeliveryFactory,
)
from apps.integrations.models import Integration
from apps.workspaces.factories import MembershipFactory


def _member_of(integration: Integration, **client_options: Any) -> Client:
    client = Client(**client_options)
    client.force_login(MembershipFactory.create(workspace=integration.board.workspace).user)
    return client


def _detail(integration: Integration, tab: str) -> str:
    return (
        f"{reverse('integrations:detail', args=[integration.board_id, integration.pk])}?tab={tab}"
    )


def _text(response: Any) -> str:
    return response.content.decode()


def _inbox(**settings: Any) -> Integration:
    """An email integration with an address of its own and `settings`."""
    token = "".join(secrets.choice(ADDRESS_ALPHABET) for _ in range(ADDRESS_TOKEN_LENGTH))
    return EmailIntegrationFactory.create(
        address_token=token, email=email_json(EmailSettings(**settings))
    )


def _stored(integration: Integration) -> dict[str, Any]:
    integration.refresh_from_db()
    return integration.email


@pytest.mark.integration
@pytest.mark.django_db
class TestNewEmailIntegration:
    def test_the_dialog_offers_an_email_address(self) -> None:
        column = ColumnFactory.create()
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        page = _text(
            client.get(reverse("integrations:board", args=[column.board_id]), {"new": "1"})
        )

        email = re.search(r'<input type="radio" name="kind" value="email"[^>]*>', page)
        assert email is not None
        assert "disabled" not in email.group(0)
        assert "Coming soon" not in page

    def test_creates_an_email_integration_and_opens_its_address_tab(self) -> None:
        column = ColumnFactory.create(name="Backlog")
        client = Client()
        client.force_login(MembershipFactory.create(workspace=column.board.workspace).user)

        response = client.post(
            reverse("integrations:board", args=[column.board_id]),
            {"kind": "email", "preset": "sentry", "name": "Ops inbox", "column_id": column.pk},
            follow=True,
        )

        inbox = Integration.objects.get(board=column.board)
        page = _text(response)
        assert (inbox.preset, inbox.name, inbox.column_id) == ("email", "Ops inbox", column.pk)
        assert inbox.address_token == ""
        assert inbox.email == email_json(EmailSettings())
        assert response.redirect_chain[-1][0] == _detail(inbox, "address")
        assert "Ops inbox created. Create its address, then choose who can send." in page
        assert "Create address" in page
        assert "Needs address" in page

    def test_an_error_keeps_the_email_kind_picked(self) -> None:
        taken = _inbox()

        response = _member_of(taken).post(
            reverse("integrations:board", args=[taken.board_id]),
            {"kind": "email", "name": taken.name.upper(), "column_id": taken.column_id},
        )

        page = _text(response)
        assert response.status_code == 422
        assert re.search(r'name="kind" value="email"[^>]*checked', page)
        assert not re.search(r'name="kind" value="tool"[^>]*checked', page)


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailTabs:
    @pytest.mark.parametrize("tab", ["", "connect", "mapping", "form", "share"])
    def test_its_page_opens_on_the_address_tab(self, tab: str) -> None:
        inbox = _inbox()

        page = _text(_member_of(inbox).get(_detail(inbox, tab)))

        assert re.search(r'\?tab=address" aria-current="page"', page)
        nav = re.search(r"<nav aria-label=\"[^\"]* settings\".*?</nav>", page, re.S)
        assert nav is not None
        tabs = re.findall(r'\?tab=(\w+)"', nav.group(0))
        assert tabs == ["address", "senders", "rules", "deliveries"]

    @pytest.mark.parametrize("tab", ["address", "senders", "rules", "deliveries"])
    def test_says_when_this_server_receives_no_email(self, tab: str, settings: Any) -> None:
        settings.RESEND_INBOUND_API_KEY = ""
        settings.RESEND_INBOUND_WEBHOOK_SECRET = ""
        inbox = _inbox(allowed_senders=("ana@example.com",))

        page = _text(_member_of(inbox).get(_detail(inbox, tab)))

        assert 'id="email-receiving-off"' in page
        assert "This server receives no email yet." in page
        assert "RESEND_INBOUND_API_KEY" in page
        assert "quota" not in page.lower()

    @pytest.mark.parametrize("tab", ["address", "senders", "rules", "deliveries"])
    def test_no_notice_when_receiving_is_on_and_never_a_quota(
        self, tab: str, settings: Any
    ) -> None:
        for name, value in INBOUND_SETTINGS.items():
            setattr(settings, name, value)
        inbox = _inbox(allowed_senders=("ana@example.com",))

        page = _text(_member_of(inbox).get(_detail(inbox, tab)))

        assert 'id="email-receiving-off"' not in page
        assert "quota" not in page.lower()
        assert "a day" not in page

    def test_the_address_tab_says_nobody_can_send_yet(self) -> None:
        inbox = _inbox()

        page = _text(_member_of(inbox).get(_detail(inbox, "address")))

        assert re.search(r"Nobody can send yet\..*?\?tab=senders", page, re.S)

    def test_the_address_tab_names_who_can_send(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com", "@acme.com"))

        page = _text(_member_of(inbox).get(_detail(inbox, "address")))

        assert "Nobody can send yet." not in page
        assert "2 allowed senders" in page


@pytest.mark.integration
@pytest.mark.django_db
class TestSendersTab:
    def test_shows_the_allowed_senders_one_per_line(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com", "@acme.com"))

        page = _text(_member_of(inbox).get(_detail(inbox, "senders")))

        assert re.search(r'name="who" value="list"[^>]*checked', page)
        assert not re.search(r'name="who" value="any"[^>]*checked', page)
        assert re.search(
            r'<textarea[^>]*name="allowed_senders"[^>]*>ana@example.com\n@acme.com<', page
        )
        assert 'id="senders-nobody"' not in page
        assert 'id="senders-anyone"' not in page

    @pytest.mark.parametrize("settings", [{}, {"accept_any": True}])
    def test_names_the_check_the_worker_makes_dkim_or_dmarc(self, settings: Any) -> None:
        inbox = _inbox(**settings)

        page = _text(_member_of(inbox).get(_detail(inbox, "senders")))

        assert "DKIM" in page
        assert "DMARC" in page
        # As a word: a CSRF token on the page can hold "SPF" by chance (K170).
        assert re.search(r"\bSPF\b", page) is None

    def test_an_empty_list_warns_that_nobody_can_send(self) -> None:
        inbox = _inbox()

        page = _text(_member_of(inbox).get(_detail(inbox, "senders")))

        assert re.search(r'id="senders-nobody"[^>]*>.*?Nobody can send yet\.', page, re.S)

    def test_anyone_warns_that_anyone_with_the_address_can_send(self) -> None:
        inbox = _inbox(accept_any=True)

        page = _text(_member_of(inbox).get(_detail(inbox, "senders")))

        assert re.search(r'name="who" value="any"[^>]*checked', page)
        assert re.search(r'id="senders-anyone"[^>]*>.*?Anyone who has the address', page, re.S)
        assert 'id="senders-nobody"' not in page

    def test_saves_the_listed_senders(self) -> None:
        inbox = _inbox(accept_any=True)

        response = _member_of(inbox).post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {
                "who": "list",
                "allowed_senders": " Ana@Example.com\n\n@acme.com\r\nana@example.com\n",
            },
            follow=True,
        )

        assert response.redirect_chain[-1][0] == _detail(inbox, "senders")
        assert "Senders saved." in _text(response)
        assert _stored(inbox) == email_json(
            EmailSettings(allowed_senders=("ana@example.com", "@acme.com"), accept_any=False)
        )

    def test_anyone_keeps_the_list_for_later(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))

        _member_of(inbox).post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {"who": "any", "allowed_senders": "ana@example.com"},
        )

        assert _stored(inbox) == email_json(
            EmailSettings(allowed_senders=("ana@example.com",), accept_any=True)
        )

    def test_a_sender_that_is_not_an_address_keeps_what_was_typed(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))

        response = _member_of(inbox).post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {"who": "list", "allowed_senders": "ana@example.com\nnot an address"},
        )

        page = _text(response)
        assert response.status_code == 422
        assert re.search(r'role="alert"[^>]*>Each allowed sender is an address', page)
        assert "ana@example.com\nnot an address</textarea>" in page
        assert _stored(inbox)["allowed_senders"] == ["ana@example.com"]

    def test_who_must_be_list_or_any(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))

        response = _member_of(inbox).post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {"who": "everyone", "allowed_senders": ""},
        )

        assert response.status_code == 422
        assert _stored(inbox)["allowed_senders"] == ["ana@example.com"]

    def test_another_workspaces_integration_is_404(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        stranger = _member_of(_inbox())

        response = stranger.post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {"who": "any", "allowed_senders": ""},
        )

        assert response.status_code == 404
        assert _stored(inbox)["accept_any"] is False

    def test_another_preset_has_no_senders(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:email_senders", args=[form.pk]),
            {"who": "any", "allowed_senders": ""},
        )

        assert response.status_code == 404

    def test_refuses_a_post_without_its_csrf_token(self) -> None:
        inbox = _inbox()

        response = _member_of(inbox, enforce_csrf_checks=True).post(
            reverse("integrations:email_senders", args=[inbox.pk]),
            {"who": "any", "allowed_senders": ""},
        )

        assert response.status_code == 403
        assert _stored(inbox)["accept_any"] is False


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailRulesTab:
    def test_describes_the_fixed_mapping_and_shows_the_rules(self) -> None:
        inbox = _inbox(replies=ReplyMode.NEW, keep_attachments=False)

        page = _text(_member_of(inbox).get(_detail(inbox, "rules")))

        assert "Subject → title" in page
        assert re.search(r'name="column_id"', page)
        assert re.search(r'name="replies" value="new"[^>]*checked', page)
        assert not re.search(r'name="replies" value="comment"[^>]*checked', page)
        assert re.search(r'name="on_grouped_done" value="reopen"[^>]*checked', page)
        assert re.search(r'name="keep_attachments"', page)
        assert not re.search(r'name="keep_attachments"[^>]*checked', page)
        assert 'name="rule:' not in page

    def test_saves_column_replies_done_task_and_attachments(self) -> None:
        inbox = _inbox()
        triage = ColumnFactory.create(board=inbox.board, name="Triage")

        response = _member_of(inbox).post(
            reverse("integrations:email_rules", args=[inbox.pk]),
            {"column_id": triage.pk, "replies": "new", "on_grouped_done": "new"},
            follow=True,
        )

        inbox.refresh_from_db()
        assert response.redirect_chain[-1][0] == _detail(inbox, "rules")
        assert "Rules saved." in _text(response)
        assert (inbox.column_id, inbox.on_grouped_done) == (triage.pk, "new")
        assert inbox.email == email_json(
            EmailSettings(replies=ReplyMode.NEW, keep_attachments=False)
        )

    def test_a_column_of_another_board_is_refused(self) -> None:
        inbox = _inbox()
        before = inbox.column_id

        response = _member_of(inbox).post(
            reverse("integrations:email_rules", args=[inbox.pk]),
            {
                "column_id": ColumnFactory.create().pk,
                "replies": "comment",
                "on_grouped_done": "reopen",
                "keep_attachments": "on",
            },
        )

        inbox.refresh_from_db()
        assert response.status_code == 422
        assert 'id="rules-error"' in _text(response)
        assert inbox.column_id == before

    def test_replies_must_be_comment_or_new(self) -> None:
        inbox = _inbox()

        response = _member_of(inbox).post(
            reverse("integrations:email_rules", args=[inbox.pk]),
            {"column_id": inbox.column_id, "replies": "forward", "on_grouped_done": "reopen"},
        )

        assert response.status_code == 422
        assert _stored(inbox)["replies"] == "comment"

    def test_another_preset_is_404(self) -> None:
        form = FormIntegrationFactory.create()

        response = _member_of(form).post(
            reverse("integrations:email_rules", args=[form.pk]),
            {"column_id": form.column_id, "replies": "new", "on_grouped_done": "new"},
        )

        assert response.status_code == 404

    def test_another_workspaces_integration_is_404(self) -> None:
        inbox = _inbox()
        stranger = _member_of(_inbox())

        response = stranger.post(
            reverse("integrations:email_rules", args=[inbox.pk]),
            {"column_id": inbox.column_id, "replies": "new", "on_grouped_done": "new"},
        )

        assert response.status_code == 404
        assert _stored(inbox)["replies"] == "comment"


@pytest.mark.integration
@pytest.mark.django_db
class TestEmailDeliveries:
    def test_a_sender_not_allowed_offers_allow_sender(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        refused = rejected_email(inbox, "bob@acme.com", subject="Disk full on db-1")

        page = _text(_member_of(inbox).get(_detail(inbox, "deliveries")))

        row = re.search(
            r"<tr>\s*<td[^>]*>[^<]*</td>\s*<td>[^<]*<span[^>]*>bob@acme.com.*?</tr>", page, re.S
        )
        assert row is not None
        assert "Disk full on db-1" in row.group(0)
        assert SENDER_NOT_ALLOWED in row.group(0)
        assert re.search(
            r'<form method="post" action="'
            + re.escape(reverse("integrations:allow_sender", args=[inbox.pk]))
            + rf'".*?name="delivery_id" value="{refused.pk}".*?Allow sender</button>',
            row.group(0),
            re.S,
        )

    def test_an_unverified_sender_gets_no_allow_sender(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        rejected_email(inbox, "ana@example.com", reason=NOT_AUTHENTICATED)

        page = _text(_member_of(inbox).get(_detail(inbox, "deliveries")))

        assert NOT_AUTHENTICATED in page
        assert "Allow sender" not in page

    def test_a_sender_allowed_since_gets_no_allow_sender(self) -> None:
        inbox = _inbox(allowed_senders=("@acme.com",))
        rejected_email(inbox, "bob@acme.com")

        page = _text(_member_of(inbox).get(_detail(inbox, "deliveries")))

        assert "bob@acme.com" in page
        assert "Allow sender" not in page

    def test_a_webhooks_deliveries_keep_their_columns(self) -> None:
        delivery = IntegrationDeliveryFactory.create()

        page = _text(
            _member_of(delivery.integration).get(_detail(delivery.integration, "deliveries"))
        )

        assert '<th scope="col">From</th>' not in page

    def test_allow_sender_adds_it_to_the_list(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        refused = rejected_email(inbox, "bob@acme.com")

        response = _member_of(inbox).post(
            reverse("integrations:allow_sender", args=[inbox.pk]),
            {"delivery_id": refused.pk},
            follow=True,
        )

        page = _text(response)
        assert response.redirect_chain[-1][0] == _detail(inbox, "deliveries")
        assert "bob@acme.com can now send to this address." in page
        assert "Allow sender" not in page
        assert _stored(inbox)["allowed_senders"] == ["ana@example.com", "bob@acme.com"]

    def test_replay_allow_sender_adds_it_once(self) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        refused = rejected_email(inbox, "bob@acme.com")
        client = _member_of(inbox)
        url = reverse("integrations:allow_sender", args=[inbox.pk])

        first = client.post(url, {"delivery_id": refused.pk})
        again = client.post(url, {"delivery_id": refused.pk})

        assert (first.status_code, again.status_code) == (302, 302)
        assert _stored(inbox)["allowed_senders"] == ["ana@example.com", "bob@acme.com"]

    @pytest.mark.parametrize("reason", [NOT_AUTHENTICATED, "This integration is off."])
    def test_allow_sender_only_for_an_email_turned_away_for_its_sender(self, reason: str) -> None:
        inbox = _inbox(allowed_senders=("ana@example.com",))
        refused = rejected_email(inbox, "bob@acme.com", reason=reason)

        response = _member_of(inbox).post(
            reverse("integrations:allow_sender", args=[inbox.pk]), {"delivery_id": refused.pk}
        )

        assert response.status_code == 422
        assert re.search(
            r'id="deliveries-error"[^>]*>This delivery was not turned away for its sender\.',
            _text(response),
        )
        assert _stored(inbox)["allowed_senders"] == ["ana@example.com"]

    def test_allow_sender_ignores_a_sender_typed_in_the_post(self) -> None:
        inbox = _inbox()

        response = _member_of(inbox).post(
            reverse("integrations:allow_sender", args=[inbox.pk]), {"sender": "eve@evil.test"}
        )

        assert response.status_code == 422
        assert _stored(inbox)["allowed_senders"] == []

    def test_allow_sender_refuses_another_integrations_delivery(self) -> None:
        inbox = _inbox()
        other = rejected_email(
            EmailIntegrationFactory.create(column__board=inbox.board), "bob@acme.com"
        )

        response = _member_of(inbox).post(
            reverse("integrations:allow_sender", args=[inbox.pk]), {"delivery_id": other.pk}
        )

        assert response.status_code == 422
        assert _stored(inbox)["allowed_senders"] == []

    def test_allow_sender_of_another_workspace_is_404(self) -> None:
        inbox = _inbox()
        refused = rejected_email(inbox, "bob@acme.com")
        stranger = _member_of(_inbox())

        response = stranger.post(
            reverse("integrations:allow_sender", args=[inbox.pk]), {"delivery_id": refused.pk}
        )

        assert response.status_code == 404
        assert _stored(inbox)["allowed_senders"] == []

    def test_allow_sender_refuses_a_post_without_its_csrf_token(self) -> None:
        inbox = _inbox()
        refused = rejected_email(inbox, "bob@acme.com")

        response = _member_of(inbox, enforce_csrf_checks=True).post(
            reverse("integrations:allow_sender", args=[inbox.pk]), {"delivery_id": refused.pk}
        )

        assert response.status_code == 403
        assert _stored(inbox)["allowed_senders"] == []
