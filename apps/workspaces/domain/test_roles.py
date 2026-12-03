from datetime import UTC, datetime

import pytest

from apps.agents.domain.actors import Actor
from apps.workspaces.domain.entities import Member, Person, Role
from apps.workspaces.domain.exceptions import LastOwner, NotAnOwner
from apps.workspaces.domain.roles import Roster, check_can_manage, check_keeps_an_owner

JOINED = datetime(2026, 11, 9, tzinfo=UTC)


def _member(person_id: int, role: Role) -> Member:
    person = Person(id=person_id, display_name=f"P{person_id}", initials="P", color="#000")
    return Member(person=person, email=f"p{person_id}@example.com", role=role, joined_at=JOINED)


@pytest.mark.unit
class TestRole:
    def test_labels_read_as_the_ui_shows_them(self) -> None:
        assert [role.label for role in Role] == ["Owner", "Member"]

    def test_reads_with_its_article(self) -> None:
        assert [role.with_article for role in Role] == ["an owner", "a member"]

    def test_values_are_what_the_database_stores(self) -> None:
        assert [role.value for role in Role] == ["owner", "member"]


@pytest.mark.unit
class TestCheckCanManage:
    def test_lets_an_owner_through(self) -> None:
        check_can_manage(Actor.person(1), frozenset({1, 2}))

    def test_refuses_a_person_who_is_not_an_owner(self) -> None:
        with pytest.raises(NotAnOwner):
            check_can_manage(Actor.person(3), frozenset({1, 2}))

    def test_refuses_an_agent_even_with_an_owner_s_id(self) -> None:
        with pytest.raises(NotAnOwner):
            check_can_manage(Actor.agent(1), frozenset({1, 2}))


@pytest.mark.unit
class TestCheckKeepsAnOwner:
    def test_lets_an_owner_step_down_when_another_owner_stays(self) -> None:
        check_keeps_an_owner(frozenset({1, 2}), 1, Role.MEMBER)

    def test_refuses_to_demote_the_last_owner(self) -> None:
        with pytest.raises(LastOwner):
            check_keeps_an_owner(frozenset({1}), 1, Role.MEMBER)

    def test_refuses_to_remove_the_last_owner(self) -> None:
        with pytest.raises(LastOwner):
            check_keeps_an_owner(frozenset({1}), 1, None)

    def test_lets_a_member_be_removed_or_promoted(self) -> None:
        check_keeps_an_owner(frozenset({1}), 2, None)
        check_keeps_an_owner(frozenset({1}), 2, Role.OWNER)

    def test_lets_the_last_owner_keep_the_role(self) -> None:
        check_keeps_an_owner(frozenset({1}), 1, Role.OWNER)


@pytest.mark.unit
class TestRoster:
    def test_names_the_owners_in_list_order(self) -> None:
        roster = Roster((_member(2, Role.OWNER), _member(1, Role.MEMBER), _member(3, Role.OWNER)))

        assert [m.person.id for m in roster.owners] == [2, 3]

    def test_knows_the_sole_owner(self) -> None:
        roster = Roster((_member(1, Role.MEMBER), _member(2, Role.OWNER)))

        assert roster.sole_owner_id == 2

    def test_has_no_sole_owner_when_there_are_two(self) -> None:
        roster = Roster((_member(1, Role.OWNER), _member(2, Role.OWNER)))

        assert roster.sole_owner_id is None

    def test_says_whether_a_person_manages_it(self) -> None:
        roster = Roster((_member(1, Role.OWNER), _member(2, Role.MEMBER)))

        assert (roster.is_owner(1), roster.is_owner(2), roster.is_owner(9)) == (True, False, False)
