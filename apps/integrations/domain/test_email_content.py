import pytest

from apps.integrations.domain.email_content import (
    MAX_ATTACHMENTS,
    MAX_COMMENT_LENGTH,
    MAX_THREAD_IDS,
    NO_SUBJECT,
    AttachmentLink,
    EmailAttachment,
    body_text,
    email_description,
    email_title,
    group_key,
    is_authenticated,
    is_download_url,
    parse_attachment_links,
    parse_inbound_email,
    pick_attachments,
    reply_comment,
    sender_address,
    skipped_note,
    thread_keys,
    without_quotes,
)
from apps.integrations.domain.entities import MAX_TASK_DESCRIPTION_LENGTH
from apps.integrations.domain.exceptions import InvalidInboundEmail
from apps.tasks.domain.activity import MAX_COMMENT_LENGTH as TASKS_MAX_COMMENT_LENGTH

MB = 1024 * 1024


def _api_email(**fields: object) -> dict[str, object]:
    """`GET /emails/receiving/{id}` as Resend documents it."""
    email: dict[str, object] = {
        "object": "email",
        "id": "4ef9a417-02e9-4d39-ad75-9611e0fcc33c",
        "to": ["alerts-k7m2q9xd4r@in.symban.app"],
        "from": "Ana <ana@example.com>",
        "subject": "Disk full",
        "html": None,
        "text": "db-1 is at 98%.",
        "headers": {"from": "Ana <ana@example.com>", "mime-version": "1.0"},
        "authentication": {"spf": "pass", "dkim": "pass", "dmarc": "pass"},
        "message_id": "<111-222@Mail.Example.com>",
        "attachments": [],
    }
    return email | fields


@pytest.mark.unit
class TestParseInboundEmail:
    def test_reads_the_documented_fields(self) -> None:
        email = parse_inbound_email(
            _api_email(
                attachments=[
                    {
                        "id": "a1",
                        "filename": "avatar.png",
                        "content_type": "image/png",
                        "content_disposition": "inline",
                        "content_id": "img001",
                        "size": 4096,
                    },
                    {
                        "id": "a2",
                        "filename": "report.pdf",
                        "content_type": "application/pdf",
                        "content_disposition": None,
                        "content_id": None,
                        "size": 13264,
                    },
                ]
            )
        )

        assert email.sender == "Ana <ana@example.com>"
        assert email.subject == "Disk full"
        assert email.text == "db-1 is at 98%."
        assert email.reply_text == "db-1 is at 98%."
        assert email.message_key == "111-222@mail.example.com"
        assert email.thread_keys == ()
        assert email.authenticated is True
        assert email.attachments == (
            EmailAttachment("a1", "avatar.png", 4096, inline=True),
            EmailAttachment("a2", "report.pdf", 13264, inline=False),
        )

    def test_threads_from_the_headers_whatever_their_case(self) -> None:
        email = parse_inbound_email(
            _api_email(
                headers={
                    "In-Reply-To": "<b@x.com>",
                    "references": ["<a@x.com>", "<b@x.com>"],
                }
            )
        )

        assert email.thread_keys == ("b@x.com", "a@x.com")

    def test_an_html_only_email_is_read_as_text_and_its_reply_drops_the_quote(self) -> None:
        email = parse_inbound_email(
            _api_email(
                text=None,
                html="<p>Fixed it.</p><blockquote><p>Disk full</p></blockquote>",
            )
        )

        assert email.text == "Fixed it.\n\nDisk full"
        assert email.reply_text == "Fixed it."

    def test_missing_optional_parts_are_empty(self) -> None:
        email = parse_inbound_email(
            {"from": "ana@example.com", "headers": None, "authentication": None}
        )

        assert (email.subject, email.text, email.message_key) == ("", "", "")
        assert email.attachments == ()
        assert email.authenticated is False

    def test_a_message_id_without_brackets_is_still_a_key(self) -> None:
        assert parse_inbound_email(_api_email(message_id="Abc@X.com")).message_key == "abc@x.com"

    def test_a_header_of_another_type_reads_as_empty(self) -> None:
        email = parse_inbound_email(_api_email(headers={"in-reply-to": 7, 3: "x"}))

        assert email.thread_keys == ()

    def test_an_attachment_without_a_name_gets_one(self) -> None:
        email = parse_inbound_email(_api_email(attachments=[{"id": "a1", "size": 1}]))

        assert email.attachments[0].filename == "attachment"

    @pytest.mark.parametrize(
        "payload",
        [
            [],
            {"subject": "no sender"},
            {"from": 7},
            {"from": "a@b.c", "text": 7},
            {"from": "a@b.c", "headers": []},
            {"from": "a@b.c", "attachments": {}},
            {"from": "a@b.c", "attachments": ["x"]},
            {"from": "a@b.c", "attachments": [{"id": 1, "size": 1}]},
            {"from": "a@b.c", "attachments": [{"id": "a", "size": "1"}]},
            {"from": "a@b.c", "attachments": [{"id": "a", "size": True}]},
            {"from": "a@b.c", "attachments": [{"id": "a", "size": -1}]},
            {"from": "a@b.c", "attachments": [{"id": "a", "size": 1, "filename": 3}]},
        ],
    )
    def test_refuses_what_is_not_the_documented_shape(self, payload: object) -> None:
        with pytest.raises(InvalidInboundEmail):
            parse_inbound_email(payload)


