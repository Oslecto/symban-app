"""Approval requests (#22): an agent stops and asks a human before going on.

A task is 'Waiting on you' while it has an open request. That is derived from
the request, never an agent status (K1.3), and a task has at most one open
request (K1.2): a new one supersedes the previous.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from apps.tasks.domain.exceptions import InvalidApprovalAnswer, InvalidApprovalRequest

# Mirror `ApprovalRequest.question` / `.action_label` / `.answer` in models.py.
MAX_QUESTION_LENGTH = 2000
MAX_ACTION_LABEL_LENGTH = 40
MAX_ANSWER_LENGTH = 2000
DEFAULT_ACTION_LABEL = "Approve"


class ApprovalState(StrEnum):
    """`open` until a human answers (`approved` / `replied`, #23), the agent
    asks again on the same task (`superseded`) or the agent is archived
    (`withdrawn`, K109). Only `open` can change."""

    OPEN = "open"
    APPROVED = "approved"
    REPLIED = "replied"
    SUPERSEDED = "superseded"
    WITHDRAWN = "withdrawn"


def normalize_question(question: str) -> str:
    """Strip the ends only: inner line breaks are the agent's formatting.

    Raises InvalidApprovalRequest when nothing is left or it is too long.
    """
    normalized = question.strip()
    if not normalized:
        raise InvalidApprovalRequest("The question is required.")
    if len(normalized) > MAX_QUESTION_LENGTH:
        raise InvalidApprovalRequest(
            f"The question must be at most {MAX_QUESTION_LENGTH} characters."
        )
    return normalized


def normalize_action_label(label: str | None) -> str:
    """The approve button's text, one line. Blank or absent means 'Approve'.

    Raises InvalidApprovalRequest when it is too long for a button.
    """
    normalized = " ".join((label or "").split())
    if not normalized:
        return DEFAULT_ACTION_LABEL
    if len(normalized) > MAX_ACTION_LABEL_LENGTH:
        raise InvalidApprovalRequest(
            f"The action label must be at most {MAX_ACTION_LABEL_LENGTH} characters."
        )
    return normalized


@dataclass(frozen=True)
class Answer:
    """How a human closes an open request: `approved` (optionally with a
    note) or `replied` (with text, e.g. 'not yet, wait for Monday')."""

    state: ApprovalState
    text: str


def normalize_answer(text: str | None, *, approve: bool) -> Answer:
    """Strip the ends only, as the question. Raises InvalidApprovalAnswer
    for a reply without text or an answer that is too long."""
    normalized = (text or "").strip()
    if not approve and not normalized:
        raise InvalidApprovalAnswer("A reply needs some text.")
    if len(normalized) > MAX_ANSWER_LENGTH:
        raise InvalidApprovalAnswer(f"The answer must be at most {MAX_ANSWER_LENGTH} characters.")
    return Answer(ApprovalState.APPROVED if approve else ApprovalState.REPLIED, normalized)


# K269: options an agent may offer instead of one yes. Mirror
# `ApprovalRequest.options` / `.choices` in models.py. The first option is
# the recommended one; keys are letters by order, so none is stored.
MIN_OPTIONS = 2
MAX_OPTIONS = 6
MAX_OPTION_LENGTH = 120


@dataclass(frozen=True)
class ApprovalOption:
    key: str
    label: str


def _key(index: int) -> str:
    return chr(ord("A") + index)


def normalize_options(options: Sequence[str] | None, *, multiple: bool) -> tuple[str, ...]:
    """Each label on one line. None or empty: a request as before K269,
    which cannot be `multiple`.

    Raises InvalidApprovalRequest for a count outside 2..6, a blank or long
    label, the same label twice, or `multiple` without options.
    """
    if not options:
        if multiple:
            raise InvalidApprovalRequest("multiple needs options.")
        return ()
    if not MIN_OPTIONS <= len(options) <= MAX_OPTIONS:
        raise InvalidApprovalRequest(f"Give {MIN_OPTIONS} to {MAX_OPTIONS} options.")
    labels = tuple(" ".join(option.split()) for option in options)
    if not all(labels):
        raise InvalidApprovalRequest("An option cannot be blank.")
    if any(len(label) > MAX_OPTION_LENGTH for label in labels):
        raise InvalidApprovalRequest(f"Each option must be at most {MAX_OPTION_LENGTH} characters.")
    if len({label.casefold() for label in labels}) != len(labels):
        raise InvalidApprovalRequest("The options must differ.")
    return labels


def keyed_options(labels: Sequence[str]) -> tuple[ApprovalOption, ...]:
    return tuple(ApprovalOption(_key(index), label) for index, label in enumerate(labels))


def normalize_choices(
    choices: Sequence[str] | None, options: Sequence[str], *, multiple: bool
) -> tuple[str, ...]:
    """The keys an approval chooses, in option order. None or empty on a
    request with options is the recommended one (the first, "A"), so a
    plain approve keeps working.

    Raises InvalidApprovalAnswer for choices on a request without options,
    an unknown key, a key twice, or more than one on a single-choice
    request.
    """
    if not options:
        if choices:
            raise InvalidApprovalAnswer("This request has no options; leave choices out.")
        return ()
    if not choices:
        return (_key(0),)
    keys = [_key(index) for index in range(len(options))]
    chosen = [choice.strip().upper() for choice in choices]
    for choice in chosen:
        if choice not in keys:
            raise InvalidApprovalAnswer(f"Unknown choice: {choice}. Choose from {', '.join(keys)}.")
    if len(set(chosen)) != len(chosen):
        raise InvalidApprovalAnswer("Choose each option once.")
    if not multiple and len(chosen) != 1:
        raise InvalidApprovalAnswer("Choose exactly one option.")
    return tuple(sorted(chosen, key=keys.index))
