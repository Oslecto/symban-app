"""Images for the Account photo tests (K219.3)."""

import io

from PIL import Image


def png(width: int = 300, height: int = 200, color: tuple[int, int, int] = (200, 30, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), color).save(buffer, "PNG")
    return buffer.getvalue()


def is_square_webp(data: bytes) -> bool:
    image = Image.open(io.BytesIO(data))
    return (image.format, image.size) == ("WEBP", (256, 256))
