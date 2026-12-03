import pytest

from apps.tasks._activity_helpers import activity_count, timeline
from apps.tasks._mention_helpers import INVALID, cast, token
from apps.tasks.domain.edits import TaskEdit
from apps.tasks.domain.exceptions import InvalidMention, InvalidTaskTitle, TaskNotFound
from apps.tasks.factories import TaskFactory
from apps.tasks.gateways import task_gateway
from apps.tasks.models import Task
from apps.tasks.usecases import update_task
from apps.workspaces.factories import WorkspaceFactory, a_person


def _stored(task_id: int) -> tuple[str, str, int, int | None]:
    task = Task.objects.get(pk=task_id)
    return task.title, task.description, task.column_id, task.position


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTask:
    def test_saves_a_new_title_and_description(self) -> None:
        task = TaskFactory.create(title="Old", description="Old notes", position=0)
        workspace_id = task.column.board.workspace_id

        updated = update_task.execute(
            workspace_id,
            task.pk,
            TaskEdit(title=" Call  Acme ", description="Before noon\n"),
            actor=a_person(),
        )

        assert _stored(task.pk) == ("Call Acme", "Before noon", task.column_id, 0)
        assert (updated.pk, updated.title, updated.description) == (
            task.pk,
            "Call Acme",
            "Before noon",
        )

    def test_leaves_a_field_it_was_not_given(self) -> None:
        task = TaskFactory.create(title="Spec", description="Keep me")

        update_task.execute(
            task.column.board.workspace_id, task.pk, TaskEdit(title="Spec v2"), actor=a_person()
        )

        assert _stored(task.pk)[:2] == ("Spec v2", "Keep me")

    def test_an_empty_description_clears_it(self) -> None:
        task = TaskFactory.create(title="Spec", description="Drop me")

        update_task.execute(
            task.column.board.workspace_id, task.pk, TaskEdit(description=""), actor=a_person()
        )

        assert _stored(task.pk)[:2] == ("Spec", "")

    def test_replay_ends_in_the_same_state(self) -> None:
        task = TaskFactory.create(title="Old", description="", position=0)
        workspace_id = task.column.board.workspace_id
        edit = TaskEdit(title="New", description="Notes")

        first = update_task.execute(workspace_id, task.pk, edit, actor=a_person())
        second = update_task.execute(workspace_id, task.pk, edit, actor=a_person())

        assert _stored(task.pk) == ("New", "Notes", task.column_id, 0)
        assert (first.title, first.description) == (second.title, second.description)
        assert Task.objects.count() == 1

    def test_rejects_a_blank_title_and_keeps_the_task(self) -> None:
        task = TaskFactory.create(title="Spec", description="Notes")

        with pytest.raises(InvalidTaskTitle, match=r"^Task title is required\.$"):
            update_task.execute(
                task.column.board.workspace_id,
                task.pk,
                TaskEdit(title="  ", description="Changed"),
                actor=a_person(),
            )

        assert _stored(task.pk)[:2] == ("Spec", "Notes")

    def test_hides_a_task_of_another_workspace_like_a_missing_one(self) -> None:
        task = TaskFactory.create(title="Spec")
        other_workspace_id = WorkspaceFactory.create().id

        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            update_task.execute(other_workspace_id, task.pk, TaskEdit(title="X"), actor=a_person())
        with pytest.raises(TaskNotFound, match=r"^Task not found\.$"):
            update_task.execute(
                task.column.board.workspace_id, task.pk + 1, TaskEdit(title="X"), actor=a_person()
            )

        assert _stored(task.pk)[0] == "Spec"


