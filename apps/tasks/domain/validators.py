from apps.tasks.domain.exceptions import InvalidTaskTitle

# Mirrors `Task.title` (max_length=200).
MAX_TASK_TITLE_LENGTH = 200


def normalize_task_title(title: str) -> str:
    """Collapse internal whitespace and strip the ends; a title is one line.

    Raises InvalidTaskTitle when nothing is left or the result is too long.
    """
    normalized = " ".join(title.split())
    if not normalized:
        raise InvalidTaskTitle("Task title is required.")
    if len(normalized) > MAX_TASK_TITLE_LENGTH:
        raise InvalidTaskTitle(f"Task title must be at most {MAX_TASK_TITLE_LENGTH} characters.")
    return normalized


def normalize_task_description(description: str) -> str:
    """Strip the ends only: inner line breaks are the author's markdown."""
    return description.strip()
