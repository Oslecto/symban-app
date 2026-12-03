from dataclasses import replace

import pytest

from apps.integrations.domain.entities import MAX_TASK_DESCRIPTION_LENGTH, Preview
from apps.integrations.domain.exceptions import InvalidForm, InvalidFormAnswers
from apps.integrations.domain.public_form import (
    DEFAULT_FORM,
    MAX_EXTRA_FIELDS,
    FieldKind,
    FormAnswers,
    FormEdit,
    FormField,
    apply_form_edit,
    escape_markdown,
    form_json,
    form_preview,
    parse_form,
    parse_form_edit,
    read_answers,
    sample_answers,
)
from core.rich_text import render_markdown

CHOICE = FormField(
    "What is it about?",
    FieldKind.CHOICE,
    required=False,
    options=("A question", "A change or new feature", "Access or account", "Something else"),
)


def _field(label: str = "Team", kind: str = "short_text", **more: object) -> dict[str, object]:
    return {"label": label, "kind": kind, **more}


@pytest.mark.unit
class TestDefaultForm:
    def test_it_is_a_generic_request_form(self) -> None:
        assert (DEFAULT_FORM.title, DEFAULT_FORM.intro) == (
            "Send us a request",
            "Tell us what you need. The team reads every request and replies by email.",
        )
        assert [(f.label, f.kind, f.required) for f in DEFAULT_FORM.fields] == [
            ("Subject", FieldKind.SHORT_TEXT, True),
            ("Details", FieldKind.LONG_TEXT, False),
            ("Your email", FieldKind.EMAIL, True),
            ("What is it about?", FieldKind.CHOICE, False),
        ]
        assert DEFAULT_FORM.extras == (CHOICE,)
        assert (DEFAULT_FORM.embed_origins, DEFAULT_FORM.group_repeats) == ((), False)

    def test_it_round_trips_through_its_json(self) -> None:
        assert parse_form(form_json(DEFAULT_FORM)) == DEFAULT_FORM

    def test_its_json_names_every_part(self) -> None:
        assert form_json(DEFAULT_FORM) == {
            "title": "Send us a request",
            "intro": "Tell us what you need. The team reads every request and replies by email.",
            "success": "Thanks! The team will reply by email.",
            "subject": {"label": "Subject", "required": True},
            "details": {"label": "Details", "required": False},
            "email": {"label": "Your email", "required": True},
            "fields": [
                {
                    "label": "What is it about?",
                    "kind": "choice",
                    "required": False,
                    "options": list(CHOICE.options),
                }
            ],
            "embed_origins": [],
            "group_repeats": False,
        }


