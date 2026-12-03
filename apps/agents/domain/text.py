import unicodedata


def has_control_or_invisible(text: str) -> bool:
    """Whether `text` holds a character a person cannot see or type in a
    name: Cc (control: NUL, ESC, tab) or Cf (format: zero-width, bidi
    overrides, which can make one name read as another). The database also
    refuses NUL, so a name or label that reaches it with one is a crash."""
    return any(unicodedata.category(char) in {"Cc", "Cf"} for char in text)
