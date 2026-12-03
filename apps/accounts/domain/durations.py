def duration_text(seconds: int) -> str:
    """How long a reset link lasts, as the email and the pages say it:
    whole days, else whole hours, else minutes (PASSWORD_RESET_TIMEOUT is
    3600, "1 hour")."""
    for unit, size in (("day", 86400), ("hour", 3600)):
        if seconds % size == 0:
            count = seconds // size
            return f"{count} {unit}" if count == 1 else f"{count} {unit}s"
    minutes = max(1, seconds // 60)
    return "1 minute" if minutes == 1 else f"{minutes} minutes"
