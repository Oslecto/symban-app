from uuid import UUID, uuid4

from django.db import transaction

from apps.accounts.usecases._photos import delete_after_commit
from apps.agents.domain.images import process_avatar
from apps.agents.gateways import avatar_storage_gateway
from apps.workspaces.gateways import membership_gateway
from core.user_action import user_action


# UI-only (ADR-001, "Account photo"): the page changes request.user's photo
# only. An agent must not change a person's photo.
@user_action(ui_only=True)
def execute(workspace_id: int, user_id: int, content: bytes) -> UUID:
    """Make `content` the person's photo in the workspace (K219.3) and
    return its new id. No timeline, as for the name.

    The bytes are stored under a new random id before the membership points
    at them, so a stored id always has its file; the replaced file is
    deleted once the change commits. If the row fails after the bytes were
    stored, they stay unreferenced under a key nobody knows (as attachments).

    Raises an ImageError (its message is for the person) or
    AvatarsNotConfigured.
    """
    processed = process_avatar(content)
    image_id = uuid4()
    avatar_storage_gateway.save(image_id, processed)
    with transaction.atomic():
        replaced = membership_gateway.swap_image(workspace_id, user_id, image_id)
        delete_after_commit(replaced)
    return image_id
