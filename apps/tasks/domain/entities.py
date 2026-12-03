from dataclasses import dataclass


@dataclass(frozen=True)
class TaskData:
    """Intent to create a task, as typed by the user. Not yet validated."""

    title: str
    description: str = ""
