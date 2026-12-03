from functools import partial
from uuid import UUID

from django.db import transaction

from apps.agents.gateways import avatar_storage_gateway


def delete_after_commit(image_id: UUID | None) -> None:
    """Delete a replaced photo's file once the change commits: a rollback
    keeps the old photo, and its file with it."""
    if image_id is not None:
        transaction.on_commit(partial(avatar_storage_gateway.delete, image_id))
