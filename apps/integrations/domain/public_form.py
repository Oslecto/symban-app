"""The public form (K135): an integration whose deliveries are the answers
to a form Symban hosts (its page is K135.2) instead of a provider's
webhook. It asks a subject (the task's title, always required), details
and an email, plus a few extra fields; every label and text is editable.

Its mapping is fixed, not templates: the subject is the title; the
details, each extra as "Label: answer" and "From: <email>" are the
description. Anyone may send it, so the answers go in as literal text:
Markdown and HTML in them never render (escape_markdown).
"""

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from enum import StrEnum
from urllib.parse import urlsplit

from apps.integrations.domain.entities import MAX_TASK_DESCRIPTION_LENGTH, Preview, group_key
from apps.integrations.domain.exceptions import InvalidForm, InvalidFormAnswers

MAX_EXTRA_FIELDS = 8
MAX_LABEL_LENGTH = 60
MAX_OPTIONS = 20
MAX_OPTION_LENGTH = 100
MAX_FORM_TITLE_LENGTH = 100
MAX_FORM_TEXT_LENGTH = 500
MAX_EMBED_ORIGINS = 10


class FieldKind(StrEnum):
    SHORT_TEXT = "short_text"
    LONG_TEXT = "long_text"
    EMAIL = "email"
    CHOICE = "choice"


# The longest answer each kind takes. A short text is the title's length
# (the subject is one); an email is RFC 5321's 254.
ANSWER_LIMITS = {
    FieldKind.SHORT_TEXT: 200,
    FieldKind.LONG_TEXT: 5000,
    FieldKind.EMAIL: 254,
    FieldKind.CHOICE: MAX_OPTION_LENGTH,
}


@dataclass(frozen=True)
class FormField:
    label: str
    kind: FieldKind
    required: bool
    options: tuple[str, ...] = ()


@dataclass(frozen=True)
class PublicForm:
    """What the page shows and asks. The three fixed fields keep their
    kind; only their label (and whether details and email are required)
    changes."""

    title: str
    intro: str
    success: str
    subject: FormField
    details: FormField
    email: FormField
    extras: tuple[FormField, ...]
    # The sites allowed to show the page in an iframe (K135.2:
    # frame-ancestors); none means only the link works.
    embed_origins: tuple[str, ...]
    # "Same email and subject → comment": repeats go to one task.
    group_repeats: bool

    @property
    def fields(self) -> tuple[FormField, ...]:
        return (self.subject, self.details, self.email, *self.extras)


DEFAULT_FORM = PublicForm(
    title="Send us a request",
    intro="Tell us what you need. The team reads every request and replies by email.",
    success="Thanks! The team will reply by email.",
    subject=FormField("Subject", FieldKind.SHORT_TEXT, required=True),
    details=FormField("Details", FieldKind.LONG_TEXT, required=False),
    email=FormField("Your email", FieldKind.EMAIL, required=True),
    extras=(
        FormField(
            "What is it about?",
            FieldKind.CHOICE,
            required=False,
            options=(
                "A question",
                "A change or new feature",
                "Access or account",
                "Something else",
            ),
        ),
    ),
    embed_origins=(),
    group_repeats=False,
)

# The fixed fields, by the key that names them in the form's JSON and in
# the answers.
_FIXED = {
    "subject": FieldKind.SHORT_TEXT,
    "details": FieldKind.LONG_TEXT,
    "email": FieldKind.EMAIL,
}


@dataclass(frozen=True)
class FormEdit:
    """The parts of a form an edit replaces; a part left None is kept.
    `extras` replaces every extra field."""

    title: str | None = None
    intro: str | None = None
    success: str | None = None
    subject: FormField | None = None
    details: FormField | None = None
    email: FormField | None = None
    extras: tuple[FormField, ...] | None = None
    embed_origins: tuple[str, ...] | None = None
    group_repeats: bool | None = None


@dataclass(frozen=True)
class FormAnswers:
    """One sending's answers, cleaned; an extra as (label, answer)."""

    subject: str
    details: str
    email: str
    extras: tuple[tuple[str, str], ...]


