"""The board's text search (K443): one rule for the board's search box and
the MCP get_board `q`, so a person and an agent find the same cards."""

import unicodedata

# The search box (forms.py) takes no longer query.
MAX_QUERY_LENGTH = 200


def _plain(text: str) -> str:
    """Any case and accent: "Ação" and "acao" read the same."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    return "".join(char for char in decomposed if not unicodedata.combining(char))


def matches_search(q: str, key: str, title: str) -> bool:
    """Whether a card matches `q`: a part of its title, or of its key when
    `q` has a digit ("AL3", "al3" and "3" find AL3). Letters alone never
    match the key, or "al" would find every card of an AL board. A blank
    query matches every card."""
    wanted = _plain(q.strip())
    if not wanted:
        return True
    if any(char in "0123456789" for char in wanted) and wanted in _plain(key):
        return True
    return wanted in _plain(title)
