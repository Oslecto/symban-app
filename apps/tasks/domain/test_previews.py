from datetime import UTC, datetime
from uuid import UUID

import pytest

from apps.tasks.domain.attachments import HTML_CONTENT_TYPE, TEXT_CONTENT_TYPE, AttachmentInfo
from apps.tasks.domain.previews import (
    CSV_COLUMN_LIMIT,
    CSV_ROW_LIMIT,
    MARKDOWN_PREVIEW_CHARS,
    TEXT_PREVIEW_BYTES,
    AttachmentNav,
    CsvTable,
    PreviewKind,
    build_preview,
    format_json,
    is_text_kind,
    navigation,
    parse_csv,
    preview_kind,
)
from apps.tasks.domain.timeline import ActivityAuthor


def _info(
    name: str, content_type: str = TEXT_CONTENT_TYPE, size: int = 10, n: int = 1
) -> AttachmentInfo:
    return AttachmentInfo(
        id=UUID(int=n),
        task_id=7,
        filename=name,
        content_type=content_type,
        size=size,
        sha256="0" * 64,
        uploaded_by=ActivityAuthor(kind="person", id=1, name="Ana", initials="A", color=""),
        created_at=datetime(2026, 11, 21, tzinfo=UTC),
        removed=False,
    )


@pytest.mark.unit
class TestPreviewKind:
    @pytest.mark.parametrize(
        ("content_type", "filename", "kind"),
        [
            (TEXT_CONTENT_TYPE, "notes.md", PreviewKind.MARKDOWN),
            (TEXT_CONTENT_TYPE, "NOTES.MD", PreviewKind.MARKDOWN),
            (TEXT_CONTENT_TYPE, "build.txt", PreviewKind.TEXT),
            (TEXT_CONTENT_TYPE, "build.log", PreviewKind.TEXT),
            (TEXT_CONTENT_TYPE, "payload.json", PreviewKind.JSON),
            (TEXT_CONTENT_TYPE, "leads.csv", PreviewKind.CSV),
            # Stored as text before a rename: still text, never a page.
            (TEXT_CONTENT_TYPE, "renamed.html", PreviewKind.TEXT),
            ("image/png", "shot.png", PreviewKind.IMAGE),
            ("image/jpeg", "shot.md", PreviewKind.IMAGE),
            ("image/gif", "a.gif", PreviewKind.IMAGE),
            ("image/webp", "a.webp", PreviewKind.IMAGE),
            ("application/pdf", "spec.pdf", PreviewKind.PDF),
            ("video/mp4", "clip.mp4", PreviewKind.VIDEO),
            ("video/webm", "clip.webm", PreviewKind.VIDEO),
            ("audio/mp4", "song.m4a", PreviewKind.AUDIO),
            ("audio/mpeg", "song.mp3", PreviewKind.AUDIO),
            ("audio/ogg", "song.ogg", PreviewKind.AUDIO),
            ("audio/wav", "memo.wav", PreviewKind.AUDIO),
            # The stored type decides, not the name.
            ("audio/mpeg", "clip.mp4", PreviewKind.AUDIO),
            (HTML_CONTENT_TYPE, "page.html", PreviewKind.HTML),
            (HTML_CONTENT_TYPE, "page.htm", PreviewKind.HTML),
            (HTML_CONTENT_TYPE, "renamed.txt", PreviewKind.HTML),
            ("application/zip", "export.zip", PreviewKind.NONE),
            ("application/octet-stream", "notes.md", PreviewKind.NONE),
        ],
    )
    def test_comes_from_the_stored_type_then_the_extension(
        self, content_type: str, filename: str, kind: PreviewKind
    ) -> None:
        assert preview_kind(content_type, filename) is kind

    @pytest.mark.parametrize(
        ("kind", "text"),
        [
            (PreviewKind.MARKDOWN, True),
            (PreviewKind.TEXT, True),
            (PreviewKind.JSON, True),
            (PreviewKind.CSV, True),
            (PreviewKind.IMAGE, False),
            (PreviewKind.PDF, False),
            (PreviewKind.HTML, False),
            (PreviewKind.NONE, False),
        ],
    )
    def test_only_the_text_kinds_read_the_bytes(self, kind: PreviewKind, text: bool) -> None:
        assert is_text_kind(kind) is text


@pytest.mark.unit
class TestFormatJson:
    def test_valid_json_is_indented_keeping_non_ascii(self) -> None:
        assert format_json('{"a":[1,2],"nome":"João"}') == (
            '{\n  "a": [\n    1,\n    2\n  ],\n  "nome": "João"\n}'
        )

    @pytest.mark.parametrize("text", ["{not json", "", '{"a": 1'])
    def test_invalid_json_is_none(self, text: str) -> None:
        assert format_json(text) is None

    def test_nesting_too_deep_to_parse_is_none(self) -> None:
        assert format_json("[" * 100_000 + "]" * 100_000) is None


