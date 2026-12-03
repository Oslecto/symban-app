class DispatchError(Exception):
    """Base class for every dispatches domain error."""


class DispatchNotFound(DispatchError):
    def __init__(self) -> None:
        super().__init__("Dispatch not found.")


class NoWebhookUrl(DispatchError):
    def __init__(self) -> None:
        super().__init__("Save a webhook URL for this agent first.")


class NoWorkspaceWebhook(DispatchError):
    def __init__(self) -> None:
        super().__init__("Save the workspace webhook first.")


class InvalidManagerAgent(DispatchError):
    """Not an active agent of the workspace: unknown, another workspace's,
    or archived (K109)."""

    def __init__(self) -> None:
        super().__init__("Choose an active agent of this workspace as the manager.")
