"""What the worker makes of an email (K136.2): the email as Resend's
Receiving API returns it (`GET /emails/receiving/{id}`), whether its sender
is authenticated, and the task or comment it becomes.

Anyone the allowed senders name can write anything in an email, so its
subject and body go in as literal text: Markdown and HTML never render
(escape_markdown, as the public form does, K135). An HTML-only email is read
as text by the standard library's parser: no tag, image or link of it
reaches the board.
"""

import hashlib
import re
from dataclasses import dataclass
from email.utils import parseaddr
from html.parser import HTMLParser
from urllib.parse import urlsplit

from apps.integrations.domain.entities import MAX_TASK_DESCRIPTION_LENGTH
from apps.integrations.domain.exceptions import InvalidInboundEmail
from apps.integrations.domain.public_form import escape_markdown

MAX_TITLE_LENGTH = 200
# tasks' MAX_COMMENT_LENGTH: a reply is a comment (a test keeps them equal).
MAX_COMMENT_LENGTH = 15_000
NO_SUBJECT = "(no subject)"
EMPTY_REPLY = "(no new text)"
# K136, "Anexos": per email, the rest is named in the text.
MAX_ATTACHMENTS = 5
# A thread's References grow with every reply; the newest few find its task.
MAX_THREAD_IDS = 20
# IntegrationGroup.key is 255; a Message-ID longer than this is hashed.
MAX_GROUP_KEY_LENGTH = 200
# Resend's signed attachment links live on its own CDN (inbound-cdn.resend.com).
DOWNLOAD_HOST_SUFFIX = ".resend.com"

# Why the worker refused an email: always our text (ADR-002, item 4).
NOT_AUTHENTICATED = "Failed DKIM and DMARC: the sender could not be verified."
SENDER_NOT_ALLOWED = "The sender is not allowed."

# Reply and forward prefixes, repeated (`Re: Fwd: RE:`), in English and
# Portuguese (`Enc:`, `Res:`).
_SUBJECT_PREFIX = re.compile(r"^(?:\s*(?:re|fwd?|enc|res)\s*:)+\s*", re.IGNORECASE)
_MESSAGE_ID = re.compile(r"<([^<>\s]+)>")
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
# Where the quoted message starts in a reply: Gmail and Apple Mail's
# "On … wrote:" (or Portuguese "Em … escreveu:"), Outlook's separator.
_QUOTE_START = re.compile(
    r"^\s*(?:on\s.*wrote:|em\s.*escreveu:|-+\s*original message\s*-+|-+\s*mensagem original\s*-+)\s*$",
    re.IGNORECASE,
)
_BLANK_RUNS = re.compile(r"\n{3,}")
# HTML shows any run of whitespace (line breaks, &nbsp;) as one space.
_SPACES = re.compile(r"\s+")


@dataclass(frozen=True)
class EmailAttachment:
    """An attachment as the email lists it (its bytes are downloaded apart)."""

    id: str
    filename: str
    size: int
    inline: bool


@dataclass(frozen=True)
class InboundEmail:
    """An email read from Resend: its From header, subject, the body as
    plain text (the reply's quote kept: `reply_text` drops it), its own
    Message-ID and the ones it answers (In-Reply-To, then References from
    the newest), normalized as group keys, and whether DKIM or DMARC passed."""

    sender: str
    subject: str
    text: str
    reply_text: str
    message_key: str
    thread_keys: tuple[str, ...]
    authenticated: bool
    attachments: tuple[EmailAttachment, ...]


@dataclass(frozen=True)
class AttachmentLink:
    """Where one attachment downloads (a link valid for an hour)."""

    id: str
    download_url: str


def parse_inbound_email(payload: object) -> InboundEmail:
    """The email of Resend's Receiving API (resend.com/docs, "Retrieve
    received email"). Raises InvalidInboundEmail when its shape is not the
    documented one."""
    if not isinstance(payload, dict):
        raise InvalidInboundEmail()
    sender = payload.get("from")
    if not isinstance(sender, str):
        raise InvalidInboundEmail()
    text, html = _text_or_none(payload, "text"), _text_or_none(payload, "html")
    headers = payload.get("headers")
    headers = {} if headers is None else headers
    if not isinstance(headers, dict):
        raise InvalidInboundEmail()
    return InboundEmail(
        sender=sender,
        subject=_text_or_none(payload, "subject"),
        text=body_text(text, html, drop_quotes=False),
        reply_text=without_quotes(body_text(text, html, drop_quotes=True)),
        message_key=_first_key(_text_or_none(payload, "message_id")),
        thread_keys=thread_keys(_header(headers, "in-reply-to"), _header(headers, "references")),
        authenticated=is_authenticated(payload.get("authentication")),
        attachments=tuple(_attachment(item) for item in _list(payload, "attachments")),
    )


