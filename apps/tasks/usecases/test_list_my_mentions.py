import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, list_columns
from apps.tasks._mention_helpers import token
from apps.tasks.domain.activity import ActivityKind
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.entities import TaskData
from apps.tasks.domain.person_mentions import MentionsPanel
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import activity_gateway
from apps.tasks.usecases import (
    add_comment,
    create_task,
    list_my_mentions,
    mark_mentions_seen_for_person,
    update_task,
)
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory
from core.rich_text import MentionRef


class Mentions:
    """A workspace with two boards, the person `me`, another person
    `them` and an agent of the first board."""

    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        # Named Mia: a preview reads the current name, never the token's label.
        self.me = MembershipFactory.create(
            workspace_id=self.workspace_id, user__first_name="Mia", user__last_name=""
        ).user_id
        self.them = MembershipFactory.create(workspace_id=self.workspace_id).user_id
        self.sales = create_board.execute(self.workspace_id, BoardData(name="Sales"))
        self.ops = create_board.execute(self.workspace_id, BoardData(name="Ops"))
        self.agent = AgentFactory.create(board=self.sales, name="Scout")
        self.keys: dict[int, str] = {}
        self.first = self.task(self.sales.id, "First")
        self.second = self.task(self.ops.id, "Second")

    def task(self, board_id: int, title: str, description: str = "") -> int:
        column = list_columns.execute(self.workspace_id, board_id)[0]
        task = create_task.execute(
            self.workspace_id,
            column.id,
            TaskData(title=title, description=description),
            actor=Actor.person(self.them),
        )
        self.keys[task.id] = task.key
        return task.id

    def comment(self, task_id: int, text: str, actor: Actor | None = None) -> int:
        return add_comment.execute(
            self.workspace_id, task_id, text, actor=actor or Actor.person(self.them)
        ).id

    def me_token(self) -> str:
        return token(MentionRef("person", self.me), "Me")

    def read(self, within: set[int] | None = None) -> MentionsPanel:
        return list_my_mentions.execute(self.workspace_id, self.me, within=within)

    def open_panel(self, until: int) -> None:
        mark_mentions_seen_for_person.execute(self.workspace_id, self.me, until)


@pytest.fixture
def mentions(db: None) -> Mentions:
    return Mentions()


def listed(panel: MentionsPanel) -> list[tuple[int, str, bool]]:
    return [(item.task_id, item.preview, item.new) for item in panel.items]


