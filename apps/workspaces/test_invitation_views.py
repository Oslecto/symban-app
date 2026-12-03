"""The invite form, the pending invites and Resend / Revoke on the Members
page (K141.2)."""

import re
from typing import Any

import pytest
from django.core import mail
from django.test import Client

from apps.workspaces._invitations_helpers import (
    all_invitations,
    an_invitation,
    expire,
    reload,
)
from apps.workspaces.factories import MembershipFactory, UserFactory
from apps.workspaces.models import Invitation
from apps.workspaces.test_views import MEMBERS, Team

INVITE = "/members/invite/"


@pytest.fixture
def team(db: None, settings: Any) -> Team:
    settings.INVITATIONS_ENABLED = True
    settings.PUBLIC_BASE_URL = "https://symban.example"
    return Team()


def _invitation(team: Team, email: str = "ana@example.com") -> Invitation:
    return an_invitation(team.workspace.pk, team.owner.pk, email)


def _pending_row(html: str, invitation: Invitation) -> str:
    match = re.search(rf'<li data-invitation="{invitation.pk}".*?</li>', html, re.S)
    assert match is not None
    return match.group(0)


@pytest.mark.integration
class TestOff:
    """INVITATIONS_ENABLED is off by default, until K143."""

    @pytest.fixture(autouse=True)
    def _off(self, team: Team, settings: Any) -> None:
        settings.INVITATIONS_ENABLED = False

    def test_the_page_has_no_invite_form_or_pending_list(self, team: Team) -> None:
        _invitation(team)

        html = team.client(team.owner).get(MEMBERS).content.decode()

        assert "Invite people" not in html and "Pending invites" not in html
        assert 'action="/members/invite/"' not in html

    def test_inviting_resending_and_revoking_are_not_found(self, team: Team) -> None:
        invitation = _invitation(team)
        client = team.client(team.owner)

        responses = [
            client.post(INVITE, {"emails": "bia@example.com", "role": "member"}),
            client.post(f"/members/invitations/{invitation.pk}/resend/"),
            client.post(f"/members/invitations/{invitation.pk}/revoke/"),
        ]

        assert [r.status_code for r in responses] == [404, 404, 404]
        assert [(i.email, i.version, i.status) for i in all_invitations()] == [
            ("ana@example.com", 1, "pending")
        ]


@pytest.mark.integration
class TestMembersPage:
    def test_an_owner_invites_in_a_short_dialog_with_member_picked(self, team: Team) -> None:
        # K420: "Invite" opens a dialog (K409 prototype, request 508 default 7).
        html = team.client(team.owner).get(MEMBERS).content.decode()

        assert re.search(
            r'<button type="button" command="show-modal" commandfor="invite-dialog"[^>]*>Invite</button>',
            html,
        )
        dialog = html[html.index('<dialog id="invite-dialog"') : html.index("</dialog>")]
        assert "Invite people" in dialog
        assert 'action="/members/invite/"' in dialog
        html = dialog
        assert "They get an email with a link that works once, for 7 days." in html
        assert 'action="/members/invite/"' in html
        assert '<option value="member" selected>Member</option>' in html
        assert '<option value="owner">Owner</option>' in html
        # K437: a list of addresses, as pasted from a spreadsheet or an email.
        assert re.search(r'<label for="invite-emails"[^>]*>Emails</label>', html)
        assert re.search(r'<textarea id="invite-emails" name="emails"[^>]*required', html)
        assert "Separate them with commas, spaces or new lines. Up to 50 at a time." in html
        assert ">Send invites</button>" in html

    def test_lists_the_pending_invites_with_resend_and_revoke(self, team: Team) -> None:
        pending = _invitation(team)
        expired = _invitation(team, "old@example.com")
        expire(expired)

        html = team.client(team.owner).get(MEMBERS).content.decode()

        row = _pending_row(html, pending)
        assert "ana@example.com" in row and "Member · expires in 6\xa0days" in row
        assert f'action="/members/invitations/{pending.pk}/resend/"' in row
        assert f'action="/members/invitations/{pending.pk}/revoke/"' in row
        assert ">expired</span>" in _pending_row(html, expired)

    def test_a_member_reads_the_pending_invites_without_controls(self, team: Team) -> None:
        pending = _invitation(team)

        html = team.client(team.member).get(MEMBERS).content.decode()

        assert "Only owners can invite people, change roles or remove people." in html
        assert "ana@example.com" in _pending_row(html, pending)
        assert "Invite people" not in html and "/resend/" not in html and "/revoke/" not in html
        assert "invite-dialog" not in html

    def test_another_workspace_invites_are_not_listed(self, team: Team) -> None:
        elsewhere = MembershipFactory.create(role="owner")
        an_invitation(elsewhere.workspace_id, elsewhere.user_id, "secret@example.com")

        html = team.client(team.owner).get(MEMBERS).content.decode()

        assert "secret@example.com" not in html and "Pending invites" not in html