def _text_or_none(payload: dict[str, object], name: str) -> str:
    value = payload.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise InvalidInboundEmail()
    return value


def _list(payload: dict[str, object], name: str) -> list[object]:
    value = payload.get(name)
    if value is None:
        return []
    if not isinstance(value, list):
        raise InvalidInboundEmail()
    return value


def _header(headers: dict[object, object], name: str) -> str:
    """A header's value whatever its case; a repeated one (a list) joined."""
    for key, value in headers.items():
        if isinstance(key, str) and key.lower() == name:
            if isinstance(value, list):
                return " ".join(item for item in value if isinstance(item, str))
            return value if isinstance(value, str) else ""
    return ""


def _attachment(item: object) -> EmailAttachment:
    if not isinstance(item, dict):
        raise InvalidInboundEmail()
    attachment_id, size = item.get("id"), item.get("size")
    filename = item.get("filename") or "attachment"
    if not isinstance(attachment_id, str) or not isinstance(filename, str):
        raise InvalidInboundEmail()
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise InvalidInboundEmail()
    return EmailAttachment(
        id=attachment_id,
        filename=filename,
        size=size,
        inline=item.get("content_disposition") == "inline",
    )


def parse_attachment_links(payload: object) -> tuple[AttachmentLink, ...]:
    """The download links of `GET /emails/receiving/{id}/attachments`.
    Raises InvalidInboundEmail."""
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        raise InvalidInboundEmail()
    links = []
    for item in data:
        if not isinstance(item, dict):
            raise InvalidInboundEmail()
        attachment_id, url = item.get("id"), item.get("download_url")
        if not isinstance(attachment_id, str) or not isinstance(url, str):
            raise InvalidInboundEmail()
        links.append(AttachmentLink(attachment_id, url))
    return tuple(links)


def is_authenticated(authentication: object) -> bool:
    """Whether the From header's domain vouched for the email (K136.2).

    Resend computes these on its receiving server, so the sender cannot
    forge them. DKIM `pass` means a signature by the From's own domain
    (Resend reports a signature by another domain as `gray`), and it
    survives forwarding. DMARC `pass` means SPF or DKIM passed aligned with
    the From's domain. SPF alone is not enough: it checks the envelope
    sender, which anyone sets to a domain of their own while the From
    names an allowed sender. No result (an older email) is no proof."""
    if not isinstance(authentication, dict):
        return False
    return authentication.get("dkim") == "pass" or authentication.get("dmarc") == "pass"


def sender_address(sender: str) -> str:
    return parseaddr(sender)[1].lower()


def group_key(message_id: str) -> str:
    """A Message-ID as a "Group by" key: without angle brackets, lowercase;
    hashed when longer than MAX_GROUP_KEY_LENGTH."""
    normalized = message_id.strip().strip("<>").strip().lower()
    if len(normalized) > MAX_GROUP_KEY_LENGTH:
        return "sha256:" + hashlib.sha256(normalized.encode()).hexdigest()
    return normalized


def _first_key(value: str) -> str:
    found = _MESSAGE_ID.findall(value)
    if found:
        return group_key(found[0])
    return group_key(value) if value.strip() else ""


def thread_keys(in_reply_to: str, references: str) -> tuple[str, ...]:
    """The messages an email answers, nearest first: In-Reply-To, then
    References from its end (the newest), at most MAX_THREAD_IDS."""
    ids = _MESSAGE_ID.findall(in_reply_to) + _MESSAGE_ID.findall(references)[::-1]
    keys = dict.fromkeys(group_key(found) for found in ids)
    return tuple(keys)[:MAX_THREAD_IDS]


def email_title(subject: str) -> str:
    """The task's title: the subject without its reply and forward
    prefixes, on one line, at most MAX_TITLE_LENGTH; NO_SUBJECT when
    nothing is left."""
    one_line = " ".join(_CONTROL.sub(" ", subject).split())
    title = _SUBJECT_PREFIX.sub("", one_line).strip()
    return title[:MAX_TITLE_LENGTH] or NO_SUBJECT


