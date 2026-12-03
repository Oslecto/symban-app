from uuid import UUID

import pytest

from apps.tasks.domain.activity import Payload
from apps.tasks.domain.cards import agent_assignee, person_assignee
from apps.tasks.domain.exceptions import InvalidMention
from apps.tasks.domain.mentions import (
    Mentionable,
    autocomplete_json,
    mention_chips,
    mentioned,
    mentioned_markdown,
    mentions_json,
    mentions_of,
    named_mentions,
    new_mentions,
    payload_mentions,
)
from apps.tasks.domain.statuses import AgentStatus
from apps.workspaces.domain.entities import Person
from core.rich_text import MentionChip, MentionRef

pytestmark = pytest.mark.unit

DEV = MentionRef("agent", 2)
ANA = MentionRef("person", 3)


class TestMentioned:
    def test_every_mention_of_every_text_once(self) -> None:
        texts = ["@[Dev](agent:2) and @[Ana](person:3)", "again @[Dev](agent:2)", ""]

        assert mentioned(texts) == {DEV, ANA}

    def test_code_is_not_a_mention(self) -> None:
        assert mentioned(["`@[Dev](agent:2)`"]) == frozenset()


class TestMentionsOf:
    def test_tells_whether_any_ref_is_of_that_kind(self) -> None:
        assert mentions_of({DEV}, "agent") is True
        assert mentions_of({DEV}, "person") is False
        assert mentions_of(set(), "agent") is False


class TestMentionChips:
    def test_only_the_wanted_candidates_with_their_current_state(self) -> None:
        candidates = [
            Mentionable(DEV, "Dev", color="blue", archived=True),
            Mentionable(ANA, "Ana Lima"),
            Mentionable(MentionRef("agent", 9), "Not mentioned", color="pink"),
        ]

        chips = mention_chips(frozenset({DEV, ANA}), candidates, reader=None)

        assert chips == {
            DEV: MentionChip("Dev", color="blue", archived=True),
            ANA: MentionChip("Ana Lima"),
        }

    def test_an_image_becomes_the_chips_image_url(self) -> None:
        # K219.4: the mini avatar shows the person's or the agent's image.
        photo = UUID("00000000-0000-4000-8000-000000000003")

        chips = mention_chips(frozenset({ANA}), [Mentionable(ANA, "Ana", image_id=photo)], None)

        assert chips == {ANA: MentionChip("Ana", image_url=f"/avatars/{photo}.webp")}

    def test_the_reader_is_marked(self) -> None:
        chips = mention_chips(frozenset({ANA}), [Mentionable(ANA, "Ana")], reader=ANA)

        assert chips == {ANA: MentionChip("Ana", me=True)}

    def test_a_person_and_an_agent_with_the_same_id_are_different_refs(self) -> None:
        agent_3 = MentionRef("agent", 3)

        chips = mention_chips(frozenset({ANA}), [Mentionable(agent_3, "Bot")], reader=agent_3)

        assert chips == {}


class TestNewMentions:
    def test_every_mention_of_a_new_text_in_order(self) -> None:
        assert new_mentions("", "@[Ana](person:3) @[Dev](agent:2) @[Ana](person:3)") == (
            ANA,
            DEV,
        )

    def test_only_the_ones_the_old_text_did_not_have(self) -> None:
        before = "@[Dev](agent:2) does it"
        after = "@[Dev](agent:2) does it, @[Ana](person:3) reviews"

        assert new_mentions(before, after) == (ANA,)

    def test_the_same_mentions_are_nothing_new(self) -> None:
        text = "@[Dev](agent:2) and @[Ana](person:3)"

        assert new_mentions(text, text) == ()


class TestMentionsJson:
    def test_kind_and_id_of_each_in_order(self) -> None:
        assert mentions_json((ANA, DEV)) == [
            {"kind": "person", "id": 3},
            {"kind": "agent", "id": 2},
        ]


class TestPayloadMentions:
    def test_a_comment_mentions_and_a_description_mentions_added(self) -> None:
        assert payload_mentions({"mentions": [{"kind": "agent", "id": 2}]}) == (DEV,)
        assert payload_mentions({"mentions_added": [{"kind": "person", "id": 3}]}) == (ANA,)

    def test_an_entry_without_mentions_has_none(self) -> None:
        assert payload_mentions({"fields": ["title"]}) == ()


class TestNamedMentions:
    def test_each_mention_gets_its_current_name_or_none(self) -> None:
        payload: Payload = {
            "fields": ["description"],
            "mentions_added": [{"kind": "agent", "id": 2}, {"kind": "person", "id": 3}],
        }

        named = named_mentions(payload, {DEV: MentionChip("Dev")})

        assert named == {
            "fields": ["description"],
            "mentions_added": [
                {"kind": "agent", "id": 2, "name": "Dev"},
                {"kind": "person", "id": 3, "name": None},
            ],
        }
        assert payload["mentions_added"][0] == {"kind": "agent", "id": 2}

    def test_a_payload_without_mentions_is_kept_as_is(self) -> None:
        payload = {"fields": ["title"]}

        assert named_mentions(payload, {DEV: MentionChip("Dev")}) is payload


class TestMentionedMarkdown:
    def test_one_mention_token_per_ref_that_parses_back_to_them(self) -> None:
        source = mentioned_markdown((ANA, DEV))

        assert source == "@[Former member](person:3) @[Deleted agent](agent:2)"
        assert mentioned((source,)) == {ANA, DEV}

    def test_no_refs_no_markdown(self) -> None:
        assert mentioned_markdown(()) == ""


class TestInvalidMention:
    def test_names_the_ref_and_the_format(self) -> None:
        assert str(InvalidMention(DEV)) == (
            "Cannot mention agent:2: mention a person who opens this task's board or an"
            " active agent of it, as @[Name](person:ID) or @[Name](agent:ID)."
        )


class TestAutocompleteJson:
    def test_each_candidate_by_ref_name_kind_and_color(self) -> None:
        ana = person_assignee(Person(3, "Ana Lima", "AL", ""))
        dev = agent_assignee(2, "Dev", "blue", AgentStatus.WORKING)

        assert autocomplete_json([ana, dev]) == [
            {"ref": "person:3", "name": "Ana Lima", "kind": "person", "color": ""},
            {"ref": "agent:2", "name": "Dev", "kind": "agent", "color": "blue"},
        ]