def form_json(form: PublicForm) -> dict[str, object]:
    """The form as stored and as MCP shows it; parse_form reads it back."""
    return {
        "title": form.title,
        "intro": form.intro,
        "success": form.success,
        **{key: _fixed_json(getattr(form, key)) for key in _FIXED},
        "fields": [_extra_json(field) for field in form.extras],
        "embed_origins": list(form.embed_origins),
        "group_repeats": form.group_repeats,
    }


def _fixed_json(field: FormField) -> dict[str, object]:
    return {"label": field.label, "required": field.required}


def _extra_json(field: FormField) -> dict[str, object]:
    shown: dict[str, object] = {
        "label": field.label,
        "kind": field.kind.value,
        "required": field.required,
    }
    if field.kind is FieldKind.CHOICE:
        shown["options"] = list(field.options)
    return shown


def parse_form(value: object) -> PublicForm:
    """A whole form from its JSON (form_json), each part checked as an
    edit's. Raises InvalidForm."""
    return apply_form_edit(parse_form_edit(value), DEFAULT_FORM)


def parse_form_edit(value: object) -> FormEdit:
    """The parts of a form an edit gives, each checked. Raises InvalidForm."""
    if not isinstance(value, dict):
        raise InvalidForm("The form must be an object.")
    if not value:
        raise InvalidForm("Give at least one part of the form to change.")
    unknown = [str(key) for key in value if key not in _PARTS]
    if unknown:
        raise InvalidForm(f"Unknown part of the form: {', '.join(unknown)}.")
    return FormEdit(
        title=_part(value, "title", _form_title),
        intro=_part(value, "intro", _intro),
        success=_part(value, "success", _success),
        subject=_part(value, "subject", _fixed("subject")),
        details=_part(value, "details", _fixed("details")),
        email=_part(value, "email", _fixed("email")),
        extras=_part(value, "fields", _extras),
        embed_origins=_part(value, "embed_origins", _origins),
        group_repeats=_part(value, "group_repeats", _group_repeats),
    )


def apply_form_edit(edit: FormEdit, form: PublicForm) -> PublicForm:
    """The form after the edit. Raises InvalidForm when two fields would
    share a label (the answers name the extras by it)."""
    given = {
        f.name: getattr(edit, f.name) for f in fields(edit) if getattr(edit, f.name) is not None
    }
    updated = replace(form, **given)
    labels = [field.label.casefold() for field in updated.fields]
    if len(set(labels)) != len(labels):
        raise InvalidForm("Each field needs its own label, ignoring case.")
    return updated


def read_answers(form: PublicForm, answers: object) -> FormAnswers:
    """The answers to `form`: {subject, details, email, fields: {label:
    answer}}, a field left out being empty. Each is cleaned (control
    characters dropped; one line but for long text) and checked. Raises
    InvalidFormAnswers naming every wrong one."""
    if not isinstance(answers, dict):
        raise InvalidFormAnswers({"answers": "The answers must be an object."})
    errors: dict[str, str] = {}
    for key in answers:
        if key not in (*_FIXED, "fields"):
            errors[str(key)] = "Unknown field."
    given_extras = answers.get("fields", {})
    if not isinstance(given_extras, dict):
        errors["fields"] = "fields must be an object of {label: answer}."
        given_extras = {}
    labels = {field.label for field in form.extras}
    for label in given_extras:
        if label not in labels:
            errors[str(label)] = "Unknown field."
    fixed = {key: _answer(getattr(form, key), answers.get(key), key, errors) for key in _FIXED}
    extras = tuple(
        (field.label, _answer(field, given_extras.get(field.label), field.label, errors))
        for field in form.extras
    )
    if errors:
        raise InvalidFormAnswers(errors)
    return FormAnswers(fixed["subject"], fixed["details"], fixed["email"], extras)


def form_preview(form: PublicForm, answers: FormAnswers) -> Preview:
    """The task the answers make: the subject as title; the details, each
    extra answered and the email as the description, all literal text."""
    blocks = [escape_markdown(answers.details)] if answers.details else []
    blocks += [
        f"{escape_markdown(label)}: {escape_markdown(answer)}"
        for label, answer in answers.extras
        if answer
    ]
    if answers.email:
        blocks.append(f"From: {escape_markdown(answers.email)}")
    group = ""
    if form.group_repeats and answers.email:
        group = group_key(f"{answers.email.lower()}:{answers.subject}")
    return Preview(
        title=answers.subject,
        description="\n\n".join(blocks)[:MAX_TASK_DESCRIPTION_LENGTH],
        group=group,
        missing=(),
    )


