import hashlib
from datetime import UTC, datetime
from uuid import UUID

import pytest

from apps.tasks.domain.attachments import (
    HTML_CONTENT_TYPE,
    MAX_CHUNK_BYTES,
    MAX_FILENAME_LENGTH,
    MCP_MAX_BYTES,
    UI_MAX_BYTES,
    AttachmentChunk,
    AttachmentInfo,
    attachment_markdown,
    attachment_path,
    check_size,
    chunk_bounds,
    content_disposition,
    detect_content_type,
    is_inline,
    is_media,
    normalize_filename,
    requested_range,
    serves_inline,
    sha256_hex,
    storage_key,
)
from apps.tasks.domain.exceptions import (
    AttachmentRangeOutOfBounds,
    FileTooLarge,
    FileTypeNotAllowed,
    InvalidAttachmentName,
    InvalidChunkLength,
    RangeNotSatisfiable,
)
from apps.tasks.domain.timeline import ActivityAuthor

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 16
WEBP = b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 16
PDF = b"%PDF-1.7\n" + b"\x00" * 16
ZIP = b"PK\x03\x04" + b"\x00" * 16
MP4 = b"\x00\x00\x00\x20ftypisom\x00\x00\x02\x00isomiso2avc1mp41" + b"\x00" * 16
M4A = b"\x00\x00\x00\x20ftypM4A \x00\x00\x02\x00M4A isommp42" + b"\x00" * 16
# EBML header whose DocType element (0x4282) says "webm".
WEBM = b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81\x01\x42\x82\x84webm\x42\x87\x81\x04" + b"\x00" * 16
MP3_ID3 = b"ID3\x04\x00\x00\x00\x00\x00\x00" + b"\x00" * 16
# MPEG-1 Layer III, 128 kbit/s, 44.1 kHz: a bare frame header, no ID3 tag.
MP3_FRAME = b"\xff\xfb\x90\x64" + b"\x00" * 16
OGG = b"OggS\x00\x02" + b"\x00" * 16
WAV = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 16
MEDIA_TYPES = ["video/mp4", "audio/mp4", "video/webm", "audio/mpeg", "audio/ogg", "audio/wav"]
ATTACHMENT_ID = UUID("1b4e28ba-2fa1-41d2-883f-0016d3cca427")


