from collections.abc import Collection

from apps.tasks.domain.mentions import mentioned
from apps.tasks.domain.person_mentions import PANEL_LIMIT, MentionsPanel, PersonMention
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases._mentions import chips, mention_text, person_mention
from apps.workspaces.gateways import membership_gateway
from core.rich_text import MentionRef
from core.user_action import user_action


# The person's side of the agent's inbox (K165): the same capability, which
# an agent reads with list_my_inbox (ADR-001, K115.5).
@user_action("list_my_inbox")
def execute(
    workspace_id: int, person_id: int, *, within: "Collection[int] | None"
) -> MentionsPanel:
    """The person's Mentions panel (K115.5, domain/person_mentions.py): the
    newest mentions of them that others wrote, on every board of the
    workspace, each previewed with every mention named as it is now, and
    how many came after their cursor. Read-only, so it takes no actor.

    Only the mentions on the boards `within` (K395.4: the boards the person
    opens); no default, so a caller always says which, None for every
    board."""
    seen_until = membership_gateway.mentions_seen_until(workspace_id, person_id)
    rows = activity_gateway.list_mentioning_person(
        workspace_id, person_id, PANEL_LIMIT, within=within
    )
    reader = MentionRef("person", person_id)
    names = chips(workspace_id, mentioned(mention_text(row) for row in rows), reader)
    items = tuple(person_mention(row, names, seen_until) for row in rows)
    return MentionsPanel(
        items=items,
        new_count=_new_count(workspace_id, person_id, items, seen_until, within),
        newest_id=items[0].entry_id if items else 0,
    )


def _new_count(
    workspace_id: int,
    person_id: int,
    items: tuple[PersonMention, ...],
    seen_until: int | None,
    within: "Collection[int] | None",
) -> int:
    """Counted from the listed items when they hold every new mention: a
    short list is all of them, and an old item means everything older is
    old too (ids grow). Only a full list of new ones needs the count query,
    so the board and its poll usually pay none."""
    if len(items) < PANEL_LIMIT or not items[-1].new:
        return sum(item.new for item in items)
    return activity_gateway.count_mentioning_person(
        workspace_id, person_id, after_id=seen_until or 0, within=within
    )
