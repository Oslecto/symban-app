"""Action rules (K134.4): what a delivery does, read from the payload of
providers that send one event per change (a Sentry issue resolved, a
GitHub issue closed).

A preset names the header that says which resource a delivery is about
(only that one is acted on), the payload path of its action and the
default rules `{action value: what to do}`. An integration keeps its own
copy of the rules, which a person or agent may edit (update_integration).
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import StrEnum

from apps.integrations.domain.entities import Preset
from apps.integrations.domain.exceptions import InvalidActionPath, InvalidActionRules
from apps.integrations.domain.templates import value_at

# A delivery log keeps the action value it saw, at most this long; a rule's
# value can be no longer.
MAX_EVENT_LENGTH = 40
MAX_ACTION_RULES = 50
# Mirrors Integration.action_path.
MAX_ACTION_PATH_LENGTH = 100


class Action(StrEnum):
    CREATE = "create"  # a new task, or "Group by" (comment, reopen)
    COMMENT = "comment"  # on the group's open task
    CLOSE = "close"  # move the group's task to the closing column
    REOPEN = "reopen"  # move the group's closed task back
    IGNORE = "ignore"
    # K326.4: move the group's task forward to a rule's column. Only from a
    # MoveTo rule, never a bare value: the column is part of the rule.
    MOVE = "move"


@dataclass(frozen=True)
class MoveTo:
    """A rule that moves the group's task forward to a column of the board
    (K326.4), stored as `{"move_to": <column id>}`."""

    column_id: int


type Rule = Action | MoveTo


@dataclass(frozen=True)
class Events:
    """Which deliveries a preset acts on and how it reads their action.
    Without `header`, every delivery; without `action_path`, every delivery
    creates."""

    header: str = ""
    value: str = ""
    action_path: str = ""
    default_rules: Mapping[str, Action] = field(default_factory=dict)


@dataclass(frozen=True)
class Triggered:
    """What a delivery asks for, and the action value it carried."""

    action: Action
    event: str
    # The column a MOVE goes to.
    move_to: int | None = None


# From each provider's documentation (K134.4): Sentry's issue webhook
# actions, GitHub's `issues` event actions. A GitHub comment is another
# event (issue_comment), so it is not acted on.
PRESET_EVENTS: dict[Preset, Events] = {
    Preset.GENERIC_JSON: Events(),
    Preset.SENTRY: Events(
        header="Sentry-Hook-Resource",
        value="issue",
        action_path="action",
        default_rules={
            "created": Action.CREATE,
            "resolved": Action.CLOSE,
            "unresolved": Action.REOPEN,
            "assigned": Action.COMMENT,
            "archived": Action.COMMENT,
        },
    ),
    Preset.GITHUB_ISSUES: Events(
        header="X-GitHub-Event",
        value="issues",
        action_path="action",
        default_rules={
            "opened": Action.CREATE,
            "edited": Action.COMMENT,
            "closed": Action.CLOSE,
            "reopened": Action.REOPEN,
        },
    ),
    Preset.TYPEFORM: Events(),
    Preset.TALLY: Events(),
    Preset.FORM: Events(),
    Preset.EMAIL: Events(),
    Preset.SIGNUPS: Events(),
}


def events_of(preset: Preset, action_path: str) -> Events:
    """How an integration reads its deliveries' action: its preset's way,
    or, for generic JSON, the event field it was given (K326.4)."""
    if preset is Preset.GENERIC_JSON and action_path:
        return replace(PRESET_EVENTS[preset], action_path=action_path)
    return PRESET_EVENTS[preset]


def triggered_action(
    events: Events, rules: Mapping[str, Rule], headers: Mapping[str, str], payload: object
) -> Triggered:
    """The action a delivery triggers under `rules`. A delivery about
    another resource (a GitHub ping, a Sentry installation), or whose action
    has no rule, is ignored."""
    if events.header and headers.get(events.header, "").strip().lower() != events.value:
        return Triggered(Action.IGNORE, "")
    if not events.action_path:
        return Triggered(Action.CREATE, "")
    value = value_at(payload, events.action_path)
    event = value[:MAX_EVENT_LENGTH] if isinstance(value, str) else ""
    rule = rules.get(event, Action.IGNORE)
    if isinstance(rule, MoveTo):
        return Triggered(Action.MOVE, event, rule.column_id)
    return Triggered(rule, event)


def previewed_action(events: Events, rules: Mapping[str, Rule], payload: object) -> Triggered:
    """The action a sample triggers, taking it as the resource the preset
    acts on (a sample has no headers)."""
    return triggered_action(events, rules, {events.header: events.value}, payload)


def parse_action_rules(value: object) -> dict[str, Rule]:
    """`{action value: action or {"move_to": column id}}`. Raises
    InvalidActionRules."""
    if not isinstance(value, dict):
        raise InvalidActionRules("Action rules must be an object of {action value: action}.")
    if len(value) > MAX_ACTION_RULES:
        raise InvalidActionRules(f"At most {MAX_ACTION_RULES} action rules.")
    return {_rule_value(key): _rule(rule) for key, rule in value.items()}


def rules_json(rules: Mapping[str, Rule]) -> dict[str, object]:
    """The rules as stored and sent (parse_action_rules reads them back)."""
    return {
        value: {"move_to": rule.column_id} if isinstance(rule, MoveTo) else rule.value
        for value, rule in rules.items()
    }


def move_columns(rules: Mapping[str, Rule]) -> set[int]:
    """The columns the rules move tasks to: the use case checks they are on
    the integration's board."""
    return {rule.column_id for rule in rules.values() if isinstance(rule, MoveTo)}