@pytest.mark.unit
class TestDetectContentType:
    @pytest.mark.parametrize(
        ("name", "content", "expected"),
        [
            ("shot.png", PNG, "image/png"),
            ("photo.jpg", JPEG, "image/jpeg"),
            ("anim.gif", GIF, "image/gif"),
            ("pic.webp", WEBP, "image/webp"),
            ("spec.pdf", PDF, "application/pdf"),
            ("logs.zip", ZIP, "application/zip"),
            ("empty.zip", b"PK\x05\x06" + b"\x00" * 18, "application/zip"),
            ("clip.mp4", MP4, "video/mp4"),
            ("clip.mp4", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16, "video/mp4"),
            ("song.m4a", M4A, "audio/mp4"),
            ("clip.webm", WEBM, "video/webm"),
            ("song.mp3", MP3_ID3, "audio/mpeg"),
            ("song.mp3", MP3_FRAME, "audio/mpeg"),
            ("song.ogg", OGG, "audio/ogg"),
            ("memo.wav", WAV, "audio/wav"),
        ],
    )
    def test_binary_types_come_from_the_magic_bytes(
        self, name: str, content: bytes, expected: str
    ) -> None:
        assert detect_content_type(name, content) == expected

    def test_the_extension_does_not_decide_a_binary_type(self) -> None:
        assert detect_content_type("report.pdf", PNG) == "image/png"

    @pytest.mark.parametrize("name", ["a.txt", "b.LOG", "c.csv", "d.json", "README.md"])
    def test_utf8_text_with_a_text_extension_is_plain_text(self, name: str) -> None:
        content = "Olá, mundo\n\tcol1,col2\r\n".encode()

        assert detect_content_type(name, content) == "text/plain; charset=utf-8"

    def test_text_with_a_byte_order_mark_is_text(self) -> None:
        assert detect_content_type("a.csv", b"\xef\xbb\xbfa,b\n") == "text/plain; charset=utf-8"

    def test_an_empty_text_file_is_text(self) -> None:
        assert detect_content_type("empty.txt", b"") == "text/plain; charset=utf-8"

    @pytest.mark.parametrize(
        "content",
        [
            b"<!DOCTYPE html><html><script>alert(1)</script>",
            b"  \n<html>",
            b"<HEAD>",
            b"<script>alert(1)</script>",
            b"<iframe src=x>",
            b"<a href=x>hi</a>",
            b"<body onload=alert(1)>",
            b"<!-- c -->",
            b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'>",
            b"<?xml version='1.0'?><svg/>",
            b"\xef\xbb\xbf<html>",
        ],
    )
    def test_html_svg_and_xml_are_refused_even_named_as_text(self, content: bytes) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("notes.txt", content)

    def test_html_renamed_to_png_is_refused(self) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("evil.png", b"<html><script>alert(1)</script></html>")

    def test_text_that_only_mentions_a_tag_later_is_text(self) -> None:
        content = b"Use <b>bold</b> in the template.\n"

        assert detect_content_type("notes.md", content) == "text/plain; charset=utf-8"

    def test_a_word_starting_like_a_tag_is_text(self) -> None:
        assert detect_content_type("x.txt", b"<about the bug>") == "text/plain; charset=utf-8"

    @pytest.mark.parametrize("name", ["image.svg", "run.sh", "noext", "a.png", "page.xhtml"])
    def test_text_needs_a_text_extension(self, name: str) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type(name, b"plain words")

    def test_invalid_utf8_is_not_text(self) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("a.txt", b"\xff\xfe\xfa")

    def test_a_nul_byte_is_not_text(self) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("a.txt", b"abc\x00def")

    @pytest.mark.parametrize("name", ["page.html", "PAGE.HTML", "old.htm", "Old.Htm"])
    def test_utf8_named_html_is_html(self, name: str) -> None:
        # K312: only the extension and valid UTF-8 decide; the page is shown
        # in a sandboxed frame that runs nothing (views.attachment_sandbox_view).
        content = b"<!DOCTYPE html><html><script>alert(1)</script></html>"

        assert detect_content_type(name, content) == HTML_CONTENT_TYPE

    @pytest.mark.parametrize("content", [b"plain words", b"", b"\xef\xbb\xbf<p>hi"])
    def test_any_utf8_text_named_html_is_html(self, content: bytes) -> None:
        assert detect_content_type("page.html", content) == "text/html; charset=utf-8"

    @pytest.mark.parametrize("content", [b"<html>\xff\xfe", b"<html>\x00</html>"])
    def test_html_that_is_not_utf8_text_is_refused(self, content: bytes) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("page.html", content)

    @pytest.mark.parametrize(
        "name", ["image.svg", "data.xml", "page.xhtml", "page.shtml", "page.html.txt", "page.html."]
    )
    def test_svg_xml_and_other_page_names_are_still_refused(self, name: str) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type(name, b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'>")

    @pytest.mark.parametrize(
        ("content", "content_type"),
        [
            # Signatures that are valid UTF-8 too, so the HTML rule could take them.
            (b"%PDF-1.7\n<script>alert(1)</script>", "application/pdf"),
            (b"GIF89a<script>alert(1)</script>", "image/gif"),
            (b"PK\x03\x04<script>alert(1)</script>", "application/zip"),
            (b"RIFF1234WAVE<script>alert(1)</script>", "audio/wav"),
            (b"OggS<script>alert(1)</script>", "audio/ogg"),
            (b"ID3<script>alert(1)</script>", "audio/mpeg"),
            # And one that is not.
            (PNG + b"<html><script>alert(1)</script>", "image/png"),
        ],
    )
    def test_a_binary_signature_wins_over_the_html_name(
        self, content: bytes, content_type: str
    ) -> None:
        # Never HTML by name when the bytes say otherwise, and the other way
        # around: HTML named .png/.pdf/.mp4 has no signature and is refused.
        assert detect_content_type("evil.html", content) == content_type

    @pytest.mark.parametrize("name", ["evil.png", "evil.pdf", "evil.mp4", "evil.mp3", "evil.gif"])
    def test_html_named_as_an_image_pdf_or_media_is_refused(self, name: str) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type(name, b"<!DOCTYPE html><script>alert(1)</script>")

    def test_unknown_binary_is_refused(self) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("a.exe", b"MZ\x90\x00\x03")

    def test_the_extension_does_not_decide_a_media_type(self) -> None:
        assert detect_content_type("notes.txt", MP3_ID3) == "audio/mpeg"

    @pytest.mark.parametrize(
        "content",
        [
            b"plain words",
            b"<html><script>alert(1)</script></html>",
            # ftyp of a brand that is not MP4 audio or video: HEIC, AVIF, QuickTime.
            b"\x00\x00\x00\x18ftypheic" + b"\x00" * 16,
            b"\x00\x00\x00\x18ftypavif" + b"\x00" * 16,
            b"\x00\x00\x00\x14ftypqt  " + b"\x00" * 16,
            b"ftypisom" + b"\x00" * 16,
            # EBML that is not WebM (Matroska).
            b"\x1a\x45\xdf\xa3\xa3\x42\x82\x88matroska" + b"\x00" * 16,
            b"RIFF\x24\x00\x00\x00AVI LIST" + b"\x00" * 16,
            # An AAC (ADTS) frame and frame syncs with reserved fields.
            b"\xff\xf1\x50\x80" + b"\x00" * 16,
            b"\xff\xfb\xf0\x64" + b"\x00" * 16,
            b"\xff\xfb\x9c\x64" + b"\x00" * 16,
            b"\xff\xeb\x90\x64" + b"\x00" * 16,
            b"\xff\xff\xff\xff",
        ],
    )
    def test_a_file_named_as_media_without_its_signature_is_refused(self, content: bytes) -> None:
        with pytest.raises(FileTypeNotAllowed):
            detect_content_type("clip.mp4", content)


@pytest.mark.unit
class TestNormalizeFilename:
    def test_keeps_a_plain_name(self) -> None:
        assert normalize_filename("Relatório final.pdf") == "Relatório final.pdf"

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("../../etc/passwd", "passwd"),
            ("..\\..\\windows\\win.ini", "win.ini"),
            ("/abs/path/shot.png", "shot.png"),
        ],
    )
    def test_drops_any_path(self, raw: str, expected: str) -> None:
        assert normalize_filename(raw) == expected

    def test_drops_control_and_format_characters(self) -> None:
        # U+202E (right-to-left override) makes "gnp.exe" read as "exe.png".
        assert normalize_filename("a\x00b\r\n‮gnp.exe\x7f") == "abgnp.exe"

    def test_trims_whitespace(self) -> None:
        assert normalize_filename("  log.txt \t") == "log.txt"

    def test_composes_unicode(self) -> None:
        assert normalize_filename("Ação.txt") == "Ação.txt"

    @pytest.mark.parametrize("raw", ["", "   ", ".", "..", "a/", "../..", "\x00\x01"])
    def test_rejects_names_with_nothing_left(self, raw: str) -> None:
        with pytest.raises(InvalidAttachmentName, match=r"^The file needs a name\.$"):
            normalize_filename(raw)

    def test_shortens_a_long_name_keeping_its_extension(self) -> None:
        name = normalize_filename("x" * 300 + ".json")

        assert (len(name), name[-5:]) == (MAX_FILENAME_LENGTH, ".json")


