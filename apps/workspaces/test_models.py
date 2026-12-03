import pytest

from apps.workspaces.domain.entities import Role
from apps.workspaces.domain.invitations import InvitationScope, InvitationStatus
from apps.workspaces.models import INVITATION_SCOPES, INVITATION_STATUSES, ROLES


@pytest.mark.unit
def test_model_roles_mirror_the_domain() -> None:
    assert tuple(role.value for role in Role) == ROLES


@pytest.mark.unit
def test_model_invitation_statuses_mirror_the_domain() -> None:
    assert tuple(status.value for status in InvitationStatus) == INVITATION_STATUSES


@pytest.mark.unit
def test_model_invitation_scopes_mirror_the_domain() -> None:
    assert tuple(scope.value for scope in InvitationScope) == INVITATION_SCOPES
