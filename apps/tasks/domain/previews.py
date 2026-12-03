"""How an attachment is previewed (K308): which viewer shows it and the
text, table or JSON it shows. Pure rules; the view reads at most
TEXT_PREVIEW_BYTES through read_attachment_chunk and hands them here.

Nothing here makes HTML: text and table cells are escaped by the template,
and Markdown goes through core/rich_text like a description.
"""

import csv
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from itertools import islice
from pathlib import PurePosixPath
from uuid import UUID

from apps.tasks.domain.attachments import (
    HTML_CONTENT_TYPE,
    MARKDOWN_EXTENSION,
    MAX_CHUNK_BYTES,
    TEXT_CONTENT_TYPE,
    AttachmentInfo,
    is_inline,
    is_media,
)
from core.rich_text import MAX_DOCUMENT_CHARS

CSV_ROW_LIMIT = 500
# A CSV of 1 MB of commas would be a million columns (megabytes of HTML):
# wider than this, it shows as text.
CSV_COLUMN_LIMIT = 200
# Past core/rich_text's own limit for a document (K315, K439) render_document
# would not format a file anyway: the preview switches to its text viewer
# (numbered lines and a notice) at that very length, so the number lives in
# one place.
MARKDOWN_PREVIEW_CHARS = MAX_DOCUMENT_CHARS
# One read_attachment_chunk call: a bigger file shows only its start.
TEXT_PREVIEW_BYTES = MAX_CHUNK_BYTES
_CSV_DELIMITERS = ",;\t"
_CSV_SNIFF_CHARS = 64 * 1024
# 1 / -1.5 / +2 / 1,234.56 / 1.234,56: thousands and decimal marks of
# either convention, nothing else (no currency, no unit).
_NUMBER = re.compile(r"[-+]?\d+(?:[.,]\d+)*")


class PreviewKind(StrEnum):
    MARKDOWN = "markdown"
    TEXT = "text"
    JSON = "json"
    CSV = "csv"
    IMAGE = "image"
    PDF = "pdf"
    VIDEO = "video"
    AUDIO = "audio"
    HTML = "html"
    NONE = "none"


_TEXT_KINDS = frozenset({PreviewKind.MARKDOWN, PreviewKind.TEXT, PreviewKind.JSON, PreviewKind.CSV})
_KIND_OF_TEXT_EXTENSION = {
    MARKDOWN_EXTENSION: PreviewKind.MARKDOWN,
    ".json": PreviewKind.JSON,
    ".csv": PreviewKind.CSV,
}


@dataclass(frozen=True)
class CsvTable:
    """The first CSV_ROW_LIMIT rows under the first line; `numeric` says,
    per column, whether every filled cell is a number (aligned right)."""

    header: tuple[str, ...]
    rows: tuple[tuple[str, ...], ...]
    numeric: tuple[bool, ...]
    truncated: bool

    @property
    def aligned_rows(self) -> tuple[tuple[tuple[str, bool], ...], ...]:
        """Each row's cells as (value, numeric): what the template draws,
        since a template cannot zip a row with `numeric`."""
        return tuple(tuple(zip(row, self.numeric, strict=True)) for row in self.rows)


@dataclass(frozen=True)
class FilePreview:
    """What the preview shows. `kind` is the viewer actually used: a CSV or
    JSON that does not parse shows as TEXT, and so does Markdown longer than
    MARKDOWN_PREVIEW_CHARS (`markdown_too_long`). `truncated` means the file
    is bigger than the bytes read."""

    attachment: AttachmentInfo
    kind: PreviewKind
    text: str = ""
    lines: tuple[str, ...] = ()
    table: CsvTable | None = None
    truncated: bool = False
    markdown_too_long: bool = False


@dataclass(frozen=True)
class AttachmentNav:
    """Previous and next among the task's attachments (no wrap-around) and
    where this one is, as in "3 of 9"."""

    previous: AttachmentInfo | None
    next: AttachmentInfo | None
    position: int
    total: int


def preview_kind(content_type: str, filename: str) -> PreviewKind:
    """From the stored type (magic bytes, domain.attachments), then, for
    text only, the extension. A text file is never more than text: a name
    ending in .html still shows escaped."""
    if is_inline(content_type):
        return PreviewKind.IMAGE
    if content_type == "application/pdf":
        return PreviewKind.PDF
    if is_media(content_type):
        return PreviewKind.VIDEO if content_type.startswith("video/") else PreviewKind.AUDIO
    if content_type == HTML_CONTENT_TYPE:
        return PreviewKind.HTML
    if content_type == TEXT_CONTENT_TYPE:
        extension = PurePosixPath(filename).suffix.lower()
        return _KIND_OF_TEXT_EXTENSION.get(extension, PreviewKind.TEXT)
    return PreviewKind.NONE


