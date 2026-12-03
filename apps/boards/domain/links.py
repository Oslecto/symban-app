"""The one place that builds a board's and a card's page URL (K345).

The ids identify; the slug after them is decoration that reading ignores,
so renaming a board or a card never breaks a shared link: the views send
a stale or missing slug to the path built here."""

import re
import unicodedata

BOARD_SLUG_MAX = 40
CARD_SLUG_MAX = 60

_NOT_SLUG = re.compile(r"[^a-z0-9]+")


def slugify_text(text: str, max_length: int) -> str:
    """`text` as lowercase a-z, 0-9 and single dashes, accents dropped,
    at most `max_length` long, cut at a word boundary when there is one:
    "Segurança — Loja Web" → "seguranca-loja-web". "" when nothing
    is left (a name of symbols or another script)."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    slug = _NOT_SLUG.sub("-", plain).strip("-")
    if len(slug) <= max_length:
        return slug
    cut = slug[:max_length]
    if slug[max_length] != "-" and "-" in cut:
        cut = cut.rsplit("-", 1)[0]
    return cut.strip("-")


def _with_slug(object_id: int, slug: str) -> str:
    return f"{object_id}-{slug}" if slug else str(object_id)


def board_path(board_id: int, name: str) -> str:
    """The board's page: /b/1-symban/, or /b/1/ when the name has no slug."""
    return f"/b/{_with_slug(board_id, slugify_text(name, BOARD_SLUG_MAX))}/"


def card_path(board_id: int, board_name: str, task_id: int, key: str, title: str) -> str:
    """The card's page, its board with the modal open:
    /b/1-symban/t/1328-k345-url-amigavel/. The key always gives a slug."""
    slug = slugify_text(f"{key} {title}", CARD_SLUG_MAX)
    return f"{board_path(board_id, board_name)}t/{_with_slug(task_id, slug)}/"