@pytest.mark.integration
@pytest.mark.django_db
class TestListMyMentions:
    def test_nothing_mentions_a_new_person(self, mentions: Mentions) -> None:
        assert mentions.read() == MentionsPanel(items=(), new_count=0, newest_id=0)

    def test_lists_mentions_of_the_person_by_others_on_every_board_newest_first(
        self, mentions: Mentions
    ) -> None:
        me = mentions.me_token()
        first = mentions.comment(mentions.second, f"{me} look")
        mentions.comment(mentions.first, f"{token(MentionRef('person', mentions.them))} not you")
        mentions.comment(mentions.first, f"{me} note to self", actor=Actor.person(mentions.me))
        second = mentions.comment(
            mentions.first, f"{me} from the agent", actor=Actor.agent(mentions.agent.pk)
        )

        panel = mentions.read()

        assert listed(panel) == [
            (mentions.first, "@Mia from the agent", True),
            (mentions.second, "@Mia look", True),
        ]
        assert [item.entry_id for item in panel.items] == [second, first]
        assert panel.new_count == 2
        assert panel.newest_id == second

    def test_an_item_names_its_task_and_author(self, mentions: Mentions) -> None:
        mentions.comment(mentions.second, f"{mentions.me_token()} hi")

        [item] = mentions.read().items

        assert (item.task_key, item.task_title, item.author.kind, item.author.id) == (
            mentions.keys[mentions.second],
            "Second",
            "person",
            mentions.them,
        )

    def test_a_mention_added_to_a_description_previews_the_description(
        self, mentions: Mentions
    ) -> None:
        me = mentions.me_token()
        created = mentions.task(mentions.ops.id, "Third", f"For **{me}**")
        update_task.execute(
            mentions.workspace_id,
            mentions.first,
            TaskEdit(description=f"Ask {me}"),
            actor=Actor.person(mentions.them),
        )

        assert listed(mentions.read()) == [
            (mentions.first, "Ask @Mia", True),
            (created, "For @Mia", True),
        ]

    def test_counts_no_mention_of_another_workspace(self, mentions: Mentions) -> None:
        elsewhere = TaskFactory.create()
        activity_gateway.record(
            elsewhere.pk,
            ActivityKind.COMMENT,
            Actor.person(mentions.them),
            text="Hi",
            payload={"mentions": [{"kind": "person", "id": mentions.me}]},
        )

        assert mentions.read() == MentionsPanel(items=(), new_count=0, newest_id=0)

    def test_lists_only_the_mentions_on_the_boards_within(self, mentions: Mentions) -> None:
        """K395.4: a page lists the boards the person opens."""
        mentions.comment(mentions.first, f"{mentions.me_token()} sales")
        ops = mentions.comment(mentions.second, f"{mentions.me_token()} ops")

        panel = mentions.read(within={mentions.ops.id})

        assert [item.entry_id for item in panel.items] == [ops]
        assert panel.new_count == 1

    def test_counts_only_the_new_mentions_on_the_boards_within(self, mentions: Mentions) -> None:
        # A full list of new ones: the count comes from its own query.
        for n in range(3):
            mentions.comment(mentions.first, f"{mentions.me_token()} sales {n}")
        for n in range(21):
            mentions.comment(mentions.second, f"{mentions.me_token()} ops {n}")

        assert mentions.read(within={mentions.ops.id}).new_count == 21

    def test_shows_the_newest_twenty(self, mentions: Mentions) -> None:
        ids = [mentions.comment(mentions.first, f"{mentions.me_token()} {n}") for n in range(21)]

        panel = mentions.read()

        assert [item.entry_id for item in panel.items] == ids[:0:-1]
        assert panel.new_count == 21

    def test_counts_the_new_ones_of_a_full_list_that_reaches_seen_ones(
        self, mentions: Mentions
    ) -> None:
        ids = [mentions.comment(mentions.first, f"{mentions.me_token()} {n}") for n in range(21)]
        mentions.open_panel(ids[5])

        panel = mentions.read()

        assert len(panel.items) == 20
        assert panel.new_count == 15


@pytest.mark.integration
@pytest.mark.django_db
class TestOpeningThePanel:
    def test_opening_the_panel_clears_the_count_and_keeps_the_items(
        self, mentions: Mentions
    ) -> None:
        first = mentions.comment(mentions.first, f"{mentions.me_token()} look")

        mentions.open_panel(first)

        panel = mentions.read()
        assert panel.new_count == 0
        assert listed(panel) == [(mentions.first, "@Mia look", False)]

    def test_a_new_mention_counts_again(self, mentions: Mentions) -> None:
        mentions.open_panel(mentions.comment(mentions.first, f"{mentions.me_token()} one"))

        mentions.comment(mentions.second, f"{mentions.me_token()} two")

        panel = mentions.read()
        assert panel.new_count == 1
        assert listed(panel) == [
            (mentions.second, "@Mia two", True),
            (mentions.first, "@Mia one", False),
        ]

    def test_a_mention_newer_than_what_the_panel_showed_stays_new(self, mentions: Mentions) -> None:
        shown = mentions.comment(mentions.first, f"{mentions.me_token()} one")
        mentions.comment(mentions.second, f"{mentions.me_token()} arrived meanwhile")

        mentions.open_panel(shown)

        assert mentions.read().new_count == 1

    def test_an_id_past_every_mention_moves_the_cursor_to_the_newest_one(
        self, mentions: Mentions
    ) -> None:
        newest = mentions.comment(mentions.first, f"{mentions.me_token()} one")

        mentions.open_panel(newest + 1000)
        mentions.comment(mentions.second, f"{mentions.me_token()} two")

        assert mentions.read().new_count == 1

    def test_opening_with_no_mention_moves_nothing(self, mentions: Mentions) -> None:
        mentions.open_panel(10**9)

        mentions.comment(mentions.first, f"{mentions.me_token()} one")

        assert mentions.read().new_count == 1

    def test_idempotent_mark_mentions_seen_for_person(self, mentions: Mentions) -> None:
        older = mentions.comment(mentions.first, f"{mentions.me_token()} one")
        newer = mentions.comment(mentions.second, f"{mentions.me_token()} two")

        mentions.open_panel(newer)
        mentions.open_panel(newer)
        mentions.open_panel(older)

        panel = mentions.read()
        assert panel.new_count == 0
        assert [item.new for item in panel.items] == [False, False]
