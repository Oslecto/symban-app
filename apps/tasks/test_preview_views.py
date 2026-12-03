"""K308.1: the attachment preview page, GET /files/<id>/<name>/preview."""

import re
import uuid

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.http import HttpResponse, HttpResponseBase, StreamingHttpResponse
from django.test import Client, override_settings

from apps.agents.domain.actors import Actor
from apps.agents.usecases import issue_workspace_token
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._attachment_helpers import MP3, MP4, PNG
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES, UI_MAX_BYTES, AttachmentInfo
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.previews import CSV_COLUMN_LIMIT, CSV_ROW_LIMIT, MARKDOWN_PREVIEW_CHARS
from apps.tasks.gateways import attachment_storage_gateway
from apps.tasks.usecases import add_attachment, create_task, remove_attachment
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory, a_person
from core.rich_text import MAX_MARKDOWN_CHARS
from core.templatetags import rich_text

HTMX = {"HX-Request": "true"}
PDF = b"%PDF-1.7\n" + b"\x01" * 16
ZIP = b"PK\x03\x04" + b"\x01" * 16


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def task_id(person: User) -> int:
    workspace_id = person.membership.workspace_id
    board = create_board.execute(workspace_id, BoardData(name="Sales"))
    column = list_columns.execute(workspace_id, board.id)[0]
    return create_task.execute(workspace_id, column.id, TaskData(title="Call"), actor=a_person()).id


def _attached(person: User, task_id: int, name: str, content: bytes) -> AttachmentInfo:
    return add_attachment.execute(
        person.membership.workspace_id,
        task_id,
        name,
        content,
        limit=UI_MAX_BYTES,
        actor=Actor.person(person.pk),
    )


def _preview(
    client: Client, attachment: AttachmentInfo, headers: dict[str, str] | None = None
) -> str:
    response = client.get(f"{attachment.path}/preview", headers=headers)
    assert response.status_code == 200
    return response.content.decode()


def _header(html: str) -> str:
    match = re.search(r"<header .*?</header>", html, re.S)
    assert match is not None
    return match.group(0)