class _TextOfHtml(HTMLParser):
    """The text a person reads in an HTML email: blocks on their own lines,
    nothing of <head>, <script>, <style> or (for a reply) <blockquote>."""

    _LINES = frozenset({"br", "li", "tr"})
    _PARAGRAPHS = frozenset(
        {"p", "div", "blockquote", "ul", "ol", "table", "hr", "h1", "h2", "h3", "h4", "h5", "h6"}
    )

    def __init__(self, *, drop_quotes: bool) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skipped = {"head", "script", "style", "title"}
        if drop_quotes:
            self.skipped.add("blockquote")
        self.depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.skipped:
            self.depth += 1
        else:
            self._break(tag)

    def handle_endtag(self, tag: str) -> None:
        if tag in self.skipped:
            self.depth = max(0, self.depth - 1)
        elif tag in self._PARAGRAPHS:
            self.parts.append("\n\n")

    def _break(self, tag: str) -> None:
        if tag in self._LINES:
            self.parts.append("\n")
        elif tag in self._PARAGRAPHS:
            self.parts.append("\n\n")

    def handle_data(self, data: str) -> None:
        if self.depth == 0:
            self.parts.append(_SPACES.sub(" ", data))


def html_text(html: str, *, drop_quotes: bool) -> str:
    parser = _TextOfHtml(drop_quotes=drop_quotes)
    parser.feed(html)
    parser.close()
    return "\n".join(line.strip() for line in "".join(parser.parts).split("\n"))


def body_text(text: str, html: str, *, drop_quotes: bool) -> str:
    """The plain-text part, else the HTML one read as text; tidied: no
    control characters, no trailing spaces, at most one blank line in a row."""
    body = text if text.strip() else html_text(html, drop_quotes=drop_quotes)
    body = _CONTROL.sub("", body.replace("\r\n", "\n").replace("\r", "\n"))
    lines = "\n".join(line.rstrip() for line in body.split("\n"))
    return _BLANK_RUNS.sub("\n\n", lines).strip()


def without_quotes(text: str) -> str:
    """A reply's own text: up to the line that starts the quoted message,
    without lines quoted with `>`."""
    kept = []
    for line in text.split("\n"):
        if _QUOTE_START.match(line):
            break
        if not line.lstrip().startswith(">"):
            kept.append(line)
    return _BLANK_RUNS.sub("\n\n", "\n".join(kept)).strip()


def pick_attachments(
    attachments: tuple[EmailAttachment, ...], *, max_bytes: int
) -> tuple[tuple[EmailAttachment, ...], int]:
    """The attachments a task keeps, and how many others were skipped:
    inline ones (images of the body, signatures) never count; of the rest,
    the first MAX_ATTACHMENTS of at most `max_bytes` each."""
    files = [a for a in attachments if not a.inline]
    kept = tuple(a for a in files if a.size <= max_bytes)[:MAX_ATTACHMENTS]
    return kept, len(files) - len(kept)


def is_download_url(url: str) -> bool:
    """Only Resend's own HTTPS links are downloaded."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname or ""
    plain = parts.username is None and port is None
    return parts.scheme == "https" and plain and host.endswith(DOWNLOAD_HOST_SUFFIX)


def skipped_note(count: int) -> str:
    if count == 0:
        return ""
    noun = "attachment" if count == 1 else "attachments"
    return f"{count} {noun} skipped (limit)."


def email_description(sender: str, body: str, skipped: int) -> str:
    """The task's description: who sent it, then the body, literal, at most
    MAX_TASK_DESCRIPTION_LENGTH; the skipped attachments always named."""
    return _literal(sender, body, skipped, MAX_TASK_DESCRIPTION_LENGTH)


def reply_comment(sender: str, reply: str, skipped: int) -> str:
    """A reply's comment: like the description, at most MAX_COMMENT_LENGTH."""
    return _literal(sender, reply or EMPTY_REPLY, skipped, MAX_COMMENT_LENGTH)


def _literal(sender: str, body: str, skipped: int, limit: int) -> str:
    head = f"From: {escape_markdown(' '.join(sender.split()))}"
    note = skipped_note(skipped)
    tail = f"\n\n{escape_markdown(note)}" if note else ""
    room = max(0, limit - len(head) - len(tail) - 2)
    escaped = escape_markdown(body)
    if len(escaped) > room:
        escaped = _cut(escaped, room)
    blocks = head + (f"\n\n{escaped}" if escaped else "") + tail
    return blocks[:limit]


def _cut(escaped: str, room: int) -> str:
    """Cut escaped text to `room`, never between a backslash and the mark
    it escapes (a lone trailing backslash)."""
    cut = escaped[: max(0, room - 1)]
    trailing = len(cut) - len(cut.rstrip("\\"))
    if trailing % 2:
        cut = cut[:-1]
    return cut + "…"