@pytest.mark.unit
class TestCheckSize:
    def test_accepts_the_limit(self) -> None:
        check_size(MCP_MAX_BYTES, MCP_MAX_BYTES)

    def test_refuses_one_byte_over(self) -> None:
        with pytest.raises(FileTooLarge, match=r"^File too large \(max 5 MB\)\.$"):
            check_size(MCP_MAX_BYTES + 1, MCP_MAX_BYTES)

    def test_the_ui_limit_is_10_mb(self) -> None:
        with pytest.raises(FileTooLarge, match=r"max 10 MB"):
            check_size(UI_MAX_BYTES + 1, UI_MAX_BYTES)


@pytest.mark.unit
class TestKeysAndPaths:
    def test_the_storage_key_never_holds_the_filename(self) -> None:
        assert storage_key(7, ATTACHMENT_ID) == "ws/7/1b4e28ba-2fa1-41d2-883f-0016d3cca427"

    def test_the_path_quotes_the_name(self) -> None:
        assert attachment_path(ATTACHMENT_ID, "my file?.txt") == (
            "/files/1b4e28ba-2fa1-41d2-883f-0016d3cca427/my%20file%3F.txt"
        )

    def test_sha256_hex(self) -> None:
        assert sha256_hex(b"abc") == hashlib.sha256(b"abc").hexdigest()


