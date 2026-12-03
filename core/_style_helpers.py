import re

INLINE_STYLE = re.compile(r'style="([^"]*)"')


def raw_agent_color_styles(html: str, key: str) -> tuple[list[str], list[str]]:
    """Split the inline styles in `html` that mention the palette `key` into
    (styles that paint `var(--agent-<key>)`, styles that still use the bare key).

    A bare key is not a CSS color for most keys (`slate`, `olive` paint nothing,
    `orange` paints the browser's orange, not the AA token), so templates must
    only ever reach a palette color through its token.
    """
    token = f"var(--agent-{key})"
    styles = INLINE_STYLE.findall(html)
    with_token = [style for style in styles if token in style]
    raw = [style for style in styles if key in style.replace(token, "")]
    return with_token, raw
