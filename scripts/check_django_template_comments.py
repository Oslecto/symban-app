"""Fail when a Django template has a {# ... #} comment that spans multiple lines.

Django's {# #} only works on a single line. A line-break inside silently breaks
template rendering: the rest of the file leaks into the HTML output, blocks
disappear, etc. Use {% comment %} ... {% endcomment %} for multi-line.
"""

import sys

OPEN = "{#"
CLOSE = "#}"


def find_unclosed_comments(path: str) -> list[tuple[int, str]]:
    """Return (line_number, line_content) tuples for any {# without #} on the same line."""
    offenders: list[tuple[int, str]] = []
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, start=1):
            i = 0
            while True:
                start = line.find(OPEN, i)
                if start == -1:
                    break
                end = line.find(CLOSE, start + len(OPEN))
                if end == -1:
                    offenders.append((lineno, line.rstrip()))
                    break
                i = end + len(CLOSE)
    return offenders


def main(paths: list[str]) -> int:
    rc = 0
    for path in paths:
        for lineno, content in find_unclosed_comments(path):
            print(
                f"{path}:{lineno}: multi-line {{# #}} comment detected. "
                f"Use {{% comment %}}...{{% endcomment %}} for multi-line.\n"
                f"  {content}",
                file=sys.stderr,
            )
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
