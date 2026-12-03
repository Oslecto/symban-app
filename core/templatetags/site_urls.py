from django import template

from apps.boards.domain import links
from core.canonical import public_url

register = template.Library()


@register.simple_tag
def absolute_url(path: str) -> str:
    """`path` on the public origin (K244): canonical, Open Graph and sitemap
    URLs come from PUBLIC_BASE_URL, never from the request's Host, so a
    visit on www or http never leaks into them."""
    return public_url(path)


@register.simple_tag
def board_url(board_id: int, name: str) -> str:
    """The board's page (K345), from apps/boards/domain/links.py."""
    return links.board_path(board_id, name)


@register.simple_tag
def card_url(board_id: int, board_name: str, task_id: int, key: str, title: str) -> str:
    """The card's page (K345), from apps/boards/domain/links.py."""
    return links.card_path(board_id, board_name, task_id, key, title)
