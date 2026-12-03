"""Board templates (#12): a template only decides the columns a new board
starts with. After that the columns are the board's own (#13)."""

from dataclasses import dataclass

from apps.boards.domain.exceptions import UnknownBoardTemplate


@dataclass(frozen=True)
class BoardTemplate:
    key: str
    name: str
    columns: tuple[str, ...]


# As in the v6 prototype's "New board" modal (TPL), in its order, then the
# areas the onboarding guide (K148) adds; their columns are the stages of
# their process model (process_models.py).
BOARD_TEMPLATES: tuple[BoardTemplate, ...] = (
    BoardTemplate(
        "prospecting", "Prospecting", ("Lead", "Contacted", "Meeting", "Proposal", "Won/Lost")
    ),
    BoardTemplate("dev", "Dev", ("Backlog", "In development", "In review", "QA", "Ready")),
    BoardTemplate("marketing", "Marketing", ("Idea", "Planning", "Production", "Live", "Review")),
    BoardTemplate("activities", "Activities", ("To do", "Doing", "Done")),
    BoardTemplate("blank", "Blank", ("To do", "In progress", "Done")),
    BoardTemplate(
        "support", "Support", ("New", "Triage", "Answering", "Waiting on customer", "Solved")
    ),
    BoardTemplate(
        "accounts_payable",
        "Bills to pay",
        ("Received", "Check", "Approval", "Scheduled", "Paid"),
    ),
    BoardTemplate("recruiting", "Hiring", ("Opening", "Screening", "Interviews", "Offer", "Hired")),
)
_BY_KEY = {template.key: template for template in BOARD_TEMPLATES}

# For a caller that picks none: the columns every board got before templates
# existed (#6). The UI and the MCP tool always name one.
DEFAULT_TEMPLATE = "activities"


def board_template(key: str) -> BoardTemplate:
    """Raises UnknownBoardTemplate for a key that is not in BOARD_TEMPLATES."""
    try:
        return _BY_KEY[key]
    except KeyError as exc:
        keys = ", ".join(_BY_KEY)
        raise UnknownBoardTemplate(f"Unknown board template {key!r}; use one of: {keys}.") from exc