def _flash(page: str) -> list[str]:
    """The flash messages on the page, in order."""
    return re.findall(r'<p role="(?:status|alert)"[^>]*>(.*?)</p>', page, re.S)


@pytest.mark.integration
class TestInvite:
    def test_an_owner_invites_a_member(self, team: Team) -> None:
        response = team.client(team.owner).post(
            INVITE, {"emails": " Ana@Example.com ", "role": "member"}, follow=True
        )

        assert _flash(response.content.decode()) == ["Invite sent to ana@example.com."]
        assert [(i.email, i.role, i.status) for i in all_invitations()] == [
            ("ana@example.com", "member", "pending")
        ]

    def test_an_owner_invites_a_pasted_list(self, team: Team) -> None:
        emails = [f"p{i}@example.com" for i in range(10)]

        response = team.client(team.owner).post(
            INVITE, {"emails": ",\n".join(emails), "role": "member"}, follow=True
        )

        assert _flash(response.content.decode()) == [f"Invite sent to {', '.join(emails)}."]
        assert [i.email for i in all_invitations()] == emails

    def test_a_mixed_list_answers_each_address(self, team: Team, settings: Any) -> None:
        settings.INVITATION_OWNER_MAX_PER_HOUR = 2
        _invitation(team, "pat@example.com")
        member_email = team.member.email.upper()

        response = team.client(team.owner).post(
            INVITE,
            {
                "emails": f"new@example.com; nope, {member_email} pat@example.com "
                "new@example.com\nlate1@example.com late2@example.com",
                "role": "member",
            },
            follow=True,
        )

        page = response.content.decode()
        assert _flash(page) == [
            "Invite sent to new@example.com, late1@example.com.",
            f"Already in this workspace: {team.member.email.lower()}.",
            "Already invited, not sent again: pat@example.com. Resend sends a new link; to change the role, revoke and invite again.",
            "Not an email address: nope.",
            "Not sent, too many invites recently. Try again later: late2@example.com.",
        ]
        assert page.count('role="alert"') == 2
        assert [i.email for i in all_invitations()] == [
            "pat@example.com",
            "new@example.com",
            "late1@example.com",
        ]

    def test_idempotent_posting_the_same_list_again_sends_nothing(
        self, team: Team, django_capture_on_commit_callbacks: Any
    ) -> None:
        client = team.client(team.owner)
        data = {"emails": "ana@example.com bia@example.com", "role": "member"}
        with django_capture_on_commit_callbacks(execute=True):
            client.post(INVITE, data, follow=True)
        sent = len(mail.outbox)

        with django_capture_on_commit_callbacks(execute=True):
            again = client.post(INVITE, data, follow=True)

        assert sent == 2
        assert _flash(again.content.decode()) == [
            "Already invited, not sent again: ana@example.com, bia@example.com. "
            "Resend sends a new link; to change the role, revoke and invite again."
        ]
        assert [(i.email, i.version) for i in all_invitations()] == [
            ("ana@example.com", 1),
            ("bia@example.com", 1),
        ]
        assert len(mail.outbox) == sent

    def test_answers_the_same_whether_the_email_has_an_account(self, team: Team) -> None:
        UserFactory.create(email="known@example.com")
        client = team.client(team.owner)

        answers = [
            client.post(INVITE, {"emails": email, "role": "member"}, follow=True)
            for email in ("known@example.com", "nobody@example.com")
        ]

        assert [r.redirect_chain for r in answers] == [[(MEMBERS, 302)], [(MEMBERS, 302)]]
        assert _flash(answers[0].content.decode()) == ["Invite sent to known@example.com."]
        assert _flash(answers[1].content.decode()) == ["Invite sent to nobody@example.com."]

    def test_an_owner_may_invite_owners(self, team: Team) -> None:
        team.client(team.owner).post(
            INVITE, {"emails": "ana@example.com\nbia@example.com", "role": "owner"}
        )

        assert [i.role for i in all_invitations()] == ["owner", "owner"]

    @pytest.mark.parametrize(
        ("data", "error"),
        [
            (
                {"emails": "a@b.co", "role": "admin"},
                "Paste email addresses and pick Member or Owner.",
            ),
            ({"emails": "", "role": "member"}, "Paste email addresses and pick Member or Owner."),
            ({"emails": " , ;", "role": "member"}, "Enter the email addresses to invite."),
            (
                {"emails": " ".join(f"p{i}@x.com" for i in range(51)), "role": "member"},
                "Paste at most 50 addresses at a time.",
            ),
        ],
    )
    def test_bad_input_invites_nobody(self, team: Team, data: dict[str, str], error: str) -> None:
        response = team.client(team.owner).post(INVITE, data, follow=True)

        assert _flash(response.content.decode()) == [error]
        assert all_invitations() == []

    def test_a_member_is_forbidden(self, team: Team) -> None:
        response = team.client(team.member).post(
            INVITE, {"emails": "ana@example.com", "role": "member"}
        )

        assert response.status_code == 403
        assert all_invitations() == []

    def test_needs_a_csrf_token(self, team: Team) -> None:
        client = Client(enforce_csrf_checks=True)
        client.force_login(team.owner)

        response = client.post(INVITE, {"emails": "ana@example.com", "role": "member"})

        assert response.status_code == 403
        assert all_invitations() == []

    def test_only_post(self, team: Team) -> None:
        assert team.client(team.owner).get(INVITE).status_code == 405


