def _luminance(hex_color: str) -> float:
    channels = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    linear = [c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast(foreground: str, background: str) -> float:
    """WCAG 2.x contrast ratio between two `#rrggbb` colors (AA text: >= 4.5)."""
    lighter, darker = sorted((_luminance(foreground), _luminance(background)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def contrast_with_white(hex_color: str) -> float:
    """WCAG 2.x contrast ratio between `#rrggbb` and white (AA text: >= 4.5)."""
    return contrast(hex_color, "#ffffff")


def mix(color: str, other: str, weight: float) -> str:
    """CSS `color-mix(in srgb, color weight, other)` for `#rrggbb` colors."""
    channels = (
        round(int(color[i : i + 2], 16) * weight + int(other[i : i + 2], 16) * (1 - weight))
        for i in (1, 3, 5)
    )
    return "#" + "".join(f"{channel:02x}" for channel in channels)
