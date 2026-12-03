from django.db import transaction

from apps.accounts.usecases._photos import delete_after_commit
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Account photo"), like change_account_photo.
@user_action(ui_only=True)
def execute(workspace_id: int, user_id: int) -> None:
    """Remove the person's photo in the workspace (K219.3): the initials
    show again, and the file is deleted once the change commits. Without a
    photo nothing happens."""
    with transaction.atomic():
        replaced = membership_gateway.swap_image(workspace_id, user_id, None)
        delete_after_commit(replaced)