@pytest.mark.unit
class TestParseFormEdit:
    def test_each_given_part_is_parsed_and_the_rest_left_none(self) -> None:
        edit = parse_form_edit(
            {
                "title": "  Ask   the team ",
                "details": {"label": "More", "required": True},
                "fields": [_field("Team", "short_text", required=True)],
                "embed_origins": ["https://Example.com/", "http://localhost:8000"],
                "group_repeats": True,
            }
        )

        assert edit == FormEdit(
            title="Ask the team",
            details=FormField("More", FieldKind.LONG_TEXT, required=True),
            extras=(FormField("Team", FieldKind.SHORT_TEXT, required=True),),
            embed_origins=("https://example.com", "http://localhost:8000"),
            group_repeats=True,
        )

    def test_the_subject_is_always_required(self) -> None:
        edit = parse_form_edit({"subject": {"label": "Topic", "required": False}})

        assert edit.subject == FormField("Topic", FieldKind.SHORT_TEXT, required=True)

    def test_required_is_false_when_left_out(self) -> None:
        assert parse_form_edit({"email": {"label": "Email"}}).email == FormField(
            "Email", FieldKind.EMAIL, required=False
        )

    def test_intro_and_success_keep_their_lines(self) -> None:
        edit = parse_form_edit({"intro": " Hi.\nTell us. ", "success": "Thanks!"})

        assert (edit.intro, edit.success) == ("Hi.\nTell us.", "Thanks!")

    def test_choice_options_are_trimmed(self) -> None:
        edit = parse_form_edit({"fields": [_field("Area", "choice", options=[" A ", "B"])]})

        assert edit.extras == (FormField("Area", FieldKind.CHOICE, False, ("A", "B")),)

    @pytest.mark.parametrize(
        ("value", "message"),
        [
            ("text", "The form must be an object."),
            ({}, "Give at least one part of the form to change."),
            ({"colour": "red"}, "Unknown part of the form: colour."),
            ({"title": " "}, "The form title is required."),
            ({"title": "x" * 101}, "The form title must be at most 100 characters."),
            ({"title": 3}, "The form title must be text."),
            ({"intro": "x" * 501}, "The intro must be at most 500 characters."),
            ({"success": " "}, "The message after sending is required."),
            ({"subject": "Subject"}, "subject must be an object with a label."),
            ({"subject": {"label": " "}}, "Each field needs a label."),
            ({"subject": {"label": "x" * 61}}, "Labels must be at most 60 characters."),
            ({"subject": {"label": "S", "kind": "email"}}, "subject takes only label, required."),
            ({"email": {"label": "E", "required": "yes"}}, "required must be true or false."),
            ({"fields": {}}, "fields must be a list of fields."),
            ({"fields": ["Team"]}, "Each field must be an object with a label and a kind."),
            (
                {"fields": [_field("T", "date")]},
                "kind must be short_text, long_text, email or choice.",
            ),
            (
                {"fields": [_field("T", options=["a"])]},
                "Only a choice field has options.",
            ),
            (
                {"fields": [_field("T", colour="red")]},
                "A field takes only label, kind, required, options.",
            ),
            ({"fields": [_field("T", "choice")]}, "A choice field needs 1 to 20 options."),
            (
                {"fields": [_field("T", "choice", options=[str(n) for n in range(21)])]},
                "A choice field needs 1 to 20 options.",
            ),
            ({"fields": [_field("T", "choice", options=["a", 1])]}, "Options must be text."),
            ({"fields": [_field("T", "choice", options=["a", " "])]}, "Options cannot be blank."),
            (
                {"fields": [_field("T", "choice", options=["x" * 101])]},
                "Options must be at most 100 characters.",
            ),
            (
                {"fields": [_field("T", "choice", options=["a", "A "])]},
                "Each option must be different.",
            ),
            (
                {"fields": [_field(f"F{n}") for n in range(MAX_EXTRA_FIELDS + 1)]},
                "At most 8 extra fields.",
            ),
            ({"embed_origins": "https://a.com"}, "embed_origins must be a list of sites."),
            ({"embed_origins": [3]}, "Each site must be text, like https://example.com."),
            ({"embed_origins": ["https://a.com"] * 11}, "At most 10 sites may embed the form."),
            (
                {"embed_origins": ["example.com"]},
                "example.com is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["ftp://example.com"]},
                "ftp://example.com is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["http://example.com"]},
                "http://example.com is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["https://example.com/page"]},
                "https://example.com/page is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["https://*.example.com"]},
                "https://*.example.com is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["https://user@example.com"]},
                "https://user@example.com is not a site like https://example.com.",
            ),
            (
                {"embed_origins": ["https://example.com:99999"]},
                "https://example.com:99999 is not a site like https://example.com.",
            ),
            ({"group_repeats": "yes"}, "group_repeats must be true or false."),
        ],
    )
    def test_it_refuses_a_form_it_cannot_show(self, value: object, message: str) -> None:
        with pytest.raises(InvalidForm) as refused:
            parse_form_edit(value)

        assert str(refused.value) == message

    def test_a_site_may_have_a_port(self) -> None:
        assert parse_form_edit({"embed_origins": ["https://a.com:8443"]}).embed_origins == (
            "https://a.com:8443",
        )

    def test_repeated_sites_count_once(self) -> None:
        edit = parse_form_edit({"embed_origins": ["https://a.com", "https://A.com/"]})

        assert edit.embed_origins == ("https://a.com",)