@pytest.mark.unit
class TestParseCsv:
    def test_commas_give_a_header_and_rows(self) -> None:
        table = parse_csv("id,company\n1,Atlas\n2,Casa Verde\n")

        assert table == CsvTable(
            header=("id", "company"),
            rows=(("1", "Atlas"), ("2", "Casa Verde")),
            numeric=(True, False),
            truncated=False,
        )

    def test_semicolons_too(self) -> None:
        table = parse_csv("id;value\n1;7,50\n2;12\n")

        assert table == CsvTable(
            header=("id", "value"),
            rows=(("1", "7,50"), ("2", "12")),
            numeric=(True, True),
            truncated=False,
        )

    def test_tabs_too(self) -> None:
        table = parse_csv("a\tb\nx\ty\n")

        assert table is not None
        assert table.header == ("a", "b")

    def test_quoted_fields_keep_their_delimiter(self) -> None:
        table = parse_csv('name,city\n"Ferro, Cia",Itajai\n')

        assert table is not None
        assert table.rows == (("Ferro, Cia", "Itajai"),)

    def test_a_single_column_defaults_to_commas(self) -> None:
        table = parse_csv("name\nAna\nBia\n")

        assert table == CsvTable(
            header=("name",), rows=(("Ana",), ("Bia",)), numeric=(False,), truncated=False
        )

    def test_a_byte_order_mark_is_not_part_of_the_header(self) -> None:
        table = parse_csv("﻿id,name\n1,Ana\n")

        assert table is not None
        assert table.header == ("id", "name")

    def test_numbers_are_numeric_only_when_every_filled_cell_is_one(self) -> None:
        table = parse_csv("a,b,c,d\n-1.5,1,,x\n+2,1.234,,\n3,abc,,\n")

        assert table is not None
        # c is empty all the way down: no numbers, so not numeric.
        assert table.numeric == (True, False, False, False)

    def test_more_than_the_limit_keeps_the_first_rows_and_says_so(self) -> None:
        lines = ["n"] + [str(i) for i in range(CSV_ROW_LIMIT + 5)]

        table = parse_csv("\n".join(lines))

        assert table is not None
        assert len(table.rows) == CSV_ROW_LIMIT
        assert table.rows[-1] == (str(CSV_ROW_LIMIT - 1),)
        assert table.truncated is True

    def test_exactly_the_limit_is_not_truncated(self) -> None:
        lines = ["n"] + [str(i) for i in range(CSV_ROW_LIMIT)]

        table = parse_csv("\n".join(lines))

        assert table is not None
        assert (len(table.rows), table.truncated) == (CSV_ROW_LIMIT, False)

    @pytest.mark.parametrize(
        "text",
        [
            "",
            "a,b\n1,2,3\n",  # a row wider than the header
            "a,b,c\n1,2\n",  # a row narrower than the header
            'a,b\n"open,1\n',  # a quote that never closes
        ],
    )
    def test_broken_csv_is_none(self, text: str) -> None:
        assert parse_csv(text) is None

    def test_aligned_rows_pair_each_cell_with_its_columns_alignment(self) -> None:
        table = parse_csv("id,name\n1,Ana\n2,Bia\n")

        assert table is not None
        assert table.aligned_rows == (
            (("1", True), ("Ana", False)),
            (("2", True), ("Bia", False)),
        )

    def test_up_to_the_column_limit_is_a_table(self) -> None:
        table = parse_csv(",".join(["h"] * CSV_COLUMN_LIMIT))

        assert table is not None
        assert len(table.header) == CSV_COLUMN_LIMIT

    def test_wider_than_the_column_limit_is_none(self) -> None:
        # 1 MB of commas would be a million columns and megabytes of HTML.
        assert parse_csv(",".join(["h"] * (CSV_COLUMN_LIMIT + 1))) is None

    def test_blank_lines_are_skipped(self) -> None:
        table = parse_csv("a,b\n\n1,2\n")

        assert table is not None
        assert table.rows == (("1", "2"),)


