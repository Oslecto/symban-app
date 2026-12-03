from apps.tasks.domain.mentions import mentioned
from apps.tasks.domain.person_mentions import PANEL_LIMIT, PersonMention
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases._mentions import chips, mention_text, person_mention
from core.rich_text import MentionRef
from core.user_action import user_action


# The open board's slice of the person's mentions (K232.2, K241): an agent
# reads the same in its inbox (list_my_inbox), as for the Mentions panel.
@user_action("list_my_inbox")
def execute(workspace_id: int, person_id: int, board_id: int) -> tuple[PersonMention, ...]:
    """The newest mentions of the person on the cards of one board of the
    workspace, that others wrote, newest first and previewed as the
    Mentions panel shows them; nothing for a board outside the workspace.
    What the browser notifies about while the board is open. Read-only, so
    it takes no actor, and it moves no cursor: the browser keeps its own."""
    rows = activity_gateway.list_mentioning_person_on_board(
        workspace_id, person_id, board_id, PANEL_LIMIT
    )
    names = chips(
        workspace_id, mentioned(mention_text(row) for row in rows), MentionRef("person", person_id)
    )
    return tuple(person_mention(row, names, seen_until=None) for row in rows)
