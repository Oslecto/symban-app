"""Files attached to a task (K85): what is accepted, under which name, and
where it is kept. Pure rules; the bytes are stored by the attachment
storage gateway.

The type comes from the content, never from the extension or from what
the uploader claims: a page with a script renamed to .png must not reach a
browser as anything it would run. SVG and XML are refused outright (both
can carry script); text is accepted only as plain text. Audio and video
(K311) are only the containers a browser plays in <video>/<audio>, which
run no script. HTML (K312) is accepted only by its name, as UTF-8, and is
never served as a page the app's origin runs: /files downloads it in a
sandbox, and the preview frames it in a sandbox with no script.
"""

import hashlib
import re
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath
from urllib.parse import quote
from uuid import UUID

from apps.tasks.domain.exceptions import (
    AttachmentRangeOutOfBounds,
    FileTooLarge,
    FileTypeNotAllowed,
    InvalidAttachmentName,
    InvalidChunkLength,
    RangeNotSatisfiable,
)
from apps.tasks.domain.timeline import ActivityAuthor

MEGABYTE = 1024 * 1024
# Per file. The UI streams a multipart upload; an agent sends base64 inside
# a JSON-RPC body, a third larger, so it gets half (approval #38).
UI_MAX_BYTES = 10 * MEGABYTE
MCP_MAX_BYTES = 5 * MEGABYTE
MAX_FILENAME_LENGTH = 200
# Per get_attachment call (K169): base64 makes the JSON-RPC answer a third
# larger, so a bigger file is read in several pieces.
MAX_CHUNK_BYTES = MEGABYTE

TEXT_CONTENT_TYPE = "text/plain; charset=utf-8"
HTML_CONTENT_TYPE = "text/html; charset=utf-8"
HTML_EXTENSIONS = frozenset({".html", ".htm"})
# The one text extension the preview renders as Markdown (domain/previews.py).
MARKDOWN_EXTENSION = ".md"
TEXT_EXTENSIONS = frozenset({".txt", ".log", ".csv", ".json", MARKDOWN_EXTENSION})

# (prefix, content type), checked in order against the first bytes.
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"),
    (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"),
    (b"GIF89a", "image/gif"),
    (b"%PDF-", "application/pdf"),
    (b"PK\x03\x04", "application/zip"),
    # An empty archive: only the end-of-central-directory record.
    (b"PK\x05\x06", "application/zip"),
)
_UTF8_BOM = b"\xef\xbb\xbf"
# The WHATWG MIME sniffing "HTML" patterns, plus XML and SVG: text starting
# with one of these, followed by a space or ">", is what a browser would
# render as a page (mimesniff.spec.whatwg.org, "unknown MIME type").
_MARKUP_TAGS = (
    b"<!doctype html",
    b"<html",
    b"<head",
    b"<script",
    b"<iframe",
    b"<h1",
    b"<div",
    b"<font",
    b"<table",
    b"<a",
    b"<style",
    b"<title",
    b"<b",
    b"<body",
    b"<br",
    b"<p",
    b"<!--",
    b"<svg",
)
_TAG_END = frozenset({b" ", b">", b"\t", b"\n", b"\x0c", b"\r", b"/"})
_LEADING_WHITESPACE = b" \t\n\x0c\r"
_PATH_SEPARATORS = re.compile(r"[\\/]")
_MAX_SUFFIX_KEPT = 20
_MARKDOWN_TEXT_SPECIALS = re.compile(r"[\\\[\]`]")