def _info(filename: str, content_type: str, size: int = 3) -> AttachmentInfo:
    return AttachmentInfo(
        id=ATTACHMENT_ID,
        task_id=1,
        filename=filename,
        content_type=content_type,
        size=size,
        sha256="",
        uploaded_by=ActivityAuthor("agent", 1, "Coder", "C", "indigo"),
        created_at=datetime(2026, 11, 6, tzinfo=UTC),
        removed=False,
    )


@pytest.mark.unit
class TestIsImage:
    """The rail shows a thumbnail for these (K91.2): the types served inline."""

    @pytest.mark.parametrize("content_type", ["image/png", "image/jpeg", "image/gif", "image/webp"])
    def test_the_four_inline_images(self, content_type: str) -> None:
        assert _info("a", content_type).is_image is True

    @pytest.mark.parametrize(
        "content_type", ["application/pdf", "application/zip", "text/plain; charset=utf-8"]
    )
    def test_nothing_else(self, content_type: str) -> None:
        assert _info("a", content_type).is_image is False


@pytest.mark.unit
class TestIsMarkdown:
    """A .md text file opens beside the card (K360.1), the one kind the
    preview renders as Markdown (domain/previews.py)."""

    @pytest.mark.parametrize("filename", ["plan.md", "PLAN.MD", "a.b.md"])
    def test_a_text_file_named_md(self, filename: str) -> None:
        assert _info(filename, "text/plain; charset=utf-8").is_markdown is True

    @pytest.mark.parametrize(
        ("filename", "content_type"),
        [
            ("notes.txt", "text/plain; charset=utf-8"),
            ("md", "text/plain; charset=utf-8"),
            ("plan.md.txt", "text/plain; charset=utf-8"),
            ("plan.md", "image/png"),
            ("plan.md", "text/html; charset=utf-8"),
        ],
    )
    def test_nothing_else(self, filename: str, content_type: str) -> None:
        assert _info(filename, content_type).is_markdown is False


@pytest.mark.unit
class TestAttachmentMarkdown:
    """The Markdown that shows an attachment (K91): one place for the MCP
    `markdown` field and the UI's paste."""

    PATH = "/files/1b4e28ba-2fa1-41d2-883f-0016d3cca427/a%20b.png"

    @pytest.mark.parametrize("content_type", ["image/png", "image/jpeg", "image/gif", "image/webp"])
    def test_an_image_is_an_image_named_by_its_file(self, content_type: str) -> None:
        assert attachment_markdown("a b.png", self.PATH, content_type) == f"![a b.png]({self.PATH})"

    @pytest.mark.parametrize(
        "content_type", ["application/pdf", "application/zip", "text/plain; charset=utf-8"]
    )
    def test_any_other_file_is_a_link(self, content_type: str) -> None:
        assert attachment_markdown("a b.pdf", self.PATH, content_type) == f"[a b.pdf]({self.PATH})"

    def test_brackets_backslashes_and_backticks_in_the_name_stay_literal(self) -> None:
        markdown = attachment_markdown("a]b[c\\d`e.png", self.PATH, "image/png")

        assert markdown == f"![a\\]b\\[c\\\\d\\`e.png]({self.PATH})"

    def test_the_info_uses_its_own_name_path_and_type(self) -> None:
        info = _info("shot (1).png", "image/png")

        assert info.markdown == (
            "![shot (1).png](/files/1b4e28ba-2fa1-41d2-883f-0016d3cca427/shot%20%281%29.png)"
        )


