from apps.playbooks.domain.entities import Subject
from apps.playbooks.domain.exceptions import ContentTooLong


def normalize_content(text: str) -> str:
    """The Markdown as stored: one kind of line break, so a text pasted from
    Windows is not a new version of the same text. Nothing else changes:
    leading spaces and blank lines mean something in Markdown."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def checked_content(subject: Subject, text: str) -> str:
    """`text` normalized, or ContentTooLong when it is over the subject's
    limit. Counted in characters, not bytes: the error must make sense to
    whoever typed it. Empty is allowed: clearing is a version too."""
    content = normalize_content(text)
    if len(content) > subject.max_length:
        raise ContentTooLong(subject.label, subject.max_length, len(content))
    return content
