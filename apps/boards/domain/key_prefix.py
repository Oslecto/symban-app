"""The prefix of a board's card keys (K68): "K" makes K1, K2, ..."""

import re
import unicodedata

from apps.boards.domain.exceptions import InvalidKeyPrefix

# Mirrors Board.key_prefix (max_length=5) and its check constraint.
_PREFIX = re.compile(r"[A-Z]{1,5}")
# The en dash is the wording the card fixed for this message.
INVALID_KEY_PREFIX = "Card key prefix must be 1 to 5 letters A\u2013Z."

# A board whose name has no Latin letter still needs a prefix.
FALLBACK_KEY_PREFIX = "T"


def default_key_prefix(board_name: str) -> str:
    """The first A-Z letter of the name, accents dropped, in upper case:
    "Segurança — Loja Web" → "S". FALLBACK_KEY_PREFIX without one."""
    plain = unicodedata.normalize("NFKD", board_name).upper()
    return next((char for char in plain if "A" <= char <= "Z"), FALLBACK_KEY_PREFIX)


def normalize_key_prefix(raw: str, board_name: str) -> str:
    """The prefix a person or an agent typed, in upper case; blank means the
    default for the board's name. Raises InvalidKeyPrefix unless 1 to 5
    letters A-Z are left."""
    prefix = raw.strip().upper()
    if not prefix:
        return default_key_prefix(board_name)
    if not _PREFIX.fullmatch(prefix):
        raise InvalidKeyPrefix(INVALID_KEY_PREFIX)
    return prefix
