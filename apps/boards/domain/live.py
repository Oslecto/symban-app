"""Live board updates (K38): pure naming shared by the WebSocket consumer
and the gateway that signals it."""


def group_name(workspace_id: int) -> str:
    """The channel group every open board of a workspace listens on. One
    per workspace: a signal says only "something changed", and each board
    re-reads its own version (/live), so a finer group would save nothing
    but 204s."""
    return f"ws{workspace_id}"