# What the configuration page's preview fills a form with (K135.3).
_SAMPLE_EMAIL = "ana@example.com"
_SAMPLE_ANSWER = "An example answer"


def sample_answers(form: PublicForm) -> dict[str, object]:
    """Answers to every field of `form` that read_answers accepts, so the
    configuration page can preview the task a sending makes. A choice
    takes its first option."""
    return {
        "subject": "Access to the finance dashboard",
        "details": "I joined the finance team this week and need to see the monthly dashboard.",
        "email": _SAMPLE_EMAIL,
        "fields": {field.label: _sample(field) for field in form.extras},
    }


def _sample(field: FormField) -> str:
    if field.kind is FieldKind.CHOICE:
        return field.options[0]
    return _SAMPLE_EMAIL if field.kind is FieldKind.EMAIL else _SAMPLE_ANSWER


# Every character that can start or end Markdown (emphasis, links and
# images, headings, lists, quotes, code, tables, entities, setext
# underlines, raw HTML): CommonMark lets any of them be backslash-escaped.
_MARKDOWN_MARKS = re.compile(r"([\\`*_{}\[\]()#+\-.!|<>~&=])")


def escape_markdown(text: str) -> str:
    """`text` as Markdown that renders as itself: what a stranger typed in
    a form never becomes a link, an image or markup."""
    return _MARKDOWN_MARKS.sub(r"\\\1", text)


# --- parsing the parts of a form ------------------------------------------

_EMAIL = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


_PARTS = (
    "title",
    "intro",
    "success",
    *_FIXED,
    "fields",
    "embed_origins",
    "group_repeats",
)


def _part[T](value: dict[str, object], key: str, parse: Callable[[object], T]) -> T | None:
    return parse(value[key]) if key in value else None


def _form_title(value: object) -> str:
    return _text("The form title", value, MAX_FORM_TITLE_LENGTH, one_line=True)


def _intro(value: object) -> str:
    return _text("The intro", value, MAX_FORM_TEXT_LENGTH, required=False)


def _success(value: object) -> str:
    return _text("The message after sending", value, MAX_FORM_TEXT_LENGTH)


def _text(
    name: str, value: object, limit: int, *, one_line: bool = False, required: bool = True
) -> str:
    if not isinstance(value, str):
        raise InvalidForm(f"{name} must be text.")
    text = " ".join(value.split()) if one_line else value.strip()
    if required and not text:
        raise InvalidForm(f"{name} is required.")
    if len(text) > limit:
        raise InvalidForm(f"{name} must be at most {limit} characters.")
    return text


def _group_repeats(value: object) -> bool:
    return _flag("group_repeats", value)


def _label(value: object) -> str:
    label = " ".join(value.split()) if isinstance(value, str) else ""
    if not label:
        raise InvalidForm("Each field needs a label.")
    if len(label) > MAX_LABEL_LENGTH:
        raise InvalidForm(f"Labels must be at most {MAX_LABEL_LENGTH} characters.")
    return label


def _flag(name: str, value: object) -> bool:
    if not isinstance(value, bool):
        raise InvalidForm(f"{name} must be true or false.")
    return value


def _fixed(key: str) -> Callable[[object], FormField]:
    def parse(value: object) -> FormField:
        if not isinstance(value, dict) or "label" not in value:
            raise InvalidForm(f"{key} must be an object with a label.")
        if set(value) - {"label", "required"}:
            raise InvalidForm(f"{key} takes only label, required.")
        required = key == "subject" or _flag("required", value.get("required", False))
        return FormField(_label(value["label"]), _FIXED[key], required)

    return parse


def _extra(value: object) -> FormField:
    if not isinstance(value, dict) or not {"label", "kind"} <= set(value):
        raise InvalidForm("Each field must be an object with a label and a kind.")
    if set(value) - {"label", "kind", "required", "options"}:
        raise InvalidForm("A field takes only label, kind, required, options.")
    try:
        kind = FieldKind(value["kind"])
    except ValueError as exc:
        raise InvalidForm("kind must be short_text, long_text, email or choice.") from exc
    if kind is not FieldKind.CHOICE and "options" in value:
        raise InvalidForm("Only a choice field has options.")
    options = _options(value.get("options", [])) if kind is FieldKind.CHOICE else ()
    return FormField(
        _label(value["label"]), kind, _flag("required", value.get("required", False)), options
    )


