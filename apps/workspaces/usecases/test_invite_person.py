import json
import re
from datetime import timedelta
from typing import Any

import pytest
from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import now
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.agents.domain.actors import Actor
from apps.dispatches.domain.events import DispatchEvent, SubjectKind, change_event_id
from apps.workspaces._invitations_helpers import (
    age_sends,
    all_invitations,
    an_invitation,
    jobs,
    reload,
    token_of,
)
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import BlankInviteEmail, NotAnOwner, TooManyInviteEmails
from apps.workspaces.domain.invitations import (
    INVITATION_LIFETIME,
    InviteOutcome,
    InviteResult,
)
from apps.workspaces.factories import MembershipFactory, UserFactory
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.usecases import invite_person


@pytest.fixture
def ws(db: None) -> People:
    return People()


def _shape(sql: str) -> str:
    """A statement without its values, ids, timestamps or savepoint names."""
    return re.sub(r"'[^']*'|\b\d+\b|\"s\d+_x\d+\"", "?", sql)


INVITED, MEMBER, PENDING, INVALID, LIMITED = (
    InviteOutcome.INVITED,
    InviteOutcome.MEMBER,
    InviteOutcome.PENDING,
    InviteOutcome.INVALID,
    InviteOutcome.LIMITED,
)


def _outcomes(results: tuple[InviteResult, ...]) -> list[tuple[str, InviteOutcome]]:
    return [(r.email, r.outcome) for r in results]


def _rows() -> list[tuple[int, str, int, str]]:
    return [(r.pk, r.email, r.version, r.token_hash) for r in all_invitations()]