@pytest.mark.unit
class TestApplyFormEdit:
    def test_given_parts_replace_and_the_rest_is_kept(self) -> None:
        updated = apply_form_edit(FormEdit(title="Ask us", group_repeats=True), DEFAULT_FORM)

        assert updated == replace(DEFAULT_FORM, title="Ask us", group_repeats=True)

    def test_fields_replace_every_extra(self) -> None:
        team = FormField("Team", FieldKind.SHORT_TEXT, required=False)

        assert apply_form_edit(FormEdit(extras=(team,)), DEFAULT_FORM).extras == (team,)

    @pytest.mark.parametrize(
        "edit",
        [
            FormEdit(extras=(FormField("subject", FieldKind.SHORT_TEXT, False),)),
            FormEdit(details=FormField("Your Email", FieldKind.LONG_TEXT, False)),
            FormEdit(
                extras=(
                    FormField("Team", FieldKind.SHORT_TEXT, False),
                    FormField("TEAM", FieldKind.LONG_TEXT, False),
                )
            ),
        ],
    )
    def test_labels_must_differ_ignoring_case(self, edit: FormEdit) -> None:
        with pytest.raises(InvalidForm, match="Each field needs its own label"):
            apply_form_edit(edit, DEFAULT_FORM)


def _answers(**more: object) -> dict[str, object]:
    return {"subject": "Access to reports", "email": "ana@example.com", **more}


@pytest.mark.unit
class TestReadAnswers:
    def test_it_keeps_each_answer_cleaned(self) -> None:
        answers = read_answers(
            DEFAULT_FORM,
            _answers(
                subject="  Access \t to\nreports ",
                details=" Line 1\r\nLine\x002 ",
                email=" Ana@Example.com ",
                fields={"What is it about?": "A question"},
            ),
        )

        assert (answers.subject, answers.details, answers.email) == (
            "Access to reports",
            "Line 1\nLine2",
            "Ana@Example.com",
        )
        assert answers.extras == (("What is it about?", "A question"),)

    def test_optional_answers_left_out_are_empty(self) -> None:
        answers = read_answers(DEFAULT_FORM, _answers())

        assert (answers.details, answers.extras) == ("", (("What is it about?", ""),))

    def test_it_names_every_wrong_answer(self) -> None:
        form = replace(
            DEFAULT_FORM,
            details=replace(DEFAULT_FORM.details, required=True),
            extras=(CHOICE, FormField("Team", FieldKind.SHORT_TEXT, required=False)),
        )

        with pytest.raises(InvalidFormAnswers) as refused:
            read_answers(
                form,
                {
                    "subject": " ",
                    "details": "x" * 5001,
                    "email": "ana@",
                    "fields": {"What is it about?": "Bugs", "Team": 3},
                },
            )

        assert refused.value.errors == {
            "subject": "This field is required.",
            "details": "At most 5000 characters.",
            "email": "Enter an email address like name@example.com.",
            "What is it about?": "Pick one of the options.",
            "Team": "Answer with text.",
        }
        assert str(refused.value).startswith("Check the answers: subject: This field is required.")

    @pytest.mark.parametrize(
        ("answers", "errors"),
        [
            ("text", {"answers": "The answers must be an object."}),
            ({**_answers(), "phone": "1"}, {"phone": "Unknown field."}),
            (_answers(fields=[]), {"fields": "fields must be an object of {label: answer}."}),
            (_answers(fields={"Team": "x"}), {"Team": "Unknown field."}),
            (_answers(subject="x" * 201), {"subject": "At most 200 characters."}),
            (
                _answers(email="a b@example.com"),
                {"email": "Enter an email address like name@example.com."},
            ),
            (_answers(email="x" * 250 + "@a.co"), {"email": "At most 254 characters."}),
        ],
    )
    def test_it_refuses_answers_the_form_does_not_ask(
        self, answers: object, errors: dict[str, str]
    ) -> None:
        with pytest.raises(InvalidFormAnswers) as refused:
            read_answers(DEFAULT_FORM, answers)

        assert refused.value.errors == errors

    def test_an_optional_email_may_be_left_empty(self) -> None:
        form = replace(DEFAULT_FORM, email=replace(DEFAULT_FORM.email, required=False))

        assert read_answers(form, {"subject": "Hi", "email": ""}).email == ""


