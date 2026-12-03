from collections.abc import Iterable

from apps.tasks.domain.mentions import MentionChip, MentionRef, mentioned
from apps.tasks.usecases._mentions import chips
from core.user_action import user_action


@user_action("list_people", "list_agents")
def execute(
    workspace_id: int, texts: Iterable[str], reader_id: int | None
) -> dict[MentionRef, MentionChip]:
    """How each mention in `texts` shows now (K115): the current name of
    the workspace's person or agent it names (archived agents included), or
    nothing for one it no longer names (a person who left, an id of another
    workspace), which then reads as its label. `reader_id` is the signed-in
    person, whose own mentions are marked. Read-only, so it takes no actor;
    the texts reach no query, only the ids they mention.

    Feeds the task modal's chips; MCP agents read the raw text and resolve
    names with list_people/list_agents.
    """
    reader = None if reader_id is None else MentionRef("person", reader_id)
    return chips(workspace_id, mentioned(texts), reader)