@pytest.mark.integration
class TestResendAndRevoke:
    def test_an_owner_resends(self, team: Team) -> None:
        invitation = _invitation(team)

        response = team.client(team.owner).post(
            f"/members/invitations/{invitation.pk}/resend/", follow=True
        )

        assert "New invite sent to ana@example.com. The old link no longer works." in (
            response.content.decode()
        )
        assert reload(invitation).version == 2

    def test_past_the_limit_resend_is_told_and_the_link_stays(
        self, team: Team, settings: Any
    ) -> None:
        settings.INVITATION_OWNER_MAX_PER_HOUR = 1
        invitation = _invitation(team)
        client = team.client(team.owner)
        first = client.post(f"/members/invitations/{invitation.pk}/resend/", follow=True)
        assert "New invite sent to ana@example.com." in first.content.decode()
        sent = len(mail.outbox)

        response = client.post(f"/members/invitations/{invitation.pk}/resend/", follow=True)

        assert "Too many invitations were sent recently. Try again later." in (
            response.content.decode()
        )
        assert reload(invitation).version == 2
        assert len(mail.outbox) == sent

    def test_an_owner_revokes(self, team: Team) -> None:
        invitation = _invitation(team)

        response = team.client(team.owner).post(
            f"/members/invitations/{invitation.pk}/revoke/", follow=True
        )

        html = response.content.decode()
        assert "Invite to ana@example.com revoked." in html
        assert reload(invitation).status == "revoked"
        assert f'data-invitation="{invitation.pk}"' not in html

    @pytest.mark.parametrize("action", ["resend", "revoke"])
    def test_a_member_is_forbidden(self, team: Team, action: str) -> None:
        invitation = _invitation(team)

        response = team.client(team.member).post(f"/members/invitations/{invitation.pk}/{action}/")

        assert response.status_code == 403
        assert (reload(invitation).version, reload(invitation).status) == (1, "pending")

    @pytest.mark.parametrize("action", ["resend", "revoke"])
    def test_another_workspace_invitation_is_not_found(self, team: Team, action: str) -> None:
        elsewhere = MembershipFactory.create(role="owner")
        theirs = an_invitation(elsewhere.workspace_id, elsewhere.user_id)

        response = team.client(team.owner).post(f"/members/invitations/{theirs.pk}/{action}/")

        assert response.status_code == 404
        assert (reload(theirs).version, reload(theirs).status) == (1, "pending")

    @pytest.mark.parametrize("action", ["resend", "revoke"])
    def test_only_post(self, team: Team, action: str) -> None:
        invitation = _invitation(team)

        response = team.client(team.owner).get(f"/members/invitations/{invitation.pk}/{action}/")

        assert response.status_code == 405
