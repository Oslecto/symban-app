import io
from uuid import UUID

import pytest
from PIL import Image

from apps.agents.domain.exceptions import (
    ImageTooLarge,
    ImageTooManyPixels,
    UnreadableImage,
    UnsupportedImageType,
)
from apps.agents.domain.images import (
    AVATAR_SIZE,
    MAX_IMAGE_BYTES,
    avatar_key,
    avatar_path,
    process_avatar,
)

RED = (255, 0, 0)
BLUE = (0, 0, 255)
# EXIF tag 0x0112: 6 = the camera was turned, show it rotated 90° clockwise.
ORIENTATION = 0x0112


def _encode(image: Image.Image, fmt: str, **options: object) -> bytes:
    buffer = io.BytesIO()
    image.save(buffer, fmt, **options)
    return buffer.getvalue()


def _halves(width: int, height: int, mode: str = "RGB") -> Image.Image:
    """Left half red, right half blue: shows how the image was turned."""
    image = Image.new(mode, (width, height), BLUE)
    image.paste(RED, (0, 0, width // 2, height))
    return image


def _open(data: bytes) -> Image.Image:
    image = Image.open(io.BytesIO(data))
    image.load()
    return image


def _close(pixel: tuple[int, ...], color: tuple[int, int, int]) -> bool:
    """Lossy formats move colors a little."""
    return all(abs(a - b) <= 40 for a, b in zip(pixel[:3], color, strict=True))


@pytest.mark.unit
class TestProcessAvatar:
    @pytest.mark.parametrize(
        ("fmt", "mode"),
        [("PNG", "RGB"), ("PNG", "RGBA"), ("PNG", "P"), ("JPEG", "RGB"), ("WEBP", "RGB")],
    )
    def test_a_valid_image_comes_out_a_256_square_webp(self, fmt: str, mode: str) -> None:
        source = _encode(_halves(400, 300).convert(mode), fmt)

        out = _open(process_avatar(source))

        assert (out.format, out.size) == ("WEBP", (256, 256))

    def test_crops_the_center_of_a_wide_image(self) -> None:
        # 600x200, red in the middle third: the square crop is all red.
        image = Image.new("RGB", (600, 200), BLUE)
        image.paste(RED, (200, 0, 400, 200))

        out = _open(process_avatar(_encode(image, "PNG"))).convert("RGB")

        corners = [out.getpixel(xy) for xy in [(2, 2), (253, 2), (2, 253), (253, 253)]]
        assert all(_close(p, RED) for p in corners), corners  # type: ignore[arg-type] # RGB pixels are tuples

    def test_a_small_image_is_enlarged(self) -> None:
        out = _open(process_avatar(_encode(_halves(20, 20), "PNG")))

        assert out.size == (AVATAR_SIZE, AVATAR_SIZE)

    def test_keeps_transparency(self) -> None:
        clear = Image.new("RGBA", (64, 64), (0, 0, 0, 0))

        out = _open(process_avatar(_encode(clear, "PNG")))

        assert (out.mode, out.getpixel((128, 128))) == ("RGBA", (0, 0, 0, 0))

    def test_turns_a_jpeg_by_its_exif_orientation(self) -> None:
        exif = Image.Exif()
        exif[ORIENTATION] = 6
        # 60x30 stored sideways: shown turned clockwise it is 30x60 with the
        # red half on top, so the center square is red above, blue below.
        source = _encode(_halves(60, 30), "JPEG", exif=exif.tobytes(), quality=95)

        out = _open(process_avatar(source)).convert("RGB")

        top, bottom = out.getpixel((128, 30)), out.getpixel((128, 225))
        assert (_close(top, RED), _close(bottom, BLUE)) == (True, True), (top, bottom)  # type: ignore[arg-type] # RGB pixels are tuples

    def test_drops_every_piece_of_metadata(self) -> None:
        exif = Image.Exif()
        exif[ORIENTATION] = 1
        exif[0x010F] = "Camera maker"
        source = _encode(_halves(80, 80), "JPEG", exif=exif.tobytes(), icc_profile=b"icc")

        out = _open(process_avatar(source))

        assert (dict(out.getexif()), out.info.get("icc_profile"), out.info.get("xmp")) == (
            {},
            None,
            None,
        )
        assert b"Camera maker" not in process_avatar(source)

    def test_an_animated_webp_keeps_its_first_frame(self) -> None:
        frames = [Image.new("RGB", (32, 32), RED), Image.new("RGB", (32, 32), BLUE)]
        source = _encode(frames[0], "WEBP", save_all=True, append_images=frames[1:])

        out = _open(process_avatar(source))

        assert (getattr(out, "n_frames", 1), _close(out.convert("RGB").getpixel((5, 5)), RED)) == (  # type: ignore[arg-type] # RGB pixels are tuples
            1,
            True,
        )

    @pytest.mark.parametrize(
        "source",
        [
            pytest.param(_encode(_halves(10, 10), "GIF"), id="gif"),
            pytest.param(_encode(_halves(10, 10), "BMP"), id="bmp"),
            pytest.param(_encode(_halves(10, 10), "TIFF"), id="tiff"),
            pytest.param(
                b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>',
                id="svg",
            ),
            pytest.param(b'<?xml version="1.0"?>\n<svg></svg>', id="svg-with-xml-declaration"),
            pytest.param(b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00", id="heic"),
        ],
    )
    def test_other_image_types_are_refused(self, source: bytes) -> None:
        with pytest.raises(UnsupportedImageType, match=r"^Use a PNG, JPEG or WebP image\.$"):
            process_avatar(source)

    @pytest.mark.parametrize(
        "source",
        [
            pytest.param(b"just some text", id="text"),
            pytest.param(b"", id="empty"),
            pytest.param(_encode(_halves(300, 300), "PNG")[:200], id="truncated-png"),
            pytest.param(_encode(_halves(300, 300), "JPEG")[:300], id="truncated-jpeg"),
            pytest.param(_encode(_halves(300, 300), "WEBP")[:60], id="truncated-webp"),
        ],
    )
    def test_what_is_not_a_readable_image_is_refused(self, source: bytes) -> None:
        with pytest.raises(UnreadableImage, match=r"^This file is not an image we can read\.$"):
            process_avatar(source)

    def test_a_file_over_2_mb_is_refused_with_its_size(self) -> None:
        source = b"\x89PNG" + bytes(int(3.4 * 1024 * 1024) - 4)

        with pytest.raises(ImageTooLarge, match=r"^This image is 3\.4 MB\. The limit is 2 MB\.$"):
            process_avatar(source)

    def test_the_size_is_rounded_up_so_it_never_reads_as_the_limit(self) -> None:
        with pytest.raises(ImageTooLarge, match=r"^This image is 2\.1 MB\."):
            process_avatar(bytes(MAX_IMAGE_BYTES + 1))

    def test_2_mb_exactly_is_allowed_through_the_size_check(self) -> None:
        # Not an image, but the size is fine: refused for what it is.
        with pytest.raises(UnreadableImage):
            process_avatar(bytes(MAX_IMAGE_BYTES))

    def test_over_40_megapixels_is_refused_before_decoding(self) -> None:
        # 8000x5001 = 40,008,000 pixels in a few KB of PNG.
        source = _encode(Image.new("1", (8000, 5001)), "PNG")

        with pytest.raises(
            ImageTooManyPixels,
            match=r"^This image is too large\. Use one under 6000 \u00d7 6000 px\.$",
        ):
            process_avatar(source)

    def test_40_megapixels_exactly_is_allowed(self) -> None:
        source = _encode(Image.new("1", (8000, 5000)), "PNG")

        assert _open(process_avatar(source)).size == (256, 256)

    def test_a_decompression_bomb_is_refused_as_too_many_pixels(self) -> None:
        # Past Pillow's own guard (2 x MAX_IMAGE_PIXELS), which raises on open.
        side = int((2 * Image.MAX_IMAGE_PIXELS) ** 0.5) + 10  # type: ignore[operator] # set by Pillow, never None here
        source = _encode(Image.new("1", (side, side)), "PNG")

        with pytest.raises(ImageTooManyPixels):
            process_avatar(source)


@pytest.mark.unit
def test_the_avatar_key_is_its_id_under_avatars() -> None:
    image_id = UUID("12345678-1234-5678-1234-567812345678")

    assert avatar_key(image_id) == "avatars/12345678-1234-5678-1234-567812345678.webp"


def test_the_avatar_path_is_the_url_that_serves_it() -> None:
    image_id = UUID("12345678-1234-5678-1234-567812345678")

    assert avatar_path(image_id) == "/avatars/12345678-1234-5678-1234-567812345678.webp"