@pytest.mark.unit
class TestDownloadHeaders:
    @pytest.mark.parametrize("content_type", ["image/png", "image/jpeg", "image/gif", "image/webp"])
    def test_only_the_four_images_show_inline(self, content_type: str) -> None:
        assert is_inline(content_type) is True

    @pytest.mark.parametrize(
        "content_type",
        ["application/pdf", "application/zip", "text/plain; charset=utf-8", HTML_CONTENT_TYPE],
    )
    def test_everything_else_downloads(self, content_type: str) -> None:
        assert is_inline(content_type) is False
        assert serves_inline(content_type) is False

    @pytest.mark.parametrize("content_type", MEDIA_TYPES)
    def test_audio_and_video_play_in_place_but_are_not_images(self, content_type: str) -> None:
        # Served inline for <video>/<audio> (K311), never drawn as a picture:
        # no thumbnail, no ![..] in Markdown.
        assert (is_media(content_type), serves_inline(content_type)) == (True, True)
        assert is_inline(content_type) is False
        assert _info("a", content_type).is_image is False
        assert (
            attachment_markdown("a.mp4", "/files/x/a.mp4", content_type)
            == "[a.mp4](/files/x/a.mp4)"
        )

    @pytest.mark.parametrize(
        "content_type", ["image/png", "application/pdf", "text/plain; charset=utf-8"]
    )
    def test_nothing_else_is_media(self, content_type: str) -> None:
        assert is_media(content_type) is False

    def test_the_images_still_show_inline(self) -> None:
        assert serves_inline("image/webp") is True

    def test_an_ascii_name(self) -> None:
        assert content_disposition("log.txt", inline=False) == (
            "attachment; filename=\"log.txt\"; filename*=UTF-8''log.txt"
        )

    def test_a_unicode_name_gets_an_ascii_fallback_and_rfc_5987(self) -> None:
        assert content_disposition("Relatório final.png", inline=True) == (
            "inline; filename=\"Relat_rio final.png\"; filename*=UTF-8''Relat%C3%B3rio%20final.png"
        )

    def test_quotes_and_backslashes_cannot_break_out_of_the_header(self) -> None:
        header = content_disposition('a"; filename=evil.html\\.txt', inline=False)

        assert header == (
            'attachment; filename="a_; filename=evil.html_.txt"; '
            "filename*=UTF-8''a%22%3B%20filename%3Devil.html%5C.txt"
        )


@pytest.mark.unit
class TestChunkBounds:
    """Reading an attachment in pieces (K169): offset and length in bytes."""

    def test_a_piece_in_the_middle_is_as_long_as_asked(self) -> None:
        assert chunk_bounds(size=10, offset=3, length=4) == 4

    def test_the_last_piece_is_cut_at_the_end_of_the_file(self) -> None:
        assert chunk_bounds(size=10, offset=8, length=4) == 2

    def test_a_file_of_exactly_one_piece_comes_whole(self) -> None:
        assert chunk_bounds(size=MAX_CHUNK_BYTES, offset=0, length=MAX_CHUNK_BYTES) == (
            MAX_CHUNK_BYTES
        )

    def test_an_empty_file_has_one_empty_piece_at_offset_0(self) -> None:
        assert chunk_bounds(size=0, offset=0, length=MAX_CHUNK_BYTES) == 0

    @pytest.mark.parametrize(("size", "offset"), [(10, 10), (10, 11), (0, 1)])
    def test_an_offset_at_or_past_the_end_is_refused(self, size: int, offset: int) -> None:
        with pytest.raises(
            AttachmentRangeOutOfBounds,
            match=rf"^offset {offset} is past the end of the attachment \({size} bytes\)\.$",
        ):
            chunk_bounds(size=size, offset=offset, length=1)

    def test_a_negative_offset_is_refused(self) -> None:
        with pytest.raises(AttachmentRangeOutOfBounds, match=r"^offset -1 is past"):
            chunk_bounds(size=10, offset=-1, length=1)

    @pytest.mark.parametrize("length", [0, -1, MAX_CHUNK_BYTES + 1])
    def test_a_length_outside_1_to_1_mb_is_refused(self, length: int) -> None:
        with pytest.raises(InvalidChunkLength, match=r"^'length' must be between 1 and 1048576\.$"):
            chunk_bounds(size=10, offset=0, length=length)