@pytest.mark.unit
class TestParseAttachmentLinks:
    def test_reads_each_download_link(self) -> None:
        payload = {
            "object": "list",
            "has_more": False,
            "data": [{"id": "a1", "download_url": "https://inbound-cdn.resend.com/a1?s=1"}],
        }

        assert parse_attachment_links(payload) == (
            AttachmentLink("a1", "https://inbound-cdn.resend.com/a1?s=1"),
        )

    @pytest.mark.parametrize(
        "payload", [[], {"data": {}}, {"data": ["x"]}, {"data": [{"id": "a1"}]}]
    )
    def test_refuses_another_shape(self, payload: object) -> None:
        with pytest.raises(InvalidInboundEmail):
            parse_attachment_links(payload)


@pytest.mark.unit
class TestIsAuthenticated:
    @pytest.mark.parametrize(
        ("authentication", "expected"),
        [
            ({"spf": "fail", "dkim": "pass", "dmarc": "fail"}, True),
            ({"spf": "pass", "dkim": "gray", "dmarc": "pass"}, True),
            # SPF checks the envelope sender, which anyone points at a
            # domain of their own while the From names an allowed sender.
            ({"spf": "pass", "dkim": "gray", "dmarc": "gray"}, False),
            ({"spf": "pass", "dkim": "fail", "dmarc": "fail"}, False),
            ({"spf": "unknown", "dkim": "processing_failed", "dmarc": "unknown"}, False),
            ({}, False),
            (None, False),
            ("pass", False),
        ],
    )
    def test_needs_dkim_or_dmarc_to_pass(self, authentication: object, expected: bool) -> None:
        assert is_authenticated(authentication) is expected


@pytest.mark.unit
class TestThreadKeys:
    def test_in_reply_to_first_then_references_newest_first_without_repeats(self) -> None:
        assert thread_keys("<C@x.com>", "<a@x.com> <b@x.com>\r\n <c@x.com>") == (
            "c@x.com",
            "b@x.com",
            "a@x.com",
        )

    def test_keeps_at_most_the_newest_few(self) -> None:
        references = " ".join(f"<{n}@x.com>" for n in range(30))

        keys = thread_keys("", references)

        assert len(keys) == MAX_THREAD_IDS
        assert keys[0] == "29@x.com"

    def test_none_without_ids(self) -> None:
        assert thread_keys("", "not an id") == ()


@pytest.mark.unit
class TestGroupKey:
    def test_strips_the_brackets_and_lowercases(self) -> None:
        assert group_key(" <AbC@X.com> ") == "abc@x.com"

    def test_hashes_a_long_id(self) -> None:
        key = group_key("<" + "a" * 300 + "@x.com>")

        assert key.startswith("sha256:")
        assert len(key) == len("sha256:") + 64


@pytest.mark.unit
class TestEmailTitle:
    @pytest.mark.parametrize(
        ("subject", "title"),
        [
            ("Disk full", "Disk full"),
            ("Re: Fwd: RE:  Disk   full", "Disk full"),
            ("FW: Enc: Res: Fw: Disk full", "Disk full"),
            ("Report: Q3", "Report: Q3"),
            ("Disk\nfull\x07", "Disk full"),
            ("", NO_SUBJECT),
            ("Re: ", NO_SUBJECT),
        ],
    )
    def test_drops_reply_prefixes_and_keeps_one_line(self, subject: str, title: str) -> None:
        assert email_title(subject) == title

    def test_cuts_a_long_subject(self) -> None:
        assert email_title("x" * 300) == "x" * 200


@pytest.mark.unit
class TestBodyText:
    def test_prefers_the_text_part_tidied(self) -> None:
        text = "Line one  \r\n\r\n\r\n\r\nLine two\x00"

        assert body_text(text, "<p>ignored</p>", drop_quotes=False) == "Line one\n\nLine two"

    def test_reads_html_without_head_script_style_or_markup(self) -> None:
        html = (
            "<html><head><title>T</title><style>p{}</style></head><body>"
            "<p>Hello&nbsp;<b>Ana</b> &amp; team</p><script>alert(1)</script>"
            "<div>Second<br>line <img src='https://track.example.com/p.gif'></div>"
            "<ul><li>one</li><li>two</li></ul></body></html>"
        )

        assert body_text("", html, drop_quotes=False) == (
            "Hello Ana & team\n\nSecond\nline\n\none\ntwo"
        )

    def test_keeps_a_quote_unless_asked_to_drop_it(self) -> None:
        html = "<p>Mine</p><blockquote><blockquote>Old</blockquote>Older</blockquote><p>End</p>"

        assert body_text("", html, drop_quotes=False) == "Mine\n\nOld\n\nOlder\n\nEnd"
        assert body_text("", html, drop_quotes=True) == "Mine\n\nEnd"

    def test_a_stray_closing_tag_does_not_hide_text(self) -> None:
        assert body_text("", "</blockquote><p>Shown</p>", drop_quotes=True) == "Shown"


