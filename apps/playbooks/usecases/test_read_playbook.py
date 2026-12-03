import pytest

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import a_workspace_with_a_board
from apps.playbooks.domain.diff import DiffHunk, LineChanges, LineKind
from apps.playbooks.domain.exceptions import RevisionNotFound
from apps.playbooks.usecases import (
    get_playbook,
    get_playbook_change,
    list_playbook_revisions,
    revert_playbook,
    update_playbook,
)
from apps.workspaces.factories import UserFactory


def _person() -> Actor:
    return Actor.person(UserFactory.create().pk)


def _with_versions(*texts: str) -> int:
    workspace = a_workspace_with_a_board()
    for text in texts:
        update_playbook.execute(workspace.pk, text, actor=_person())
    return workspace.pk


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybook:
    def test_an_empty_playbook_has_no_version(self) -> None:
        assert get_playbook.execute(_with_versions()) is None

    def test_the_current_version_with_its_author(self) -> None:
        workspace_id = _with_versions("v1")
        agent = AgentFactory.create(workspace_id=workspace_id, name="Kanban CEO")
        update_playbook.execute(workspace_id, "v2", actor=Actor.agent(agent.pk))

        current = get_playbook.execute(workspace_id)

        assert current is not None
        assert (current.version, current.content, current.author.name) == (2, "v2", "Kanban CEO")

    def test_an_older_version_by_number(self) -> None:
        workspace_id = _with_versions("v1", "v2")

        older = get_playbook.execute(workspace_id, version=1)

        assert older is not None
        assert (older.version, older.content) == (1, "v1")

    def test_a_version_that_does_not_exist_names_the_latest(self) -> None:
        workspace_id = _with_versions("v1", "v2")

        with pytest.raises(RevisionNotFound, match=r"^Version 3 does not exist \(latest is 2\)\.$"):
            get_playbook.execute(workspace_id, version=3)

    def test_never_reads_another_workspace_playbook(self) -> None:
        _with_versions("their rules")
        mine = _with_versions()

        assert get_playbook.execute(mine) is None
        with pytest.raises(RevisionNotFound):
            get_playbook.execute(mine, version=1)


@pytest.mark.integration
@pytest.mark.django_db
class TestListPlaybookRevisions:
    def test_newest_first_with_lines_added_and_removed(self) -> None:
        workspace_id = _with_versions("a", "a\nb", "a\nB\nc")
        revert_playbook.execute(workspace_id, 1, actor=_person())

        summaries = list_playbook_revisions.execute(workspace_id)

        assert [(s.version, s.reverted_from_version, s.length, s.changes) for s in summaries] == [
            (4, 1, 1, LineChanges(0, 2)),
            (3, None, 5, LineChanges(2, 1)),
            (2, None, 3, LineChanges(1, 0)),
            (1, None, 1, LineChanges(1, 0)),
        ]

    def test_pages_with_limit_and_before_version(self) -> None:
        workspace_id = _with_versions("a", "a\nb", "a\nb\nc", "a\nb\nc\nd")

        first = list_playbook_revisions.execute(workspace_id, limit=2)
        second = list_playbook_revisions.execute(workspace_id, limit=2, before_version=3)

        assert [(s.version, s.changes.added) for s in first] == [(4, 1), (3, 1)]
        assert [(s.version, s.changes.added) for s in second] == [(2, 1), (1, 1)]

    def test_never_lists_more_than_50(self) -> None:
        workspace_id = _with_versions(*(f"v{n}" for n in range(52)))

        assert len(list_playbook_revisions.execute(workspace_id, limit=100)) == 50

    def test_never_lists_another_workspace_history(self) -> None:
        _with_versions("their rules")

        assert list_playbook_revisions.execute(_with_versions()) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestGetPlaybookChange:
    def test_diffs_a_version_against_the_one_before(self) -> None:
        workspace_id = _with_versions("a\nb", "a\nB", "a\nB\nc")

        change = get_playbook_change.execute(workspace_id, 2)

        assert (change.revision.version, change.current_version, change.is_current) == (2, 3, False)
        assert change.hunks == (
            DiffHunk(LineKind.SAME, ("a",)),
            DiffHunk(LineKind.REMOVED, ("b",)),
            DiffHunk(LineKind.ADDED, ("B",)),
        )

    def test_the_first_version_is_all_added(self) -> None:
        workspace_id = _with_versions("a\nb")

        change = get_playbook_change.execute(workspace_id, 1)

        assert change.hunks == (DiffHunk(LineKind.ADDED, ("a", "b")),)
        assert change.is_current is True

    def test_a_missing_or_foreign_version_is_not_found(self) -> None:
        _with_versions("their rules")
        mine = _with_versions("mine")

        with pytest.raises(RevisionNotFound, match=r"^Version 2 does not exist \(latest is 1\)\.$"):
            get_playbook_change.execute(mine, 2)