@pytest.mark.integration
@pytest.mark.django_db
class TestUpdateTaskActivity:
    def test_records_the_fields_that_changed_and_the_new_title(self) -> None:
        task = TaskFactory.create(title="Old", description="Notes")
        editor = a_person()

        update_task.execute(
            task.column.board.workspace_id,
            task.pk,
            TaskEdit(title="New", description="Notes"),
            actor=editor,
        )

        assert timeline(task.pk) == [("edited", editor, "", {"fields": ["title"], "title": "New"})]

    def test_a_description_edit_names_no_title(self) -> None:
        task = TaskFactory.create(title="Spec", description="")
        editor = a_person()

        update_task.execute(
            task.column.board.workspace_id, task.pk, TaskEdit(description="More"), actor=editor
        )

        assert timeline(task.pk) == [("edited", editor, "", {"fields": ["description"]})]

    def test_replay_records_one_entry(self) -> None:
        task = TaskFactory.create(title="Old")

        for _ in range(2):
            update_task.execute(
                task.column.board.workspace_id, task.pk, TaskEdit(title="New"), actor=a_person()
            )

        assert len(timeline(task.pk)) == 1

    def test_a_failure_after_the_entry_rolls_it_back(self, monkeypatch: pytest.MonkeyPatch) -> None:
        task = TaskFactory.create(title="Old")

        def fail(*_: object) -> None:
            raise RuntimeError("database went away")

        monkeypatch.setattr(task_gateway, "get_task", fail)
        with pytest.raises(RuntimeError):
            update_task.execute(
                task.column.board.workspace_id, task.pk, TaskEdit(title="New"), actor=a_person()
            )

        assert (_stored(task.pk)[0], activity_count()) == ("Old", 0)


def _describe(task: Task, description: str) -> None:
    update_task.execute(
        task.column.board.workspace_id, task.pk, TaskEdit(description=description), actor=a_person()
    )


@pytest.mark.integration
@pytest.mark.django_db
class TestMentions:
    def test_records_the_mentions_the_description_adds(self) -> None:
        task = TaskFactory.create()
        who = cast(task.column.board)
        _describe(task, f"{token(who.agent)} builds it")

        _describe(task, f"{token(who.agent)} builds it, {token(who.member)} reviews")

        payloads = [entry[3] for entry in timeline(task.pk)]
        assert payloads == [
            {"fields": ["description"], "mentions_added": [who.agent_json()]},
            {"fields": ["description"], "mentions_added": [who.member_json()]},
        ]

    @pytest.mark.parametrize("name", INVALID)
    def test_refuses_a_new_mention_of_someone_it_cannot_name(self, name: str) -> None:
        task = TaskFactory.create(description="Before")
        ref = cast(task.column.board).invalid(name)

        with pytest.raises(InvalidMention, match=rf"^Cannot mention {ref.kind}:{ref.id}: "):
            _describe(task, f"Now {token(ref)}")

        assert (_stored(task.pk)[1], activity_count()) == ("Before", 0)

    def test_an_old_mention_of_an_agent_archived_since_does_not_block_the_save(self) -> None:
        task = TaskFactory.create()
        who = cast(task.column.board)
        task.description = f"{token(who.archived_agent)} did it"
        task.save()

        _describe(task, f"{token(who.archived_agent)} did it, long ago")

        assert _stored(task.pk)[1] == f"{token(who.archived_agent)} did it, long ago"
        assert timeline(task.pk)[0][3] == {"fields": ["description"]}

    def test_an_old_mention_of_someone_without_access_does_not_block_the_save(self) -> None:
        # K412: only new mentions are checked; one written before the board
        # turned private stays.
        task = TaskFactory.create()
        who = cast(task.column.board)
        task.description = f"{token(who.no_access)} wrote it"
        task.save()

        _describe(task, f"{token(who.no_access)} wrote it, long ago")

        assert _stored(task.pk)[1] == f"{token(who.no_access)} wrote it, long ago"
        assert timeline(task.pk)[0][3] == {"fields": ["description"]}

    def test_idempotent_update_task_same_description_no_new_mention(self) -> None:
        task = TaskFactory.create()
        who = cast(task.column.board)

        for _ in range(2):
            _describe(task, f"{token(who.agent)} builds it")

        assert [entry[3] for entry in timeline(task.pk)] == [
            {"fields": ["description"], "mentions_added": [who.agent_json()]}
        ]

    def test_editing_without_new_mention_does_not_renotify(self) -> None:
        task = TaskFactory.create()
        who = cast(task.column.board)
        _describe(task, f"{token(who.agent)} builds it")

        _describe(task, f"{token(who.agent, 'Renamed')} builds it today")

        assert timeline(task.pk)[1][3] == {"fields": ["description"]}

    def test_a_title_edit_reads_no_mention(self) -> None:
        task = TaskFactory.create(title="Old")

        update_task.execute(
            task.column.board.workspace_id,
            task.pk,
            TaskEdit(title="@[x](agent:2000000000)"),
            actor=a_person(),
        )

        assert timeline(task.pk)[0][3] == {"fields": ["title"], "title": "@[x](agent:2000000000)"}