def check_rules_fit(
    preset: Preset, rules: Mapping[str, Rule], *, action_path: str = "", group_by: str = ""
) -> None:
    """Rules only mean something for deliveries that carry an action (the
    preset's, or generic JSON's event field), and a move needs Group by to
    know which task to move. Raises InvalidActionRules."""
    if rules and not events_of(preset, action_path).action_path:
        raise InvalidActionRules(
            f"{preset.value} deliveries have no action: leave the rules empty."
        )
    if move_columns(rules) and not group_by.strip():
        raise InvalidActionRules(
            "Move to column needs Group by (Mapping): it moves the task of the delivery's group."
        )


def parse_action_path(value: str) -> str:
    """Generic JSON's event field (K326.4): the payload path whose value the
    rules match, like `event` or `data.kind`; empty for none. Raises
    InvalidActionPath."""
    path = value.strip()
    if len(path) > MAX_ACTION_PATH_LENGTH or any(c in path for c in "{} \t\n"):
        raise InvalidActionPath(
            "The Event field is a payload path like event or data.kind, "
            f"at most {MAX_ACTION_PATH_LENGTH} characters."
        )
    return path


def check_action_path_fits(preset: Preset, action_path: str) -> None:
    """The other presets read their action where their provider puts it.
    Raises InvalidActionPath."""
    if action_path and preset is not Preset.GENERIC_JSON:
        raise InvalidActionPath("Only a generic JSON integration has an Event field.")


def _rule_value(key: str) -> str:
    if not key.strip() or len(key) > MAX_EVENT_LENGTH:
        raise InvalidActionRules(f"Each action value must have 1 to {MAX_EVENT_LENGTH} characters.")
    return key


def _rule(value: object) -> Rule:
    if isinstance(value, dict):
        return _move_to(value)
    if value not in tuple(Action) or value == Action.MOVE:
        raise InvalidActionRules(
            "Each action must be one of create, comment, close, reopen, ignore "
            'or {"move_to": <column id>}.'
        )
    return Action(str(value))


def _move_to(value: dict[object, object]) -> MoveTo:
    column_id = value.get("move_to")
    # bool is an int to Python: {"move_to": true} is not a column.
    if set(value) != {"move_to"} or type(column_id) is not int or column_id < 1:
        raise InvalidActionRules('A move is {"move_to": <column id>}.')
    return MoveTo(column_id)