@pytest.mark.unit
class TestFormPreview:
    def test_subject_is_the_title_and_the_rest_the_description(self) -> None:
        answers = read_answers(
            DEFAULT_FORM,
            _answers(details="I need the Q3 report.", fields={"What is it about?": "A question"}),
        )

        assert form_preview(DEFAULT_FORM, answers) == Preview(
            title="Access to reports",
            description=(
                "I need the Q3 report\\.\n\nWhat is it about?: A question\n\n"
                "From: ana@example\\.com"
            ),
            group="",
            missing=(),
        )

    def test_empty_answers_leave_no_line(self) -> None:
        answers = read_answers(
            replace(DEFAULT_FORM, email=replace(DEFAULT_FORM.email, required=False)),
            {"subject": "Hi", "email": ""},
        )

        assert form_preview(DEFAULT_FORM, answers).description == ""

    def test_answers_render_as_literal_text(self) -> None:
        planted = "![x](https://evil.example/p.png) <img src=x> **bold** [a](https://evil.example)"
        answers = read_answers(DEFAULT_FORM, _answers(details=planted, email="a@b.co"))

        html = render_markdown(form_preview(DEFAULT_FORM, answers).description)

        assert "<img" not in html
        assert "<strong>" not in html
        # A bare URL is linked as anywhere else in Symban (rich_text's
        # bare_urls), but never under a label the sender chose.
        assert ">a</a>" not in html
        assert "![x](" in html
        assert "&lt;img src=x&gt; **bold** [a](" in html

    def test_a_heading_or_list_stays_text(self) -> None:
        answers = read_answers(DEFAULT_FORM, _answers(details="# Title\n- item\n1. one\n> quote"))

        html = render_markdown(form_preview(DEFAULT_FORM, answers).description)

        assert html.startswith("<p># Title<br>\n- item<br>\n1. one<br>\n&gt; quote</p>")

    def test_the_description_is_cut_at_the_task_limit(self) -> None:
        long_text = FormField("Notes", FieldKind.LONG_TEXT, required=False)
        form = replace(DEFAULT_FORM, extras=(long_text,))
        answers = read_answers(form, _answers(details="x" * 5000, fields={"Notes": "y" * 5000}))

        assert len(form_preview(form, answers).description) == MAX_TASK_DESCRIPTION_LENGTH

    def test_repeats_group_by_email_and_subject(self) -> None:
        form = replace(DEFAULT_FORM, group_repeats=True)
        answers = read_answers(form, _answers(email="Ana@Example.com"))

        assert form_preview(form, answers).group == "ana@example.com:Access to reports"

    def test_repeats_without_an_email_never_group(self) -> None:
        form = replace(
            DEFAULT_FORM, group_repeats=True, email=replace(DEFAULT_FORM.email, required=False)
        )
        answers = read_answers(form, {"subject": "Hi", "email": ""})

        assert form_preview(form, answers).group == ""


@pytest.mark.unit
class TestEscapeMarkdown:
    def test_it_escapes_every_markdown_mark(self) -> None:
        assert escape_markdown(r"\`*_{}[]()#+-.!|<>~&=") == (
            r"\\\`\*\_\{\}\[\]\(\)\#\+\-\.\!\|\<\>\~\&\="
        )

    def test_plain_words_are_kept(self) -> None:
        assert escape_markdown("Hello, team: 42") == "Hello, team: 42"


@pytest.mark.unit
class TestSampleAnswers:
    def test_answers_every_field_of_the_form_validly(self) -> None:
        form = replace(
            DEFAULT_FORM,
            details=replace(DEFAULT_FORM.details, required=True),
            extras=(
                CHOICE,
                FormField("Team", FieldKind.SHORT_TEXT, required=True),
                FormField("Steps", FieldKind.LONG_TEXT, required=False),
                FormField("Manager", FieldKind.EMAIL, required=True),
            ),
        )

        answers = read_answers(form, sample_answers(form))

        assert answers == FormAnswers(
            subject="Access to the finance dashboard",
            details="I joined the finance team this week and need to see the monthly dashboard.",
            email="ana@example.com",
            extras=(
                ("What is it about?", "A question"),
                ("Team", "An example answer"),
                ("Steps", "An example answer"),
                ("Manager", "ana@example.com"),
            ),
        )
