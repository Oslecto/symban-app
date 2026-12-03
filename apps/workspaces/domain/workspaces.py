# Mirrors `Workspace.name` (max_length=80).
MAX_WORKSPACE_NAME_LENGTH = 80

_PERSONAL_SUFFIX = "'s workspace"


def personal_workspace_name(display_name: str) -> str:
    """Name of the workspace created for a person ("Ana's workspace").

    A display name can be up to 301 characters (first + last name), so it is
    shortened with an ellipsis to keep the whole name within the column.
    """
    room = MAX_WORKSPACE_NAME_LENGTH - len(_PERSONAL_SUFFIX)
    if len(display_name) > room:
        display_name = display_name[: room - 1] + "…"
    return display_name + _PERSONAL_SUFFIX
