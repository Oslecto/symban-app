from datetime import timedelta
from typing import Any

import pytest
from django.utils.timezone import now

from apps.workspaces._invitations_helpers import an_invitation, reload, set_fields, token_of
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.exceptions import InvitationNotFound
from apps.workspaces.domain.invitations import INVITATION_LIFETIME, hash_token
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.models import Invitation


@pytest.fixture
def owner(db: None) -> Any:
    """An owner's membership. Any: the factory's Membership."""
    return MembershipFactory.create(role="owner")


@pytest.mark.integration
class TestCreate:
    def test_stores_a_pending_invitation_with_the_role_given(self, owner: Any) -> None:
        before = now()

        pk = invitation_gateway.create(
            owner.workspace_id, "ana@example.com", Role.MEMBER, owner.user_id, before
        )

        row = Invitation.objects.get(pk=pk)
        assert (row.workspace_id, row.email, row.role, row.scope, row.status) == (
            owner.workspace_id,
            "ana@example.com",
            "member",
            "workspace",
            "pending",
        )
        assert (row.invited_by_id, row.version, row.sent_version) == (owner.user_id, 1, 0)
        assert row.expires_at == before + INVITATION_LIFETIME

    def test_keeps_only_the_hash_of_the_link_token(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        token = token_of(row)

        assert row.token_hash == hash_token(token)
        stored = Invitation.objects.filter(pk=row.pk).values().get()
        assert token not in {str(value) for value in stored.values()}
        assert len(token) == 43

    def test_every_invitation_gets_its_own_token(self, owner: Any) -> None:
        a = an_invitation(owner.workspace_id, owner.user_id, "a@example.com")
        b = an_invitation(owner.workspace_id, owner.user_id, "b@example.com")

        assert token_of(a) != token_of(b)
        assert a.token_hash != b.token_hash


@pytest.mark.integration
class TestLink:
    def test_points_at_the_accept_route_on_the_public_url(self, owner: Any, settings: Any) -> None:
        settings.PUBLIC_BASE_URL = "https://symban.example"
        row = an_invitation(owner.workspace_id, owner.user_id)

        link = invitation_gateway.link_for(row)

        assert link == f"https://symban.example/invite/{token_of(row)}/"

    def test_is_the_same_on_every_build_of_one_version(self, owner: Any) -> None:
        # A retried send must carry the same link (Resend dedupes by key
        # and payload), and it must still open the invitation.
        row = an_invitation(owner.workspace_id, owner.user_id)

        assert invitation_gateway.link_for(row) == invitation_gateway.link_for(reload(row))

    def test_needs_the_secret_key_to_be_rebuilt(self, owner: Any, settings: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        token = token_of(row)

        settings.SECRET_KEY = (
            "another-secret-key-for-this-test-only-0123456789"  # pragma: allowlist secret
        )

        assert token_of(row) != token


@pytest.mark.integration
class TestRotate:
    def test_makes_a_new_token_version_and_expiry(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        old_token = token_of(row)
        later = now() + timedelta(days=3)

        version = invitation_gateway.rotate(row.pk, later)

        rotated = reload(row)
        assert version == rotated.version == 2
        assert rotated.token_hash == hash_token(token_of(rotated))
        assert rotated.token_hash != hash_token(old_token)
        # The role stays: Resend sends the same invitation again.
        assert (rotated.role, rotated.expires_at) == ("member", later + INVITATION_LIFETIME)


@pytest.mark.integration
class TestClaim:
    def test_only_one_run_claims_a_version(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)

        assert invitation_gateway.claim(row.pk, 1, 0) is True
        assert invitation_gateway.claim(row.pk, 1, 0) is False
        assert reload(row).sent_version == 1

    def test_a_newer_version_wins_over_a_stale_claim(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        invitation_gateway.rotate(row.pk, now())

        assert invitation_gateway.claim(row.pk, 1, 0) is False
        assert invitation_gateway.claim(row.pk, 2, 0) is True

    def test_a_revoked_invitation_is_never_claimed(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        invitation_gateway.revoke(row.pk)

        assert invitation_gateway.claim(row.pk, 1, 0) is False

    def test_release_gives_the_claim_back(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        invitation_gateway.claim(row.pk, 1, 0)

        invitation_gateway.release(row.pk, 1, 0)

        assert reload(row).sent_version == 0
        assert invitation_gateway.claim(row.pk, 1, 0) is True

    def test_release_leaves_a_newer_claim_alone(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        invitation_gateway.rotate(row.pk, now())
        invitation_gateway.claim(row.pk, 2, 0)

        invitation_gateway.release(row.pk, 1, 0)

        assert reload(row).sent_version == 2


@pytest.mark.integration
class TestReads:
    def test_get_in_workspace_hides_another_workspace(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        other = WorkspaceFactory.create()

        assert invitation_gateway.get_in_workspace(owner.workspace_id, row.pk).pk == row.pk
        with pytest.raises(InvitationNotFound):
            invitation_gateway.get_in_workspace(other.pk, row.pk)

    def test_get_raises_for_a_missing_invitation(self, db: None) -> None:
        with pytest.raises(InvitationNotFound):
            invitation_gateway.get(999_999)

    def test_pending_emails_ignores_revoked_other_workspaces_and_unasked(self, owner: Any) -> None:
        revoked = an_invitation(owner.workspace_id, owner.user_id)
        invitation_gateway.revoke(revoked.pk)
        elsewhere = MembershipFactory.create(role="owner")
        an_invitation(elsewhere.workspace_id, elsewhere.user_id)
        an_invitation(owner.workspace_id, owner.user_id, "bia@example.com")
        an_invitation(owner.workspace_id, owner.user_id, "unasked@example.com")

        assert invitation_gateway.pending_emails(
            owner.workspace_id, ("ana@example.com", "bia@example.com", "caio@example.com")
        ) == frozenset({"bia@example.com"})

    def test_list_pending_is_newest_first_without_the_others(self, owner: Any) -> None:
        old = an_invitation(owner.workspace_id, owner.user_id, "old@example.com")
        new = an_invitation(owner.workspace_id, owner.user_id, "new@example.com")
        accepted = an_invitation(owner.workspace_id, owner.user_id, "in@example.com")
        set_fields(accepted, status="accepted")
        revoked = an_invitation(owner.workspace_id, owner.user_id, "no@example.com")
        invitation_gateway.revoke(revoked.pk)
        elsewhere = MembershipFactory.create(role="owner")
        an_invitation(elsewhere.workspace_id, elsewhere.user_id)

        assert [i.pk for i in invitation_gateway.list_pending(owner.workspace_id)] == [
            new.pk,
            old.pk,
        ]

    @pytest.mark.parametrize("on", [True, False])
    def test_enabled_follows_the_setting(self, settings: Any, on: bool) -> None:
        settings.INVITATIONS_ENABLED = on

        assert invitation_gateway.enabled() is on


@pytest.mark.integration
class TestFindUsableAndTake:
    """The accept page's lookups (K141.3): only a pending, unexpired
    invitation whose current link carries the token."""

    def test_finds_the_pending_invitation_of_the_token(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)

        found = invitation_gateway.find_usable(token_of(row), now())

        assert found is not None
        assert (found.pk, found.workspace.pk, found.invited_by) == (
            row.pk,
            owner.workspace_id,
            owner.user,
        )

    def test_expires_at_its_expiry(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)

        assert invitation_gateway.find_usable(token_of(row), row.expires_at) is None
        assert invitation_gateway.take(token_of(row), row.expires_at) is None
        assert reload(row).status == "pending"

    @pytest.mark.parametrize("status", ["accepted", "revoked"])
    def test_finds_nothing_once_it_is_not_pending(self, owner: Any, status: str) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        set_fields(row, status=status)

        assert invitation_gateway.find_usable(token_of(row), now()) is None
        assert invitation_gateway.take(token_of(row), now()) is None

    def test_take_marks_it_accepted_once(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        token = token_of(row)

        first = invitation_gateway.take(token, now())
        second = invitation_gateway.take(token, now())

        assert first is not None
        assert (first.pk, first.status, first.workspace.pk) == (
            row.pk,
            "accepted",
            owner.workspace_id,
        )
        assert second is None
        assert reload(row).status == "accepted"

    def test_an_old_link_takes_nothing_after_a_resend(self, owner: Any) -> None:
        row = an_invitation(owner.workspace_id, owner.user_id)
        old = token_of(row)
        invitation_gateway.rotate(row.pk, now())

        assert invitation_gateway.take(old, now()) is None
        assert reload(row).status == "pending"