@pytest.mark.unit
class TestBuildPreview:
    def test_markdown_keeps_the_source(self) -> None:
        preview = build_preview(_info("a.md", size=8), b"# Title\n")

        assert (preview.kind, preview.text, preview.truncated) == (
            PreviewKind.MARKDOWN,
            "# Title\n",
            False,
        )

    def test_markdown_up_to_the_limit_is_formatted(self) -> None:
        source = b"[" * MARKDOWN_PREVIEW_CHARS

        preview = build_preview(_info("a.md", size=len(source)), source)

        assert (preview.kind, len(preview.text), preview.markdown_too_long) == (
            PreviewKind.MARKDOWN,
            MARKDOWN_PREVIEW_CHARS,
            False,
        )

    def test_markdown_over_the_limit_shows_as_text(self) -> None:
        # markdown-it is superlinear on some inputs (1 MB of "[" took 14 s):
        # past the limit the file never reaches the renderer.
        source = b"[" * (MARKDOWN_PREVIEW_CHARS + 1)

        preview = build_preview(_info("a.md", size=len(source)), source)

        assert (preview.kind, preview.lines, preview.markdown_too_long) == (
            PreviewKind.TEXT,
            ("[" * (MARKDOWN_PREVIEW_CHARS + 1),),
            True,
        )

    def test_text_is_split_into_lines(self) -> None:
        preview = build_preview(_info("a.log"), b"one\ntwo\r\nthree")

        assert (preview.kind, preview.lines) == (PreviewKind.TEXT, ("one", "two", "three"))

    def test_bytes_that_are_not_utf8_are_replaced(self) -> None:
        preview = build_preview(_info("a.txt"), b"ol\xc3")

        assert preview.text == "ol�"

    def test_valid_json_is_indented_lines(self) -> None:
        preview = build_preview(_info("a.json"), b'{"a":1}')

        assert (preview.kind, preview.lines) == (PreviewKind.JSON, ("{", '  "a": 1', "}"))

    def test_invalid_json_shows_as_text(self) -> None:
        preview = build_preview(_info("a.json"), b"{nope")

        assert (preview.kind, preview.lines) == (PreviewKind.TEXT, ("{nope",))

    def test_csv_is_a_table(self) -> None:
        preview = build_preview(_info("a.csv"), b"a;b\n1;2\n")

        assert preview.kind is PreviewKind.CSV
        assert preview.table == CsvTable(
            header=("a", "b"), rows=(("1", "2"),), numeric=(True, True), truncated=False
        )

    def test_broken_csv_shows_as_text(self) -> None:
        preview = build_preview(_info("a.csv"), b"a,b\n1,2,3\n")

        assert (preview.kind, preview.table, preview.lines) == (
            PreviewKind.TEXT,
            None,
            ("a,b", "1,2,3"),
        )

    def test_a_file_bigger_than_what_was_read_is_truncated(self) -> None:
        preview = build_preview(_info("a.txt", size=TEXT_PREVIEW_BYTES + 1), b"x" * 3)

        assert preview.truncated is True

    def test_what_was_read_whole_is_not_truncated(self) -> None:
        preview = build_preview(_info("a.txt", size=3), b"abc")

        assert preview.truncated is False

    @pytest.mark.parametrize(
        ("content_type", "kind"),
        [
            ("image/png", PreviewKind.IMAGE),
            ("application/pdf", PreviewKind.PDF),
            ("application/zip", PreviewKind.NONE),
        ],
    )
    def test_binary_kinds_carry_no_text(self, content_type: str, kind: PreviewKind) -> None:
        preview = build_preview(_info("f", content_type=content_type, size=99), b"")

        assert (preview.kind, preview.text, preview.lines, preview.table, preview.truncated) == (
            kind,
            "",
            (),
            None,
            False,
        )

    def test_html_is_framed_not_read_and_says_when_only_its_start_is_served(self) -> None:
        # K312: /sandbox serves at most TEXT_PREVIEW_BYTES, like the text
        # previews; the strip says so for a bigger page.
        small = build_preview(_info("a.html", HTML_CONTENT_TYPE, size=TEXT_PREVIEW_BYTES), b"")
        big = build_preview(_info("a.html", HTML_CONTENT_TYPE, size=TEXT_PREVIEW_BYTES + 1), b"")

        assert (small.kind, small.text, small.truncated) == (PreviewKind.HTML, "", False)
        assert (big.kind, big.text, big.truncated) == (PreviewKind.HTML, "", True)


@pytest.mark.unit
class TestNavigation:
    def test_the_middle_file_has_both_neighbours(self) -> None:
        files = [_info("a", n=1), _info("b", n=2), _info("c", n=3)]

        assert navigation(files, UUID(int=2)) == AttachmentNav(
            previous=files[0], next=files[2], position=2, total=3
        )

    def test_the_ends_have_no_neighbour_past_them(self) -> None:
        files = [_info("a", n=1), _info("b", n=2)]

        assert navigation(files, UUID(int=1)) == AttachmentNav(
            previous=None, next=files[1], position=1, total=2
        )
        assert navigation(files, UUID(int=2)) == AttachmentNav(
            previous=files[0], next=None, position=2, total=2
        )

    def test_a_file_not_in_the_list_stands_alone(self) -> None:
        assert navigation([_info("a", n=1)], UUID(int=9)) == AttachmentNav(
            previous=None, next=None, position=1, total=1
        )