def _options(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_OPTIONS:
        raise InvalidForm(f"A choice field needs 1 to {MAX_OPTIONS} options.")
    if not all(isinstance(option, str) for option in value):
        raise InvalidForm("Options must be text.")
    options = tuple(" ".join(option.split()) for option in value)
    if not all(options):
        raise InvalidForm("Options cannot be blank.")
    if any(len(option) > MAX_OPTION_LENGTH for option in options):
        raise InvalidForm(f"Options must be at most {MAX_OPTION_LENGTH} characters.")
    if len({option.casefold() for option in options}) != len(options):
        raise InvalidForm("Each option must be different.")
    return options


def _extras(value: object) -> tuple[FormField, ...]:
    if not isinstance(value, list):
        raise InvalidForm("fields must be a list of fields.")
    if len(value) > MAX_EXTRA_FIELDS:
        raise InvalidForm(f"At most {MAX_EXTRA_FIELDS} extra fields.")
    return tuple(_extra(field) for field in value)


def _origins(value: object) -> tuple[str, ...]:
    if not isinstance(value, list):
        raise InvalidForm("embed_origins must be a list of sites.")
    if len(value) > MAX_EMBED_ORIGINS:
        raise InvalidForm(f"At most {MAX_EMBED_ORIGINS} sites may embed the form.")
    return tuple(dict.fromkeys(_origin(origin) for origin in value))


# A host name or IPv4 address: no wildcard, no user, no path.
_HOST = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*")
_LOCAL_HOSTS = ("localhost", "127.0.0.1")


def _origin(value: object) -> str:
    """A site as a CSP source: https://host[:port], or http on this
    machine (to try the embed in development)."""
    if not isinstance(value, str):
        raise InvalidForm("Each site must be text, like https://example.com.")
    text = value.strip().lower().removesuffix("/")
    parts = urlsplit(text)
    try:
        port = parts.port
    except ValueError:
        port = -1
    host = parts.hostname or ""
    secure = parts.scheme == "https" or (parts.scheme == "http" and host in _LOCAL_HOSTS)
    plain = not (parts.path or parts.query or parts.fragment or parts.username)
    if not (secure and plain and port not in (-1, 0) and _HOST.fullmatch(host)):
        raise InvalidForm(f"{value.strip()} is not a site like https://example.com.")
    return f"{parts.scheme}://{host}" + (f":{port}" if port is not None else "")


# --- reading the answers ---------------------------------------------------


def _answer(field: FormField, value: object, name: str, errors: dict[str, str]) -> str:
    """The cleaned answer, or "" with the problem added to `errors`."""
    if value is None:
        value = ""
    if not isinstance(value, str):
        errors[name] = "Answer with text."
        return ""
    answer = _clean(value, lines=field.kind is FieldKind.LONG_TEXT)
    problem = _problem(field, answer)
    if problem:
        errors[name] = problem
    return answer


def _clean(value: str, *, lines: bool) -> str:
    """Control characters (NUL, escapes) are never part of an answer: one
    line of text with every run of whitespace a space, or for long text
    its lines, each without control characters but tabs."""
    if not lines:
        return " ".join("".join(" " if _control(c) else c for c in value).split())
    text = value.replace("\r\n", "\n").replace("\r", "\n")
    lines_kept = (
        "".join(c for c in line if c == "\t" or not _control(c)) for line in text.split("\n")
    )
    return "\n".join(lines_kept).strip()


def _control(character: str) -> bool:
    return unicodedata.category(character) == "Cc"


def _problem(field: FormField, answer: str) -> str:
    if not answer:
        return "This field is required." if field.required else ""
    limit = ANSWER_LIMITS[field.kind]
    if len(answer) > limit:
        return f"At most {limit} characters."
    if field.kind is FieldKind.EMAIL and not _EMAIL.fullmatch(answer):
        return "Enter an email address like name@example.com."
    if field.kind is FieldKind.CHOICE and answer not in field.options:
        return "Pick one of the options."
    return ""
