from apps.accounts.domain.photos import AccountPhoto
from apps.agents.gateways import avatar_storage_gateway
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Account photo"): the Account page and the account menu
# read the signed-in person's own photo.
@user_action(ui_only=True)
def execute(user_id: int) -> AccountPhoto:
    """The person's photo and whether this deployment can store one."""
    return AccountPhoto(
        enabled=avatar_storage_gateway.is_configured(),
        image_id=membership_gateway.image_of(user_id),
    )
