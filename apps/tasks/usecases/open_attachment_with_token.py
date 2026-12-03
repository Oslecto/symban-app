from uuid import UUID

from apps.agents.usecases import authenticate_token, check_reach
from apps.tasks.usecases import open_attachment
from apps.tasks.usecases.open_attachment import OpenedAttachment
from core.user_action import user_action


@user_action("get_attachment")
def execute(raw_token: str, attachment_id: UUID) -> OpenedAttachment:
    """An attachment and its bytes for whoever holds an MCP token (agent or
    workspace, K31.1) of its workspace: how an agent that holds its token
    downloads the `url` of an attachment in one request (K85.2).

    Only on a board the token reaches (K395.5: its person's boards, an
    agent token's own board), as every MCP read.

    Raises InvalidToken (unknown or revoked), AttachmentNotFound (also
    another workspace's, or on a board out of reach) or
    AttachmentsNotConfigured.
    """
    auth = authenticate_token.execute(raw_token)
    check_reach.attachment(auth.viewer, attachment_id)
    return open_attachment.execute(auth.workspace_id, attachment_id)