@pytest.mark.unit
class TestWithoutQuotes:
    @pytest.mark.parametrize(
        "separator",
        [
            "On Mon, 9 Nov 2026 at 10:00, Ana <ana@example.com> wrote:",
            "Em seg., 9 de nov. de 2026 às 10:00, Ana escreveu:",
            "-----Original Message-----",
            "----- Mensagem original -----",
        ],
    )
    def test_cuts_at_the_quoted_message(self, separator: str) -> None:
        text = f"Done, thanks.\n\n{separator}\nDisk full\nmore"

        assert without_quotes(text) == "Done, thanks."

    def test_drops_quoted_lines(self) -> None:
        assert without_quotes("> old\nNew\n  > older\nend") == "New\nend"

    def test_keeps_a_body_without_quotes(self) -> None:
        assert without_quotes("Just text\n\non its own") == "Just text\n\non its own"


@pytest.mark.unit
class TestPickAttachments:
    def test_skips_inline_ones_and_keeps_the_first_files_within_the_size(self) -> None:
        files = tuple(EmailAttachment(f"f{n}", f"{n}.pdf", 10, inline=False) for n in range(6))
        big = EmailAttachment("big", "big.zip", 5 * MB + 1, inline=False)
        logo = EmailAttachment("logo", "logo.png", 10, inline=True)

        kept, skipped = pick_attachments((logo, big, *files), max_bytes=5 * MB)

        assert kept == files[:MAX_ATTACHMENTS]
        assert skipped == 2

    def test_none(self) -> None:
        assert pick_attachments((), max_bytes=MB) == ((), 0)


@pytest.mark.unit
class TestIsDownloadUrl:
    @pytest.mark.parametrize(
        ("url", "expected"),
        [
            ("https://inbound-cdn.resend.com/e/a?Signature=x", True),
            ("http://inbound-cdn.resend.com/e/a", False),
            ("https://resend.com.evil.com/a", False),
            ("https://evil.com/?x=.resend.com", False),
            ("https://user@inbound-cdn.resend.com/a", False),
            ("https://inbound-cdn.resend.com:8443/a", False),
            ("https://inbound-cdn.resend.com:bad/a", False),
            ("https://evilresend.com/a", False),
        ],
    )
    def test_only_resend_https_links(self, url: str, expected: bool) -> None:
        assert is_download_url(url) is expected


@pytest.mark.unit
class TestTexts:
    def test_sender_address(self) -> None:
        assert sender_address("Ana <Ana@Example.com>") == "ana@example.com"

    def test_skipped_note(self) -> None:
        assert skipped_note(0) == ""
        assert skipped_note(1) == "1 attachment skipped (limit)."
        assert skipped_note(3) == "3 attachments skipped (limit)."

    def test_the_description_is_literal_text_with_the_sender_first(self) -> None:
        body = "**bold** [link](https://x.com) <img src=x> ![i](https://t.co/p.gif)"

        description = email_description("Ana <ana@example.com>", body, 2)

        assert description == (
            "From: Ana \\<ana@example\\.com\\>\n\n"
            "\\*\\*bold\\*\\* \\[link\\]\\(https://x\\.com\\) \\<img src\\=x\\> "
            "\\!\\[i\\]\\(https://t\\.co/p\\.gif\\)\n\n"
            "2 attachments skipped \\(limit\\)\\."
        )

    def test_an_empty_body_leaves_only_the_sender(self) -> None:
        assert email_description("ana@example.com", "", 0) == "From: ana@example\\.com"

    def test_a_long_body_is_cut_and_the_skipped_note_kept(self) -> None:
        description = email_description("a@b.co", "x" * 20_000, 1)

        assert len(description) == MAX_TASK_DESCRIPTION_LENGTH
        assert description.endswith("x…\n\n1 attachment skipped \\(limit\\)\\.")

    def test_the_cut_never_leaves_a_lone_backslash(self) -> None:
        room = MAX_TASK_DESCRIPTION_LENGTH - len("From: a@b\\.co\n\n")
        # The cut lands right after the backslash of an escaped dot.
        body = "x" * (room - 2) + "....."

        description = email_description("a@b.co", body, 0)

        assert description.endswith("x…")
        assert len(description) <= MAX_TASK_DESCRIPTION_LENGTH

    def test_a_reply_comment_is_cut_to_a_comment_and_never_empty(self) -> None:
        assert reply_comment("a@b.co", "", 0) == "From: a@b\\.co\n\n\\(no new text\\)"
        assert len(reply_comment("a@b.co", "y" * 20000, 0)) == MAX_COMMENT_LENGTH

    def test_the_reply_cap_is_the_tasks_comment_cap(self) -> None:
        # The domain is a leaf, so the cap is a copy; this keeps one decision (K430).
        assert MAX_COMMENT_LENGTH == TASKS_MAX_COMMENT_LENGTH == 15000
