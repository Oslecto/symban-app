"""Profile images (K219): what is accepted and what is kept.

Pure: bytes in, bytes out, no storage. Pillow decodes in memory only.
"""

import io
import math
import warnings
from uuid import UUID

from PIL import Image, ImageOps, UnidentifiedImageError

from apps.agents.domain.exceptions import (
    ImageTooLarge,
    ImageTooManyPixels,
    UnreadableImage,
    UnsupportedImageType,
)

MEGABYTE = 1024 * 1024
MAX_IMAGE_BYTES = 2 * MEGABYTE
# 40 MP: a photo from any phone fits; past it, decoding could take hundreds
# of MB of memory (a small file can declare a huge canvas).
MAX_IMAGE_PIXELS = 40_000_000
AVATAR_SIZE = 256
WEBP_QUALITY = 85

# Decided by the bytes, never by a filename or a declared content type.
# Only these decoders ever run on what a person or agent sends.
ACCEPTED_FORMATS = ("PNG", "JPEG", "WEBP")

# What Pillow raises on truncated or corrupt data, reading the header or
# decoding the pixels.
_CORRUPT = (OSError, SyntaxError, ValueError)

# Images people often try that are refused for their type, not as
# unreadable: GIF, BMP, TIFF, HEIC/HEIF/AVIF, ICO. Checked only after
# Pillow found none of the accepted formats, and never decoded.
_REFUSED_SIGNATURES = (b"GIF87a", b"GIF89a", b"BM", b"II*\x00", b"MM\x00*", b"\x00\x00\x01\x00")
_REFUSED_BRANDS = (b"heic", b"heix", b"hevc", b"heim", b"heis", b"mif1", b"msf1", b"avif", b"avis")


def avatar_key(image_id: UUID) -> str:
    """Where an image's bytes are stored: only its random id, no name."""
    return f"avatars/{image_id}.webp"


def avatar_path(image_id: UUID) -> str:
    """The URL path that serves an image (apps/agents/urls.py), to a person
    signed in to its workspace or an agent with an MCP token of it."""
    return f"/avatars/{image_id}.webp"


def process_avatar(data: bytes) -> bytes:
    """The profile picture to keep for an uploaded image: turned upright
    (EXIF orientation), cut to the centered square, 256x256 (smaller ones
    are enlarged), WebP at quality 85, with no metadata at all (EXIF, GPS,
    ICC, XMP).

    Raises ImageTooLarge (over 2 MB), UnsupportedImageType (an image of
    another type, SVG included), ImageTooManyPixels (over 40 MP) or
    UnreadableImage (anything else, truncated files included).
    """
    check_image_size(len(data))
    image = _decode(data)
    upright = ImageOps.exif_transpose(image.convert("RGBA" if _has_alpha(image) else "RGB"))
    square = ImageOps.fit(upright, (AVATAR_SIZE, AVATAR_SIZE), Image.Resampling.LANCZOS)
    # A new image from the pixels alone: nothing of the source's info
    # (exif, icc_profile, xmp) can reach the encoder.
    clean = Image.frombytes(square.mode, square.size, square.tobytes())
    out = io.BytesIO()
    clean.save(out, "WEBP", quality=WEBP_QUALITY)
    return out.getvalue()


def check_image_size(size: int) -> None:
    """Raise ImageTooLarge over 2 MB. Public so an adapter can refuse an
    upload by its declared size before reading it (K219.3), and MCP a base64
    text by its decoded size before decoding it (K219.2)."""
    if size > MAX_IMAGE_BYTES:
        # Rounded up: 2.01 MB never reads as "2.0 MB, the limit is 2 MB".
        megabytes = math.ceil(size * 10 / MEGABYTE) / 10
        raise ImageTooLarge(megabytes, MAX_IMAGE_BYTES // MEGABYTE)


def _decode(data: bytes) -> Image.Image:
    """The first frame, fully decoded, of an accepted image."""
    try:
        # Pillow warns between its own limit and twice it; ours is lower and
        # checked below, so the warning says nothing new.
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", Image.DecompressionBombWarning)
            image = Image.open(io.BytesIO(data), formats=ACCEPTED_FORMATS)
    except Image.DecompressionBombError as exc:
        raise ImageTooManyPixels() from exc
    except UnidentifiedImageError as exc:
        raise UnsupportedImageType() if _is_refused_image(data) else UnreadableImage() from exc
    except _CORRUPT as exc:
        raise UnreadableImage() from exc
    # Open reads only the header: refuse a huge canvas before decoding it.
    if image.width * image.height > MAX_IMAGE_PIXELS:
        raise ImageTooManyPixels()
    try:
        image.load()
    except _CORRUPT as exc:
        raise UnreadableImage() from exc
    return image


def _has_alpha(image: Image.Image) -> bool:
    return "A" in image.getbands() or "transparency" in image.info


def _is_refused_image(data: bytes) -> bool:
    if data.startswith(_REFUSED_SIGNATURES):
        return True
    if data[4:8] == b"ftyp" and data[8:12] in _REFUSED_BRANDS:
        return True
    head = data[:1024].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    return head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in head)