def _body(html: str) -> str:
    """The preview's content area, without the page around it."""
    found = re.search(r"<section [^>]*data-preview-body[^>]*>(.*?)</section>", html, re.S)
    assert found is not None
    return found[1]


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewPage:
    def test_it_is_a_page_with_the_file_header_back_to_card_and_download(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "notes.md", b"hello")
        client.force_login(person)

        html = _preview(client, stored)

        assert "<html" in html
        assert "<title>notes.md · Symban</title>" in html
        assert re.search(r'<h1 [^>]*id="preview-title"[^>]*tabindex="-1"[^>]*>notes\.md</h1>', html)
        assert f'href="/t/{task_id}/"' in html
        assert ">Back to card<" in html
        assert re.search(rf'<a href="{re.escape(stored.path)}" download[^>]*>', html)

    def test_the_header_names_the_file_only(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K387: one line, the name; no size, uploader or date under it.
        stored = _attached(person, task_id, "notes.md", b"hello")
        client.force_login(person)

        header = _header(_preview(client, stored, headers=HTMX))

        assert "notes.md" in header
        assert "bytes" not in header
        assert person.username not in header
        assert "<time" not in header
        assert " · " not in header

    def test_htmx_gets_the_fragment_alone(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "notes.md", b"**bold**")
        client.force_login(person)

        html = _preview(client, stored, headers=HTMX)

        assert "<html" not in html
        assert "<strong>bold</strong>" in _body(html)
        assert 'id="preview-title"' in html

    def test_htmx_adds_the_viewers_close_and_new_tab_controls(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K308.2: the fragment fills the viewer over the card.
        stored = _attached(person, task_id, "notes.md", b"x")
        client.force_login(person)

        html = _preview(client, stored, headers=HTMX)

        assert re.search(
            rf'<a href="{re.escape(stored.path)}/preview" target="_blank" rel="noopener"'
            r'[^>]*aria-label="Open in new tab"',
            html,
        )
        assert re.search(
            r'<button type="button"[^>]*data-viewer-close[^>]*aria-label="Close preview"', html
        )

    def test_the_page_has_no_viewer_controls(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "notes.md", b"x")
        client.force_login(person)

        html = _preview(client, stored)

        assert "data-viewer-close" not in html
        assert "Open in new tab" not in html

    @pytest.mark.parametrize("headers", [None, HTMX])
    def test_the_answer_varies_with_hx_request(
        self, client: Client, person: User, task_id: int, headers: dict[str, str] | None
    ) -> None:
        # The page and the fragment share a URL: a cache must not mix them.
        stored = _attached(person, task_id, "notes.md", b"x")
        client.force_login(person)

        response = client.get(f"{stored.path}/preview", headers=headers)

        assert "HX-Request" in [v.strip() for v in response["Vary"].split(",")]

    def test_the_page_may_not_be_framed(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "notes.md", b"x")
        client.force_login(person)

        response = client.get(f"{stored.path}/preview")

        assert response["X-Frame-Options"] == "DENY"


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewByType:
    def test_markdown_is_formatted(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(
            person, task_id, "notes.md", b"Intro with **bold** and a list:\n\n- one\n"
        )
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "<strong>bold</strong>" in body
        assert "<li>one</li>" in body

    def test_markdown_script_and_javascript_links_come_out_inert(
        self, client: Client, person: User, task_id: int
    ) -> None:
        source = b"Notes\n\n<script>alert(1)</script>\n\n[x](javascript:alert(1)) <img src=x onerror=alert(2)>\n"
        stored = _attached(person, task_id, "evil.md", source)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in body
        assert "<script" not in body
        assert "href=" not in body
        assert "<img" not in body
        assert "&lt;img src=x onerror=alert(2)&gt;" in body

    @pytest.fixture
    def rendered(self, monkeypatch: pytest.MonkeyPatch) -> list[int]:
        """The length of each text the Markdown filter rendered."""
        lengths: list[int] = []
        real_render = rich_text.render_document

        def spy(source: str) -> str:
            lengths.append(len(source))
            return real_render(source)

        monkeypatch.setattr(rich_text, "render_document", spy)
        return lengths

    def test_markdown_up_to_the_limit_is_rendered(
        self, client: Client, person: User, task_id: int, rendered: list[int]
    ) -> None:
        stored = _attached(person, task_id, "long.md", b"a" * MARKDOWN_PREVIEW_CHARS)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert rendered == [MARKDOWN_PREVIEW_CHARS]
        assert 'class="md preview-md' in body

    def test_markdown_past_the_description_limit_is_still_formatted(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K439: a plan.md a bit over 64 KB showed as plain text.
        source = b"# Plan\n\n" + b"a" * MAX_MARKDOWN_CHARS
        stored = _attached(person, task_id, "plan.md", source)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert ("<h4>Plan</h4>" in body, "shows as plain text" in body) == (True, False)

    def test_markdown_over_the_limit_never_reaches_the_renderer(
        self, client: Client, person: User, task_id: int, rendered: list[int]
    ) -> None:
        # K308.1 review: 1 MB of "[" took 14 s in markdown-it.
        stored = _attached(person, task_id, "huge.md", b"x" + b"[" * MARKDOWN_PREVIEW_CHARS)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert rendered == []
        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == [
            "x" + "[" * MARKDOWN_PREVIEW_CHARS
        ]
        assert "This Markdown file is over 256 KB, so it shows as plain text." in body

    def test_csv_wider_than_the_column_limit_shows_as_text(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "wide.csv", b"," * CSV_COLUMN_LIMIT + b"\n")
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "<table" not in body
        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == [
            "," * CSV_COLUMN_LIMIT
        ]

    @pytest.mark.parametrize("name", ["build.txt", "deploy.log"])
    def test_text_is_escaped_with_one_numbered_line_each(
        self, client: Client, person: User, task_id: int, name: str
    ) -> None:
        stored = _attached(person, task_id, name, b"first <b>x</b>\nsecond & third\n")
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == [
            "first &lt;b&gt;x&lt;/b&gt;",
            "second &amp; third",
        ]
        assert "<b>" not in body

    def test_valid_json_is_indented(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "payload.json", b'{"a":[1],"b":"<i>"}')
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == [
            "{",
            "  &quot;a&quot;: [",
            "    1",
            "  ],",
            "  &quot;b&quot;: &quot;&lt;i&gt;&quot;",
            "}",
        ]

    def test_invalid_json_shows_raw(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "payload.json", b'{"a":1')
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == ["{&quot;a&quot;:1"]

    @pytest.mark.parametrize("content", [b"id,city\n41,Joinville\n", b"id;city\n41;Joinville\n"])
    def test_csv_is_a_table_with_a_header(
        self, client: Client, person: User, task_id: int, content: bytes
    ) -> None:
        stored = _attached(person, task_id, "leads.csv", content)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert re.findall(r'<th scope="col"[^>]*>(.*?)</th>', body) == ["#", "id", "city"]
        assert re.search(r'<td class="[^"]*text-right[^"]*">41</td>', body)
        joinville = re.search(r'<td class="([^"]*)">Joinville</td>', body)
        assert joinville is not None
        assert "text-right" not in joinville[1]
        assert "1 row · 2 columns" in body
        assert "Showing the first" not in body

    def test_csv_over_the_limit_says_so(self, client: Client, person: User, task_id: int) -> None:
        rows = "\n".join(["n"] + [str(i) for i in range(CSV_ROW_LIMIT + 1)])
        stored = _attached(person, task_id, "big.csv", rows.encode())
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "Showing the first 500 rows" in body
        assert body.count("<tr>") == CSV_ROW_LIMIT + 1  # the header row too

    def test_broken_csv_shows_as_text(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "bad.csv", b"a,b\n1,2,3\n")
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "<table" not in body
        assert re.findall(r'<span class="preview-line">(.*?)</span>', body) == ["a,b", "1,2,3"]

    def test_text_over_1_mb_reads_and_shows_only_the_first_mb(
        self, client: Client, person: User, task_id: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stored = _attached(person, task_id, "huge.log", b"a" * MAX_CHUNK_BYTES + b"TAIL")
        reads: list[tuple[int, int]] = []
        real_read_range = attachment_storage_gateway.read_range

        def spy(key: str, offset: int, length: int) -> bytes:
            reads.append((offset, length))
            return real_read_range(key, offset, length)

        monkeypatch.setattr(attachment_storage_gateway, "read_range", spy)
        client.force_login(person)

        html = _preview(client, stored)

        assert reads == [(0, MAX_CHUNK_BYTES)]
        assert "TAIL" not in html
        assert "Showing the first 1 MB of 1.0\xa0MB. Download to see it all." in _body(html)

    def test_an_image_shows_in_place(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "shot.png", PNG)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert re.search(rf'<img src="{re.escape(stored.path)}" alt="shot.png"', body)

    def test_a_zip_shows_the_fallback_card_with_download(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "export.zip", ZIP)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "No preview for this file type" in body
        assert "application/zip" in body
        assert re.search(rf'<a href="{re.escape(stored.path)}" download[^>]*>', body)
        assert "<iframe" not in body

    @pytest.mark.parametrize("headers", [None, HTMX])
    def test_a_pdf_shows_in_an_iframe_of_its_inline_route(
        self, client: Client, person: User, task_id: int, headers: dict[str, str] | None
    ) -> None:
        # K308.3: the page and the viewer's fragment both frame /inline.
        stored = _attached(person, task_id, "spec.pdf", PDF)
        client.force_login(person)

        body = _body(_preview(client, stored, headers))

        assert re.search(rf'<iframe src="{re.escape(stored.path)}/inline" title="spec.pdf"', body)
        assert "No preview for this file type" not in body

    @pytest.mark.parametrize("headers", [None, HTMX])
    def test_a_video_plays_in_a_video_element(
        self, client: Client, person: User, task_id: int, headers: dict[str, str] | None
    ) -> None:
        # K311: the page and the viewer's fragment; the bytes come from
        # /files, which answers Range. No autoplay, only the metadata loads.
        stored = _attached(person, task_id, "clip.mp4", MP4)
        client.force_login(person)

        body = _body(_preview(client, stored, headers))

        [video] = re.findall(r"<video [^>]*>", body)
        assert f'src="{stored.path}"' in video
        assert " controls " in video
        assert 'preload="metadata"' in video
        assert 'aria-label="clip.mp4"' in video
        assert "autoplay" not in body
        assert "<audio" not in body
        assert "No preview for this file type" not in body

    @pytest.mark.parametrize("headers", [None, HTMX])
    def test_audio_plays_in_an_audio_element(
        self, client: Client, person: User, task_id: int, headers: dict[str, str] | None
    ) -> None:
        stored = _attached(person, task_id, "song.mp3", MP3)
        client.force_login(person)

        body = _body(_preview(client, stored, headers))

        [audio] = re.findall(r"<audio [^>]*>", body)
        assert f'src="{stored.path}"' in audio
        assert " controls " in audio
        assert 'preload="metadata"' in audio
        assert 'aria-label="song.mp3"' in audio
        assert "autoplay" not in body
        assert "<video" not in body

    def test_a_media_file_is_not_read_for_its_preview(
        self, client: Client, person: User, task_id: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The player fetches the bytes itself; the page reads none.
        stored = _attached(person, task_id, "clip.mp4", MP4)
        reads: list[tuple[int, int]] = []

        def spy(key: str, offset: int, length: int) -> bytes:
            reads.append((offset, length))
            return b""

        monkeypatch.setattr(attachment_storage_gateway, "read_range", spy)
        client.force_login(person)

        _preview(client, stored)

        assert reads == []


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewNavigation:
    def test_previous_and_next_link_the_neighbours_and_say_where_it_is(
        self, client: Client, person: User, task_id: int
    ) -> None:
        first = _attached(person, task_id, "a.md", b"a")
        middle = _attached(person, task_id, "b.txt", b"b")
        last = _attached(person, task_id, "c.png", PNG)
        client.force_login(person)

        html = _preview(client, middle)

        assert re.search(
            rf'<a href="{re.escape(first.path)}/preview"[^>]*aria-label="Previous file"', html
        )
        assert re.search(
            rf'<a href="{re.escape(last.path)}/preview"[^>]*aria-label="Next file"', html
        )
        assert re.search(r'aria-live="polite"[^>]*>2 of 3<', html)

    def test_previous_sits_just_before_the_counter_after_the_name(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # K387: the name, then "< 2 of 3 >": previous beside next, not before the name.
        _attached(person, task_id, "a.md", b"a")
        middle = _attached(person, task_id, "b.txt", b"b")
        _attached(person, task_id, "c.png", PNG)
        client.force_login(person)

        header = _header(_preview(client, middle, headers=HTMX))

        assert re.search(
            r'id="preview-title".*</h1>\s*</div>\s*<a [^>]*aria-label="Previous file"[^>]*>.*?</a>'
            r'\s*<span [^>]*aria-live="polite"[^>]*>2 of 3</span>\s*<a [^>]*aria-label="Next file"',
            header,
            re.S,
        )

    def test_the_ends_have_no_link_past_them(
        self, client: Client, person: User, task_id: int
    ) -> None:
        only = _attached(person, task_id, "a.md", b"a")
        client.force_login(person)

        html = _preview(client, only)

        assert re.search(r'<span [^>]*aria-label="Previous file"[^>]*aria-disabled="true"', html)
        assert re.search(r'<span [^>]*aria-label="Next file"[^>]*aria-disabled="true"', html)
        assert ">1 of 1<" in html


@pytest.mark.integration
@pytest.mark.django_db
class TestPreviewAccess:
    def test_another_workspaces_attachment_is_404(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.md", b"a")
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        assert client.get(f"{stored.path}/preview").status_code == 404

    def test_a_removed_attachment_is_404(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "a.md", b"a")
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        assert client.get(f"{stored.path}/preview").status_code == 404

    def test_an_unknown_id_is_404(self, client: Client, person: User) -> None:
        client.force_login(person)

        assert client.get(f"/files/{uuid.uuid4()}/a.md/preview").status_code == 404

    def test_without_a_session_it_goes_to_the_login(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.md", b"a")

        response = client.get(f"{stored.path}/preview")

        assert response.status_code == 302
        assert response["Location"].startswith("/login/?next=/files/")

    def test_a_bearer_token_is_not_a_session(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.md", b"a")
        token = issue_workspace_token.execute(
            person.membership.workspace_id, "CI", actor=Actor.person(person.pk)
        ).raw

        response = client.get(
            f"{stored.path}/preview", headers={"Authorization": f"Bearer {token}"}
        )

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_without_storage_it_answers_503(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "a.md", b"a")
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            response = client.get(f"{stored.path}/preview")

        assert response.status_code == 503

    def test_post_is_not_allowed(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "a.md", b"a")
        client.force_login(person)

        assert client.post(f"{stored.path}/preview").status_code == 405

    def test_the_download_route_keeps_its_headers(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # Regression (K308 criterion 10): the preview adds a route, it does
        # not loosen /files. Text and PDF still download, images inline.
        text = _attached(person, task_id, "a.md", b"a")
        pdf = _attached(person, task_id, "spec.pdf", PDF)
        image = _attached(person, task_id, "shot.png", PNG)
        client.force_login(person)

        for stored, disposition in (
            (text, "attachment;"),
            (pdf, "attachment;"),
            (image, "inline;"),
        ):
            response = client.get(stored.path)
            assert response["Content-Disposition"].startswith(disposition)
            assert response["X-Content-Type-Options"] == "nosniff"
            assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
            assert response["Cache-Control"] == "private"
            assert response["X-Frame-Options"] == "DENY"


def _inline(client: Client, attachment: AttachmentInfo) -> HttpResponseBase:
    return client.get(f"{attachment.path}/inline")


def _streamed(response: HttpResponseBase) -> bytes:
    assert isinstance(response, StreamingHttpResponse)
    return response.getvalue()


@pytest.mark.integration
@pytest.mark.django_db
class TestPdfInline:
    """K308.3: GET /files/<id>/<name>/inline, the PDF the preview frames."""

    def test_a_pdf_comes_inline_and_framable_only_by_the_app(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        client.force_login(person)

        response = _inline(client, stored)

        assert response.status_code == 200
        assert _streamed(response) == PDF
        assert response["Content-Type"] == "application/pdf"
        assert response["Content-Disposition"].startswith('inline; filename="spec.pdf"')
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Cache-Control"] == "private"
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        # No sandbox: Chrome refuses to show a PDF in a sandboxed document.
        assert response["Content-Security-Policy"] == "frame-ancestors 'self'"

    @pytest.mark.parametrize(
        ("name", "content"),
        [("export.zip", ZIP), ("shot.png", PNG), ("notes.md", b"# hi"), ("page.txt", b"hi")],
    )
    def test_any_other_type_is_404(
        self, client: Client, person: User, task_id: int, name: str, content: bytes
    ) -> None:
        stored = _attached(person, task_id, name, content)
        client.force_login(person)

        assert _inline(client, stored).status_code == 404

    def test_a_pdf_named_otherwise_still_comes_inline(
        self, client: Client, person: User, task_id: int
    ) -> None:
        # The stored type (magic bytes) decides, never the name.
        stored = _attached(person, task_id, "spec.txt", PDF)
        client.force_login(person)

        assert _inline(client, stored).status_code == 200

    def test_another_workspaces_pdf_is_404(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        assert _inline(client, stored).status_code == 404

    def test_a_removed_pdf_is_404(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        assert _inline(client, stored).status_code == 404

    def test_an_unknown_id_is_404(self, client: Client, person: User) -> None:
        client.force_login(person)

        assert client.get(f"/files/{uuid.uuid4()}/spec.pdf/inline").status_code == 404

    def test_without_a_session_it_goes_to_the_login(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)

        response = _inline(client, stored)

        assert response.status_code == 302
        assert response["Location"].startswith("/login/?next=/files/")

    def test_a_bearer_token_is_not_a_session(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        token = issue_workspace_token.execute(
            person.membership.workspace_id, "CI", actor=Actor.person(person.pk)
        ).raw

        response = client.get(f"{stored.path}/inline", headers={"Authorization": f"Bearer {token}"})

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_without_storage_it_answers_503(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            response = _inline(client, stored)

        assert response.status_code == 503

    def test_post_is_not_allowed(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "spec.pdf", PDF)
        client.force_login(person)

        assert client.post(f"{stored.path}/inline").status_code == 405


HTML = b"<!DOCTYPE html><title>Report</title><script>document.title = document.cookie</script>"
# The card's CSP plus base-uri 'none': default-src does not cover <base>,
# which would point the page's relative links elsewhere.
SANDBOX_CSP = (
    "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:; "
    "base-uri 'none'; frame-ancestors 'self'"
)


# What a browser sends for an <iframe>'s document (Fetch Metadata).
IN_FRAME = {"Sec-Fetch-Dest": "iframe"}


def _sandbox(
    client: Client, attachment: AttachmentInfo, headers: dict[str, str] | None = None
) -> HttpResponse:
    response = client.get(
        f"{attachment.path}/sandbox", headers=IN_FRAME if headers is None else headers
    )
    assert isinstance(response, HttpResponse)
    return response


@pytest.mark.integration
@pytest.mark.django_db
class TestHtmlPreview:
    """K312: an HTML file shows in an <iframe sandbox=""> of /sandbox."""

    @pytest.mark.parametrize("headers", [None, HTMX])
    def test_html_shows_in_a_sandboxed_iframe_with_the_notice(
        self, client: Client, person: User, task_id: int, headers: dict[str, str] | None
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)

        body = _body(_preview(client, stored, headers))

        assert re.search(
            rf'<iframe sandbox="" src="{re.escape(stored.path)}/sandbox" title="report.html"', body
        )
        assert (
            "Sandboxed: scripts, forms and cookies are off in this preview. "
            "Download to open the original."
        ) in body
        assert "<script" not in body
        assert "No preview for this file type" not in body

    def test_html_is_not_read_for_its_preview(
        self, client: Client, person: User, task_id: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The frame fetches /sandbox itself; the page reads none.
        stored = _attached(person, task_id, "report.html", HTML)
        reads: list[tuple[int, int]] = []

        def spy(key: str, offset: int, length: int) -> bytes:
            reads.append((offset, length))
            return b""

        monkeypatch.setattr(attachment_storage_gateway, "read_range", spy)
        client.force_login(person)

        _preview(client, stored)

        assert reads == []

    def test_html_over_1_mb_says_only_its_start_is_shown(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "big.html", b"<p>" + b"a" * MAX_CHUNK_BYTES)
        client.force_login(person)

        body = _body(_preview(client, stored))

        assert "Showing the first 1 MB of 1.0\xa0MB. Download to see it all." in body


@pytest.mark.integration
@pytest.mark.django_db
class TestHtmlSandbox:
    """K312: GET /files/<id>/<name>/sandbox, the HTML the preview frames."""

    def test_html_comes_in_a_sandbox_that_runs_nothing(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)

        response = _sandbox(client, stored)

        assert response.status_code == 200
        assert response.content == HTML
        assert response["Content-Type"] == "text/html; charset=utf-8"
        assert response["Content-Security-Policy"] == SANDBOX_CSP
        assert response["X-Frame-Options"] == "SAMEORIGIN"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["Cache-Control"] == "private"
        assert response["Content-Disposition"].startswith('inline; filename="report.html"')
        assert "Sec-Fetch-Dest" in response["Vary"].split(", ")

    @pytest.mark.parametrize(
        "headers",
        [
            {},
            {"Sec-Fetch-Dest": "document"},
            {"Sec-Fetch-Dest": "frame"},
            {"Sec-Fetch-Dest": "embed"},
            {"Sec-Fetch-Dest": "empty"},
        ],
    )
    def test_anything_but_an_iframe_load_is_404(
        self, client: Client, person: User, task_id: int, headers: dict[str, str]
    ) -> None:
        # Opened top-level (or by a browser without Fetch Metadata), the page
        # is never served: no reliance on the CSP sandbox alone there, and no
        # phishing page on the app's URL.
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)

        assert _sandbox(client, stored, headers).status_code == 404

    def test_only_the_first_mb_is_read_and_served(
        self, client: Client, person: User, task_id: int, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        stored = _attached(person, task_id, "big.html", b"a" * MAX_CHUNK_BYTES + b"TAIL")
        reads: list[tuple[int, int]] = []
        real_read_range = attachment_storage_gateway.read_range

        def spy(key: str, offset: int, length: int) -> bytes:
            reads.append((offset, length))
            return real_read_range(key, offset, length)

        monkeypatch.setattr(attachment_storage_gateway, "read_range", spy)
        client.force_login(person)

        response = _sandbox(client, stored)

        assert reads == [(0, MAX_CHUNK_BYTES)]
        assert response.content == b"a" * MAX_CHUNK_BYTES

    @pytest.mark.parametrize(
        ("name", "content"),
        [
            ("spec.pdf", PDF),
            ("export.zip", ZIP),
            ("shot.png", PNG),
            ("clip.mp4", MP4),
            ("song.mp3", MP3),
            ("notes.md", b"# hi"),
            ("page.txt", b"hi"),
            # A signature wins over the .html name: stored as an image, not HTML.
            ("evil.html", PNG + b"<script>alert(1)</script>"),
        ],
    )
    def test_any_other_type_is_404(
        self, client: Client, person: User, task_id: int, name: str, content: bytes
    ) -> None:
        stored = _attached(person, task_id, name, content)
        client.force_login(person)

        assert _sandbox(client, stored).status_code == 404

    def test_the_download_route_still_downloads_html_in_a_sandbox(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)

        response = client.get(stored.path)

        assert response["Content-Disposition"].startswith('attachment; filename="report.html"')
        assert response["Content-Type"] == "text/html; charset=utf-8"
        assert response["Content-Security-Policy"] == "default-src 'none'; sandbox"
        assert response["X-Content-Type-Options"] == "nosniff"
        assert response["X-Frame-Options"] == "DENY"

    def test_another_workspaces_html_is_404(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(MembershipFactory.create(workspace=WorkspaceFactory.create()).user)

        assert _sandbox(client, stored).status_code == 404

    def test_a_removed_html_is_404(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        remove_attachment.execute(
            person.membership.workspace_id, stored.id, actor=Actor.person(person.pk)
        )
        client.force_login(person)

        assert _sandbox(client, stored).status_code == 404

    def test_an_unknown_id_is_404(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get(f"/files/{uuid.uuid4()}/a.html/sandbox", headers=IN_FRAME)

        assert response.status_code == 404

    def test_without_a_session_it_goes_to_the_login(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)

        response = _sandbox(client, stored)

        assert response.status_code == 302
        assert response["Location"].startswith("/login/?next=/files/")

    def test_a_bearer_token_is_not_a_session(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        token = issue_workspace_token.execute(
            person.membership.workspace_id, "CI", actor=Actor.person(person.pk)
        ).raw

        response = client.get(
            f"{stored.path}/sandbox", headers={"Authorization": f"Bearer {token}", **IN_FRAME}
        )

        assert response.status_code == 302
        assert response["Location"].startswith("/login/")

    def test_without_storage_it_answers_503(
        self, client: Client, person: User, task_id: int
    ) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)
        without = {k: v for k, v in settings.STORAGES.items() if k != "attachments"}

        with override_settings(STORAGES=without):
            response = _sandbox(client, stored)

        assert response.status_code == 503

    def test_post_is_not_allowed(self, client: Client, person: User, task_id: int) -> None:
        stored = _attached(person, task_id, "report.html", HTML)
        client.force_login(person)

        assert client.post(f"{stored.path}/sandbox", headers=IN_FRAME).status_code == 405