def is_text_kind(kind: PreviewKind) -> bool:
    """Whether the preview needs the file's bytes."""
    return kind in _TEXT_KINDS


def format_json(text: str) -> str | None:
    """Indented JSON, or None when it does not parse (shown raw instead)."""
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        # RecursionError: a few thousand nested brackets, valid or not.
        return None
    return json.dumps(value, indent=2, ensure_ascii=False)


def _dialect(text: str) -> type[csv.Dialect] | csv.Dialect:
    try:
        return csv.Sniffer().sniff(text[:_CSV_SNIFF_CHARS], delimiters=_CSV_DELIMITERS)
    except csv.Error:
        return csv.excel  # no delimiter to find: commas


def _is_numeric(cells: list[str]) -> bool:
    filled = [cell.strip() for cell in cells if cell.strip()]
    return bool(filled) and all(_NUMBER.fullmatch(cell) for cell in filled)


def parse_csv(text: str) -> CsvTable | None:
    """The table, or None when the text is not one: nothing in it, a
    quote that never closes, more than CSV_COLUMN_LIMIT columns, or a row
    wider or narrower than the header."""
    text = text.removeprefix("﻿")
    reader = csv.reader(text.splitlines(), _dialect(text), strict=True)
    try:
        rows = [row for row in islice(reader, CSV_ROW_LIMIT + 2) if row]
    except csv.Error:
        return None
    if not rows or len(rows[0]) > CSV_COLUMN_LIMIT:
        return None
    if any(len(row) != len(rows[0]) for row in rows):
        return None
    header, body = rows[0], rows[1 : CSV_ROW_LIMIT + 1]
    columns = [list(column) for column in zip(*body, strict=True)] or [[] for _ in header]
    return CsvTable(
        header=tuple(header),
        rows=tuple(tuple(row) for row in body),
        numeric=tuple(_is_numeric(column) for column in columns),
        truncated=len(rows) > CSV_ROW_LIMIT + 1,
    )


def build_preview(attachment: AttachmentInfo, data: bytes) -> FilePreview:
    """The preview of `attachment` from the first bytes of the file (`data`,
    empty for the kinds that do not read them)."""
    kind = preview_kind(attachment.content_type, attachment.filename)
    if kind is PreviewKind.HTML:
        # Framed from /sandbox, which serves only the first TEXT_PREVIEW_BYTES.
        return FilePreview(attachment, kind, truncated=attachment.size > TEXT_PREVIEW_BYTES)
    if not is_text_kind(kind):
        return FilePreview(attachment, kind)
    text = data.decode("utf-8", errors="replace")
    truncated = attachment.size > len(data)
    if kind is PreviewKind.MARKDOWN and len(text) <= MARKDOWN_PREVIEW_CHARS:
        return FilePreview(attachment, kind, text=text, truncated=truncated)
    if kind is PreviewKind.CSV and (table := parse_csv(text)) is not None:
        return FilePreview(attachment, kind, table=table, truncated=truncated)
    if kind is PreviewKind.JSON and (formatted := format_json(text)) is not None:
        return FilePreview(attachment, kind, lines=tuple(formatted.splitlines()))
    return FilePreview(
        attachment,
        PreviewKind.TEXT,
        text=text,
        lines=tuple(text.splitlines()),
        truncated=truncated,
        markdown_too_long=kind is PreviewKind.MARKDOWN,
    )


def navigation(attachments: Sequence[AttachmentInfo], attachment_id: UUID) -> AttachmentNav:
    """Where `attachment_id` sits among the task's attachments, oldest first
    (list_attachments). One removed meanwhile is not listed: it stands alone."""
    ids = [attachment.id for attachment in attachments]
    if attachment_id not in ids:
        return AttachmentNav(previous=None, next=None, position=1, total=1)
    index = ids.index(attachment_id)
    return AttachmentNav(
        previous=attachments[index - 1] if index > 0 else None,
        next=attachments[index + 1] if index + 1 < len(attachments) else None,
        position=index + 1,
        total=len(attachments),
    )
