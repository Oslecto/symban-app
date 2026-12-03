import hashlib
from dataclasses import dataclass
from enum import StrEnum

from apps.integrations.domain.templates import render

# Mirror Task.title and the description limit of tasks: a preview shows the
# task a delivery would create, so it is cut where the task would be.
MAX_TASK_TITLE_LENGTH = 200
MAX_TASK_DESCRIPTION_LENGTH = 10_000
# A title is made one line after rendering, which can only shorten it: room
# for whitespace runs to collapse, still bounded (see templates.render).
_TITLE_RENDER_LIMIT = 4 * MAX_TASK_TITLE_LENGTH
# Mirrors IntegrationGroup.key: a longer "Group by" key is stored as its
# hash, so two long keys never merge by sharing a prefix. Rendering stops
# at _GROUP_RENDER_LIMIT to bound memory (see templates.render): keys equal
# that far are the same group.
MAX_GROUP_KEY_LENGTH = 255
_GROUP_RENDER_LIMIT = 10_000

# The integration's public_id starts with it: the URL never carries the pk
# (K134, decision 6), and the prefix makes a pasted id recognizable.
PUBLIC_ID_PREFIX = "ig_"


class Preset(StrEnum):
    """Where an integration's deliveries come from. Each preset fixes how a
    delivery is signed and keyed (verification.PRESET_SIGNING), which
    deliveries it acts on and how (rules.PRESET_EVENTS) and its default
    mapping (PRESET_MAPPINGS)."""

    GENERIC_JSON = "generic_json"
    SENTRY = "sentry"
    GITHUB_ISSUES = "github_issues"
    TYPEFORM = "typeform"
    TALLY = "tally"
    # K135: a form Symban hosts. No provider and no secret; its mapping is
    # fixed (public_form.form_preview), so its templates are never used.
    FORM = "form"
    # K136: emails sent to the integration's own address. No provider
    # signature (Resend's webhook is checked once for all) and a fixed
    # mapping; the address token is its credential.
    EMAIL = "email"
    # K321, retired by K326.5: sign-ups now reach a generic JSON integration
    # through its public URL (apps/lifecycle, onboarding events). Kept only
    # because existing rows still carry it; create_integration refuses it,
    # and deploy 2 (K331) removes it.
    SIGNUPS = "signups"


class Verification(StrEnum):
    """How deliveries prove they come from the provider (ADR-002): an HMAC
    of the body, or a bearer token. Chosen when the secret is set (UI-only)."""

    HMAC = "hmac"
    TOKEN = "token"


class GroupedDone(StrEnum):
    """What a delivery does when its group's task is already in the board's
    last column: reopen that task, or start a new one."""

    REOPEN = "reopen"
    NEW = "new"


class IntegrationStatus(StrEnum):
    ON = "on"
    NEEDS_SECRET = "needs_secret"  # pragma: allowlist secret
    # A public form (K135.2) while this instance has no Turnstile keys: its
    # page takes nothing, so spam never reaches the board unchecked.
    NEEDS_SPAM_CHECK = "needs_spam_check"
    NEEDS_ADDRESS = "needs_address"
    OFF = "off"


@dataclass(frozen=True)
class Mapping:
    """How a delivery becomes a task: its title, its description and the
    "Group by" key (empty: every delivery is a new task)."""

    title_template: str
    description_template: str
    group_by_template: str


@dataclass(frozen=True)
class Preview:
    """The task a payload would make, and the paths the payload lacks."""

    title: str
    description: str
    group: str
    missing: tuple[str, ...]
    # The rule the payload triggers (K326.4, rules.Action's value), the
    # action value it carried and a move's column.
    action: str = "create"
    event: str = ""
    move_to: int | None = None


# Paths confirmed on each provider's documented payload (K134.4; the
# payloads/ fixtures and their sources in _payload_helpers.py).
PRESET_MAPPINGS: dict[Preset, Mapping] = {
    Preset.GENERIC_JSON: Mapping("{title}", "{description}", ""),
    Preset.SENTRY: Mapping(
        "{data.issue.shortId}: {data.issue.title}",
        "{data.issue.culprit}\n\n{data.issue.web_url}",
        "{data.issue.id}",
    ),
    Preset.GITHUB_ISSUES: Mapping(
        "{repository.name}#{issue.number}: {issue.title}",
        "{issue.body}\n\n{issue.html_url}",
        "{repository.full_name}#{issue.number}",
    ),
    Preset.TYPEFORM: Mapping(
        "{form_response.definition.title}: new response",
        "{@answers}\n\n{form_response.response_url}",
        "",
    ),
    Preset.TALLY: Mapping("{data.formName}: new response", "{@answers}", ""),
    # Stored for the record only: a form's answers go through form_preview.
    Preset.FORM: Mapping("{subject}", "{details}", ""),
    # Stored for the record only: the worker maps an email (K136.2).
    Preset.EMAIL: Mapping("{subject}", "{text}", ""),
    Preset.SIGNUPS: Mapping(
        "New sign-up: {workspace.name}",
        "User id: {user_id}\n"
        "Workspace: {workspace.name} (id {workspace.id})\n"
        "Email: {email}\n"
        "Method: {method}\n"
        "At: {at} (UTC)",
        "",
    ),
}


def integration_status(
    *, enabled: bool, preset: Preset, has_secret: bool, spam_check_ready: bool
) -> IntegrationStatus:
    """Off when switched off; else it takes deliveries only once it has a
    secret (ADR-002, item 2). A public form has none to set (K135); it
    takes requests only while the instance has its spam check (ADR-003).
    An email integration's secret is its address (K136). A sign-ups one
    (K321) needs nothing: no request from outside ever reaches it."""
    if not enabled:
        return IntegrationStatus.OFF
    if preset is Preset.FORM:
        return IntegrationStatus.ON if spam_check_ready else IntegrationStatus.NEEDS_SPAM_CHECK
    if preset is Preset.SIGNUPS:
        return IntegrationStatus.ON
    if preset is Preset.EMAIL and not has_secret:
        return IntegrationStatus.NEEDS_ADDRESS
    if has_secret:
        return IntegrationStatus.ON
    return IntegrationStatus.NEEDS_SECRET


def preview(mapping: Mapping, payload: object) -> Preview:
    """Render the mapping for one payload, cut to the task's limits while
    rendering (memory stays bounded). The title is one line, as a task title
    is; a group key over MAX_GROUP_KEY_LENGTH is its hash (group_key)."""
    title = render(mapping.title_template, payload, limit=_TITLE_RENDER_LIMIT)
    description = render(mapping.description_template, payload, limit=MAX_TASK_DESCRIPTION_LENGTH)
    group = render(mapping.group_by_template, payload, limit=_GROUP_RENDER_LIMIT)
    missing = dict.fromkeys((*title.missing, *description.missing, *group.missing))
    return Preview(
        title=" ".join(title.text.split())[:MAX_TASK_TITLE_LENGTH],
        description=description.text,
        group=group_key(group.text),
        missing=tuple(missing),
    )


def group_key(text: str) -> str:
    if len(text) <= MAX_GROUP_KEY_LENGTH:
        return text
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()