@pytest.mark.unit
class TestAttachmentChunk:
    def test_a_piece_before_the_end_says_where_to_continue(self) -> None:
        chunk = AttachmentChunk(
            _info("a.log", "text/plain; charset=utf-8", size=10), offset=3, data=b"abcd"
        )

        assert (chunk.length, chunk.has_more, chunk.next_offset) == (4, True, 7)

    def test_its_content_range_names_the_bytes_and_the_size(self) -> None:
        chunk = AttachmentChunk(_info("a.mp4", "video/mp4", size=10), offset=3, data=b"abcd")

        assert chunk.content_range == "bytes 3-6/10"

    def test_the_last_piece_has_nothing_more(self) -> None:
        chunk = AttachmentChunk(
            _info("a.log", "text/plain; charset=utf-8", size=10), offset=8, data=b"ab"
        )

        assert (chunk.length, chunk.has_more, chunk.next_offset) == (2, False, None)


@pytest.mark.unit
class TestRequestedRange:
    """A Range header (K311) as (offset, length): one range of bytes, read
    at most MAX_CHUNK_BYTES at a time, so no request reads a whole file."""

    @pytest.mark.parametrize(
        ("header", "expected"),
        [
            ("bytes=0-0", (0, 1)),
            ("bytes=0-1", (0, 2)),
            ("bytes=2-5", (2, 4)),
            ("bytes=4-", (4, 6)),
            ("bytes=8-99", (8, 2)),
            ("bytes=9-9", (9, 1)),
            ("bytes=-3", (7, 3)),
            ("bytes=-99", (0, 10)),
            ("BYTES=1-2", (1, 2)),
        ],
    )
    def test_one_range_of_bytes(self, header: str, expected: tuple[int, int]) -> None:
        assert requested_range(header, size=10) == expected

    @pytest.mark.parametrize("header", ["bytes=0-", "bytes=0-99999999", "bytes=-99999999"])
    def test_a_long_range_is_cut_to_one_piece(self, header: str) -> None:
        assert requested_range(header, size=10 * MAX_CHUNK_BYTES) == (0, MAX_CHUNK_BYTES)

    def test_the_end_of_a_long_file_is_one_piece_from_its_start(self) -> None:
        assert requested_range("bytes=5-", size=5 + 3 * MAX_CHUNK_BYTES) == (5, MAX_CHUNK_BYTES)

    @pytest.mark.parametrize("header", ["items=0-1", "none", ""])
    def test_another_unit_is_ignored(self, header: str) -> None:
        assert requested_range(header, size=10) is None

    @pytest.mark.parametrize(
        "header",
        [
            "bytes=10-",  # starts at the end
            "bytes=11-20",
            "bytes=-0",  # nothing from the end
            "bytes=5-4",  # ends before it starts
            "bytes=-",
            "bytes=",
            "bytes=0-1,4-5",  # several ranges
            "bytes=0-1, 4-5",
            "bytes=--1",
            "bytes=-1-2",
            "bytes= 0-1",
            "bytes=0x1-2",
            "bytes=+1-2",
            "bytes=1.0-2",
            "bytes=\u0661-2",  # an Arabic-Indic one, which int() would take
            "bytes=0-1\n",
            "bytes=1234567890123456-",  # more digits than any file has
            "bytes=0-" + "9" * 5000,  # would raise ValueError in int()
        ],
    )
    def test_a_bad_or_unsatisfiable_range_is_refused(self, header: str) -> None:
        with pytest.raises(
            RangeNotSatisfiable, match=r"^Range not satisfiable for 10 bytes\.$"
        ) as exc:
            requested_range(header, size=10)

        assert exc.value.size == 10

    def test_an_empty_file_has_no_range(self) -> None:
        with pytest.raises(RangeNotSatisfiable):
            requested_range("bytes=0-", size=0)
