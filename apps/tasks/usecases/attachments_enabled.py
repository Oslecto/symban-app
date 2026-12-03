from apps.tasks.gateways import attachment_storage_gateway
from core.user_action import user_action


@user_action("add_attachment")
def execute() -> bool:
    """Whether this deployment can store attachments (K85.3): the modal
    shows "+ Attach file", or says attachments are not configured. An agent
    learns the same from add_attachment, which answers "Attachments are not
    configured on this server." without a storage.
    """
    return attachment_storage_gateway.is_configured()
