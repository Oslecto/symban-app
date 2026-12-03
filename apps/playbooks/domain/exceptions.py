class PlaybookError(Exception):
    """Base class for every playbooks domain error."""


class ContentTooLong(PlaybookError):
    """The text is over its subject's limit; nothing was saved."""

    def __init__(self, label: str, limit: int, length: int) -> None:
        super().__init__(f"{label} must be at most {limit} characters (got {length}).")
        self.limit = limit
        self.length = length


class PlaybookNeedsABoard(PlaybookError):
    """The playbook belongs to a board (K57), and the workspace has none yet."""

    def __init__(self) -> None:
        super().__init__("Create a board first: the playbook belongs to a board.")


class PlaybookChanged(PlaybookError):
    """Someone saved a newer version than the one the change was based on
    (compare and set on the version); nothing was saved. `base_version`
    None: the caller sent none and lost a race twice in a row."""

    def __init__(self, noun: str, base_version: int | None, current_version: int) -> None:
        if base_version is None:
            message = (
                f"The {noun} changed while saving (now version {current_version}). "
                "Nothing was saved: retry."
            )
        else:
            message = (
                f"base_version {base_version} is stale: the {noun} is at version "
                f"{current_version}. Read it again and retry."
            )
        super().__init__(message)
        self.base_version = base_version
        self.current_version = current_version


class RevisionNotFound(PlaybookError):
    """No such version of this playbook or role."""

    def __init__(self, version: int, latest_version: int) -> None:
        super().__init__(f"Version {version} does not exist (latest is {latest_version}).")
        self.version = version
        self.latest_version = latest_version