@pytest.mark.integration
class TestInvitePerson:
    def test_stores_a_pending_member_invitation_and_queues_its_email(
        self, ws: People, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        before = now()

        with django_capture_on_commit_callbacks() as callbacks:
            results = invite_person.execute(ws.id, " Ana@Example.com ", actor=ws.owner)

        [row] = all_invitations()
        assert _outcomes(results) == [("ana@example.com", INVITED)]
        assert row.email == "ana@example.com"
        assert (row.workspace_id, row.role, row.status, row.invited_by_id) == (
            ws.id,
            "member",
            "pending",
            ws.owner.id,
        )
        assert before + INVITATION_LIFETIME <= row.expires_at <= now() + INVITATION_LIFETIME
        assert jobs(callbacks) == 1

    def test_invites_every_address_of_a_pasted_list(
        self, ws: People, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        emails = [f"p{i}@example.com" for i in range(10)]

        with django_capture_on_commit_callbacks() as callbacks:
            results = invite_person.execute(
                ws.id, ", ".join(emails[:5]) + "\n" + "; ".join(emails[5:]), actor=ws.owner
            )

        assert _outcomes(results) == [(e, INVITED) for e in emails]
        assert [r.email for r in all_invitations()] == emails
        assert jobs(callbacks) == 10
        assert [e for e, _ in ws.events()] == ["invitation.sent"] * 10

    def test_an_owner_may_invite_owners(self, ws: People) -> None:
        invite_person.execute(ws.id, "ana@example.com bia@example.com", Role.OWNER, actor=ws.owner)

        assert [r.role for r in all_invitations()] == ["owner", "owner"]

    def test_publishes_the_invitation_without_the_email(self, ws: People) -> None:
        invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)

        [row] = all_invitations()
        [delivery] = ws.rows()
        change = delivery.payload["change"]
        assert (delivery.event, change["subject"], change["revision"], change["details"]) == (
            "invitation.sent",
            {"kind": "invitation", "id": row.pk, "name": "Member invitation"},
            1,
            {"role": "member"},
        )
        assert delivery.payload["actor"]["id"] == ws.owner.id
        assert delivery.event_id == change_event_id(
            DispatchEvent.INVITATION_SENT, SubjectKind.INVITATION, row.pk, 1
        )
        assert "ana@example.com" not in json.dumps(delivery.payload)

    def test_does_the_same_work_whether_the_email_has_an_account(
        self, ws: People, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        # No enumeration: only this workspace's members (whom the owner
        # sees on the same page) are told apart, never other accounts.
        UserFactory.create(email="known@example.com")
        work = []
        for email in ("known@example.com", "nobody@example.com"):
            with (
                CaptureQueriesContext(connection) as queries,
                django_capture_on_commit_callbacks() as callbacks,
            ):
                results = invite_person.execute(ws.id, email, actor=ws.owner)
            work.append(([_shape(q["sql"]) for q in queries], jobs(callbacks), _outcomes(results)))

        assert work[0][:2] == work[1][:2]
        assert [w[2] for w in work] == [
            [("known@example.com", INVITED)],
            [("nobody@example.com", INVITED)],
        ]
        assert [r.email for r in all_invitations()] == ["known@example.com", "nobody@example.com"]

    def test_answers_each_address_of_a_mixed_list_without_failing_the_rest(
        self, ws: People, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        MembershipFactory.create(
            workspace_id=ws.id, user=UserFactory.create(email="Mia.Member@Example.com")
        )
        pending = an_invitation(ws.id, ws.owner.id, "pat@example.com")
        old_token = token_of(pending)

        with django_capture_on_commit_callbacks() as callbacks:
            results = invite_person.execute(
                ws.id,
                "new@example.com, not-an-email; MIA.member@example.com\n"
                "pat@example.com new@example.com",
                Role.OWNER,
                actor=ws.owner,
            )

        assert _outcomes(results) == [
            ("new@example.com", INVITED),
            ("not-an-email", INVALID),
            ("mia.member@example.com", MEMBER),
            ("pat@example.com", PENDING),
        ]
        assert [(r.email, r.role, r.version) for r in all_invitations()] == [
            ("pat@example.com", "member", 1),
            ("new@example.com", "owner", 1),
        ]
        # The pending invite is reported, not resent: same link, no email.
        assert token_of(reload(pending)) == old_token
        assert jobs(callbacks) == 1
        assert [e for e, _ in ws.events()] == ["invitation.sent"]

    def test_idempotent_pasting_the_same_list_again_sends_nothing(
        self,
        ws: People,
        settings: Any,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        _tight(settings)
        text = "ana@example.com, bia@example.com, nope"
        with django_capture_on_commit_callbacks(execute=True):
            first = invite_person.execute(ws.id, text, actor=ws.owner)
        rows, sent, events = _rows(), len(mail.outbox), ws.events()

        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            again = invite_person.execute(ws.id, text, actor=ws.owner)

        assert _outcomes(first) == [
            ("ana@example.com", INVITED),
            ("bia@example.com", INVITED),
            ("nope", INVALID),
        ]
        assert _outcomes(again) == [
            ("ana@example.com", PENDING),
            ("bia@example.com", PENDING),
            ("nope", INVALID),
        ]
        assert sent == 2
        assert (_rows(), len(mail.outbox), ws.events()) == (rows, sent, events)
        assert jobs(callbacks) == 0

    def test_a_revoked_invitation_does_not_block_a_new_one(self, ws: People) -> None:
        old = an_invitation(ws.id, ws.owner.id)
        invitation_gateway.revoke(old.pk)

        results = invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)

        assert _outcomes(results) == [("ana@example.com", INVITED)]
        assert [(r.pk == old.pk, r.status) for r in all_invitations()] == [
            (True, "revoked"),
            (False, "pending"),
        ]
        assert reload(old).version == 1

    @pytest.mark.parametrize("who", ["member", "agent", "stranger"])
    def test_only_an_owner_of_the_workspace_invites(
        self,
        ws: People,
        who: str,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        actors: dict[str, Any] = {
            "member": lambda: ws.member,
            "agent": lambda: Actor.agent(ws.owner.id),
            "stranger": lambda: Actor.person(MembershipFactory.create(role="owner").user_id),
        }
        actor = actors[who]()

        with django_capture_on_commit_callbacks() as callbacks, pytest.raises(NotAnOwner):
            invite_person.execute(ws.id, "ana@example.com, bia@example.com", actor=actor)

        assert all_invitations() == []
        assert (callbacks, ws.rows()) == ([], [])

    def test_rejects_a_blank_list(self, ws: People) -> None:
        with pytest.raises(BlankInviteEmail):
            invite_person.execute(ws.id, " ,  \n", actor=ws.owner)

        assert all_invitations() == []

    def test_rejects_a_list_past_the_cap_and_invites_nobody(self, ws: People) -> None:
        text = " ".join(f"p{i}@example.com" for i in range(51))

        with pytest.raises(TooManyInviteEmails):
            invite_person.execute(ws.id, text, actor=ws.owner)

        assert (all_invitations(), ws.rows()) == ([], [])


def _tight(settings: Any, **limits: int) -> None:
    """One cap under test, the others out of the way. Invitations on, so a
    queued job would really send (the dev cluster runs jobs inline)."""
    settings.INVITATIONS_ENABLED = True
    settings.INVITATION_OWNER_MAX_PER_HOUR = limits.get("owner_hour", 100)
    settings.INVITATION_OWNER_MAX_PER_DAY = limits.get("owner_day", 100)
    settings.INVITATION_WORKSPACE_MAX_PER_HOUR = limits.get("workspace_hour", 100)
    settings.INVITATION_WORKSPACE_MAX_PER_DAY = limits.get("workspace_day", 100)


@pytest.mark.integration
class TestInviteQuota:
    def test_past_the_owner_hourly_cap_the_rest_of_the_list_is_not_sent(
        self,
        ws: People,
        settings: Any,
        django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks,
    ) -> None:
        _tight(settings, owner_hour=2)

        with django_capture_on_commit_callbacks(execute=True) as callbacks:
            results = invite_person.execute(
                ws.id, "ana@example.com bad bia@example.com caio@example.com", actor=ws.owner
            )

        assert _outcomes(results) == [
            ("ana@example.com", INVITED),
            ("bad", INVALID),
            ("bia@example.com", INVITED),
            ("caio@example.com", LIMITED),
        ]
        assert [i.email for i in all_invitations()] == ["ana@example.com", "bia@example.com"]
        assert jobs(callbacks) == 2
        assert len(mail.outbox) == 2

    def test_a_pending_or_member_address_spends_no_quota(self, ws: People, settings: Any) -> None:
        _tight(settings, owner_hour=1)
        an_invitation(ws.id, ws.owner.id, "pat@example.com")

        results = invite_person.execute(ws.id, "pat@example.com, ana@example.com", actor=ws.owner)

        assert _outcomes(results) == [("pat@example.com", PENDING), ("ana@example.com", INVITED)]

    def test_past_the_workspace_hourly_cap_nothing_is_sent(self, ws: People, settings: Any) -> None:
        _tight(settings, workspace_hour=1)
        invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)
        other = Actor.person(MembershipFactory.create(workspace_id=ws.id, role="owner").user_id)

        results = invite_person.execute(ws.id, "bia@example.com", actor=other)

        assert _outcomes(results) == [("bia@example.com", LIMITED)]
        assert [i.email for i in all_invitations()] == ["ana@example.com"]

    def test_past_the_owner_daily_cap_nothing_is_sent(self, ws: People, settings: Any) -> None:
        _tight(settings, owner_day=1)
        invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)

        results = invite_person.execute(ws.id, "bia@example.com", actor=ws.owner)

        assert _outcomes(results) == [("bia@example.com", LIMITED)]
        assert [i.email for i in all_invitations()] == ["ana@example.com"]

    def test_a_send_older_than_an_hour_does_not_count_against_the_hour(
        self, ws: People, settings: Any
    ) -> None:
        _tight(settings, owner_hour=1)
        invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)
        age_sends(ws.id, by=timedelta(hours=1, seconds=1))

        invite_person.execute(ws.id, "bia@example.com", actor=ws.owner)

        assert [i.email for i in all_invitations()] == ["ana@example.com", "bia@example.com"]

    def test_a_send_older_than_a_day_does_not_count_against_the_day(
        self, ws: People, settings: Any
    ) -> None:
        _tight(settings, owner_day=1)
        invite_person.execute(ws.id, "ana@example.com", actor=ws.owner)
        age_sends(ws.id, by=timedelta(days=1, seconds=1))

        invite_person.execute(ws.id, "bia@example.com", actor=ws.owner)

        assert [i.email for i in all_invitations()] == ["ana@example.com", "bia@example.com"]