# MP4's major brand (the 4 bytes after "ftyp"): the audio-only ones, then
# the video ones. Other ISO containers share "ftyp" (HEIC, AVIF, QuickTime,
# 3GP) and are refused: not what K311 accepts.
_MP4_AUDIO_BRANDS = frozenset({b"M4A ", b"M4B "})
_MP4_VIDEO_BRANDS = frozenset(
    {b"isom", b"iso2", b"iso4", b"iso5", b"iso6", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash"}
)
_EBML = b"\x1a\x45\xdf\xa3"
# The DocType element (id 0x4282, a 1-byte size of 4) of a WebM file; a
# Matroska file (.mkv) has the same EBML start with "matroska".
_WEBM_DOCTYPE = b"\x42\x82\x84webm"
_EBML_HEADER_BYTES = 64


def _mp4_type(content: bytes) -> str | None:
    brand = content[8:12]
    if brand in _MP4_AUDIO_BRANDS:
        return "audio/mp4"
    if brand in _MP4_VIDEO_BRANDS:
        return "video/mp4"
    return None


def _is_mp3_frame(content: bytes) -> bool:
    """An MPEG audio Layer III frame header with no reserved field: 11 sync
    bits, a version that is not "reserved", layer III, a bitrate that is not
    "bad" and a sample rate that is not "reserved". Strict, since an MP3
    without an ID3 tag has no other signature."""
    if len(content) < 3 or content[0] != 0xFF or content[1] & 0xE0 != 0xE0:
        return False
    version, layer = (content[1] >> 3) & 0b11, (content[1] >> 1) & 0b11
    bitrate, sample_rate = content[2] >> 4, (content[2] >> 2) & 0b11
    return version != 0b01 and layer == 0b01 and bitrate != 0b1111 and sample_rate != 0b11


def _media_type(content: bytes) -> str | None:
    if content[4:8] == b"ftyp":
        return _mp4_type(content)
    if content.startswith(_EBML) and _WEBM_DOCTYPE in content[:_EBML_HEADER_BYTES]:
        return "video/webm"
    if content.startswith(b"OggS"):
        return "audio/ogg"
    if content[:4] == b"RIFF" and content[8:12] == b"WAVE":
        return "audio/wav"
    if content.startswith(b"ID3") or _is_mp3_frame(content):
        return "audio/mpeg"
    return None


def _binary_type(content: bytes) -> str | None:
    for prefix, content_type in _SIGNATURES:
        if content.startswith(prefix):
            return content_type
    if content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    return _media_type(content)


def _is_markup(content: bytes) -> bool:
    start = content.removeprefix(_UTF8_BOM).lstrip(_LEADING_WHITESPACE)[:32].lower()
    if start.startswith(b"<?xml"):
        return True
    return any(
        start.startswith(tag) and start[len(tag) : len(tag) + 1] in _TAG_END for tag in _MARKUP_TAGS
    )


def _is_text(content: bytes) -> bool:
    if b"\x00" in content:
        return False
    try:
        content.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def detect_content_type(filename: str, content: bytes) -> str:
    """The content type the file is stored and served as.

    Binary types come from the magic bytes alone. Anything else must be
    UTF-8 text (no NUL). Named .html or .htm it is HTML (K312), whatever it
    holds; named with a text extension and not starting like a page (HTML,
    SVG, XML) it is plain text. Raises FileTypeNotAllowed otherwise.
    """
    binary = _binary_type(content)
    if binary is not None:
        return binary
    extension = PurePosixPath(filename).suffix.lower()
    if extension in HTML_EXTENSIONS and _is_text(content):
        return HTML_CONTENT_TYPE
    if extension in TEXT_EXTENSIONS and _is_text(content) and not _is_markup(content):
        return TEXT_CONTENT_TYPE
    raise FileTypeNotAllowed()


def normalize_filename(name: str) -> str:
    """The name shown and offered on download: the last path segment, NFC,
    without control or format characters (a right-to-left override can
    disguise "gnp.exe" as "exe.png"), trimmed, at most MAX_FILENAME_LENGTH
    characters with its extension kept. Never used as a storage path.

    Raises InvalidAttachmentName when nothing usable is left.
    """
    last = _PATH_SEPARATORS.split(name)[-1]
    composed = unicodedata.normalize("NFC", last)
    cleaned = "".join(ch for ch in composed if not unicodedata.category(ch).startswith("C"))
    cleaned = cleaned.strip()
    if cleaned in {"", ".", ".."}:
        raise InvalidAttachmentName()
    if len(cleaned) <= MAX_FILENAME_LENGTH:
        return cleaned
    suffix = PurePosixPath(cleaned).suffix[:_MAX_SUFFIX_KEPT]
    return cleaned[: MAX_FILENAME_LENGTH - len(suffix)] + suffix


def check_size(size: int, limit: int) -> None:
    """Raises FileTooLarge above `limit` bytes (UI_MAX_BYTES or MCP_MAX_BYTES)."""
    if size > limit:
        raise FileTooLarge(limit)


def storage_key(workspace_id: int, attachment_id: UUID) -> str:
    """Where the bytes live in the storage: ids only, so a filename can
    never pick or escape the path."""
    return f"ws/{workspace_id}/{attachment_id}"


def attachment_path(attachment_id: UUID, filename: str) -> str:
    """The download URL path (served from K85.2). Only the id finds the
    file; the name is there for whoever reads the link."""
    return f"/files/{attachment_id}/{quote(filename, safe='')}"


# The images a browser may show in place (K85.2): pictures it cannot run.
# /files serves PDFs as downloads (a PDF viewer runs script); the preview
# frames them only through /files/<id>/<name>/inline (K308.3).
INLINE_TYPES = frozenset({"image/png", "image/jpeg", "image/gif", "image/webp"})
# What <video> and <audio> play (K311): served in place too, never drawn as
# a picture (no thumbnail, no ![..]).
MEDIA_TYPES = frozenset(
    {"video/mp4", "video/webm", "audio/mp4", "audio/mpeg", "audio/ogg", "audio/wav"}
)


def is_inline(content_type: str) -> bool:
    return content_type in INLINE_TYPES


def is_media(content_type: str) -> bool:
    return content_type in MEDIA_TYPES


def serves_inline(content_type: str) -> bool:
    """Whether /files says `inline`: the images and the audio and video."""
    return is_inline(content_type) or is_media(content_type)


# One range, ASCII digits only (int() would take other scripts' digits) and
# at most 15 of them: past any file we keep, and short of int()'s limit on
# huge numbers. Several ranges are refused: a player asks for one.
_BYTE_RANGE = re.compile(r"(\d{1,15})-(\d{0,15})|-(\d{1,15})", re.ASCII)
_BYTES_UNIT = "bytes="


def requested_range(header: str, size: int) -> tuple[int, int] | None:
    """A Range header (K311) as (offset, length) of a file of `size` bytes,
    or None for a unit other than bytes (RFC 9110: ignored, the whole file).
    The length is cut at MAX_CHUNK_BYTES, a 206 the player continues from,
    so no request reads more than one piece. Raises RangeNotSatisfiable
    for anything but one range of bytes that starts inside the file."""
    if header[: len(_BYTES_UNIT)].lower() != _BYTES_UNIT:
        return None
    match = _BYTE_RANGE.fullmatch(header[len(_BYTES_UNIT) :])
    if match is None:
        raise RangeNotSatisfiable(size)
    first, last, suffix = match.groups()
    if suffix is not None:  # "-N": the last N bytes
        if int(suffix) == 0:
            raise RangeNotSatisfiable(size)
        start, end = max(size - int(suffix), 0), size - 1
    else:  # "A-B" or "A-": from A to B, or to the end
        start = int(first)
        end = int(last) if last else size - 1
        if end < start:
            raise RangeNotSatisfiable(size)
        end = min(end, size - 1)
    if start >= size:
        raise RangeNotSatisfiable(size)
    return start, min(end - start + 1, MAX_CHUNK_BYTES)


def attachment_markdown(filename: str, path: str, content_type: str) -> str:
    """The Markdown that shows an attachment in a description or comment
    (K91): an image in place, any other file as a link. `path` is
    `attachment_path`, already percent-encoded; the name is escaped so a
    bracket or backtick in it cannot end or swallow the text."""
    text = _MARKDOWN_TEXT_SPECIALS.sub(r"\\\g<0>", filename)
    link = f"[{text}]({path})"
    return f"!{link}" if is_inline(content_type) else link


def _ascii_fallback(filename: str) -> str:
    # For clients without RFC 6266 `filename*`: printable ASCII only, and
    # never a quote or backslash that could end the quoted string.
    return "".join(ch if " " <= ch <= "~" and ch not in '"\\' else "_" for ch in filename)


def content_disposition(filename: str, *, inline: bool) -> str:
    """The download's Content-Disposition: `inline` only for INLINE_TYPES
    (the caller decides), an ASCII `filename` and the exact name in
    `filename*` (RFC 5987, UTF-8, percent-encoded)."""
    kind = "inline" if inline else "attachment"
    encoded = quote(filename, safe="")
    return f"{kind}; filename=\"{_ascii_fallback(filename)}\"; filename*=UTF-8''{encoded}"


def sha256_hex(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


@dataclass(frozen=True)
class AttachmentInfo:
    """An attachment as people and agents read it: what it is and who
    uploaded it, never where its bytes are."""

    id: UUID
    task_id: int
    filename: str
    content_type: str
    size: int
    sha256: str
    uploaded_by: ActivityAuthor
    created_at: datetime
    removed: bool

    @property
    def path(self) -> str:
        return attachment_path(self.id, self.filename)

    @property
    def is_image(self) -> bool:
        """Shown as a thumbnail in the rail (K91.2): only what is served inline."""
        return is_inline(self.content_type)

    @property
    def is_markdown(self) -> bool:
        """Opens beside the card (K360.1): a text file named .md."""
        return (
            self.content_type == TEXT_CONTENT_TYPE
            and PurePosixPath(self.filename).suffix.lower() == MARKDOWN_EXTENSION
        )

    @property
    def markdown(self) -> str:
        return attachment_markdown(self.filename, self.path, self.content_type)


def chunk_bounds(size: int, offset: int, length: int) -> int:
    """How many bytes a read of `length` from `offset` returns: `length`,
    cut at the end of the file. Offset 0 of an empty file is the one
    piece that holds nothing; any other offset at or past the end is
    refused, since a reader that follows `next_offset` never asks for it."""
    if not 1 <= length <= MAX_CHUNK_BYTES:
        raise InvalidChunkLength()
    empty_file_start = offset == 0 and size == 0
    if offset < 0 or (offset >= size and not empty_file_start):
        raise AttachmentRangeOutOfBounds(offset, size)
    return min(length, size - offset)


@dataclass(frozen=True)
class AttachmentChunk:
    """A piece of an attachment's bytes, from `offset` (K169)."""

    attachment: AttachmentInfo
    offset: int
    data: bytes

    @property
    def length(self) -> int:
        return len(self.data)

    @property
    def content_range(self) -> str:
        """The 206's Content-Range (K311): these bytes, of the whole file."""
        return f"bytes {self.offset}-{self.offset + self.length - 1}/{self.attachment.size}"

    @property
    def has_more(self) -> bool:
        return self.offset + self.length < self.attachment.size

    @property
    def next_offset(self) -> int | None:
        return self.offset + self.length if self.has_more else None
