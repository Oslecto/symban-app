"""Parse an id typed by someone else: a URL query, a form field, a delivery key.

`str.isdigit()` is True for any Unicode digit ("²", "٣") and `int("²")`
raises ValueError, so `raw.isdigit() and int(raw)` turned a crafted query
into a 500 and a delivery into a job that never applies (K192). The
pre-commit hook `scripts/check_isdigit.py` sends every such call here.

Pure (no Django): every app's domain may import it.
"""

# A Postgres bigint holds 19 digits; 18 nines always fit, so a capped id
# never overflows the column the ORM compares it with.
MAX_ID_DIGITS = 18


def parse_positive_id(raw: str) -> int | None:
    """The id in `raw`, or None unless it is 1 to MAX_ID_DIGITS ASCII digits
    with a value of at least 1. Leading zeros are kept as the same id."""
    if not (raw.isascii() and raw.isdigit()) or len(raw) > MAX_ID_DIGITS:
        return None
    number = int(raw)
    return number if number >= 1 else None
