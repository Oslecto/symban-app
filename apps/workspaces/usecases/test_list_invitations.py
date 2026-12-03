import pytest

from apps.workspaces._invitations_helpers import an_invitation, expire, reload
from apps.workspaces._members_helpers import People
from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.invitations import PendingInvitation
from apps.workspaces.gateways import invitation_gateway
from apps.workspaces.usecases import list_invitations


@pytest.mark.integration
def test_lists_the_pending_invitations_newest_first_saying_which_expired(db: None) -> None:
    ws = People()
    old = an_invitation(ws.id, ws.owner.id, "old@example.com", Role.OWNER)
    expire(old)
    new = an_invitation(ws.id, ws.owner.id, "new@example.com")
    gone = an_invitation(ws.id, ws.owner.id, "gone@example.com")
    invitation_gateway.revoke(gone.pk)

    assert list_invitations.execute(ws.id) == [
        PendingInvitation(new.pk, "new@example.com", Role.MEMBER, new.expires_at, expired=False),
        PendingInvitation(
            old.pk, "old@example.com", Role.OWNER, reload(old).expires_at, expired=True
        ),
    ]
