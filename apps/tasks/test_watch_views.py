"""The board's public version URL (K284): no sign-in, the version only."""

from collections.abc import Iterator

import pytest
from django.core.cache import caches
from django.test import Client, override_settings
from django.urls import reverse
from pytest_django import DjangoAssertNumQueries

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards._archive_helpers import archive_board
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board, get_watch_key, list_columns
from apps.tasks.domain.entities import TaskData
from apps.tasks.usecases import (
    add_comment,
    answer_approval,
    create_task,
    get_board_version,
    request_approval,
)
from apps.workspaces.factories import WorkspaceFactory, a_person


@pytest.fixture(autouse=True)
def fresh_rate_limits() -> Iterator[None]:
    caches["ratelimit"].clear()
    yield
    caches["ratelimit"].clear()


class Watched:
    def __init__(self) -> None:
        self.workspace_id = WorkspaceFactory.create().id
        self.id = create_board.execute(self.workspace_id, BoardData(name="Sales")).id
        self.key = get_watch_key.execute(self.workspace_id, self.id)

    def url(self, key: str | None = None) -> str:
        return reverse("tasks:watch_version", args=[self.id, self.key if key is None else key])


@pytest.fixture
def board(db: None) -> Watched:
    return Watched()


@pytest.mark.integration
class TestWatchVersionView:
    def test_the_path_is_the_one_documented(self, board: Watched) -> None:
        assert board.url() == f"/b/{board.id}/version/{board.key}"

    def test_answers_anyone_with_the_version_only(self, board: Watched) -> None:
        response = Client().get(board.url())

        assert response.status_code == 200
        expected = get_board_version.execute(board.workspace_id, board.id)
        assert response.json() == {
            "version": expected.version,
            "attention_version": expected.attention_version,
        }
        assert "no-store" in response["Cache-Control"]

    def test_an_answered_approval_moves_the_version(self, board: Watched) -> None:
        agent = AgentFactory.create(board_id=board.id)
        column = list_columns.execute(board.workspace_id, board.id)[0].id
        task = create_task.execute(
            board.workspace_id, column, TaskData(title="Ship"), actor=a_person()
        )
        asked = request_approval.execute(
            Actor.agent(agent.id), board.workspace_id, task.id, "Ship it?", None, "ask-1"
        )
        before = Client().get(board.url()).json()

        answer_approval.execute(a_person(), board.workspace_id, asked.pk, True, None)

        after = Client().get(board.url()).json()
        assert after["version"] != before["version"]
        assert after["attention_version"] != before["attention_version"]

    def test_an_agents_comment_moves_the_version_only(self, board: Watched) -> None:
        agent = AgentFactory.create(board_id=board.id)
        column = list_columns.execute(board.workspace_id, board.id)[0].id
        task = create_task.execute(
            board.workspace_id, column, TaskData(title="Ship"), actor=a_person()
        )
        before = Client().get(board.url()).json()

        add_comment.execute(board.workspace_id, task.id, "On it", actor=Actor.agent(agent.id))

        after = Client().get(board.url()).json()
        assert after["version"] != before["version"]
        assert after["attention_version"] == before["attention_version"]

    def test_a_wrong_key_and_an_archived_board_are_the_same_404(self, board: Watched) -> None:
        wrong = Client().get(board.url("not-the-key"))
        archive_board(board.id)
        archived = Client().get(board.url())

        assert (wrong.status_code, archived.status_code) == (404, 404)
        assert wrong.content == archived.content
        assert wrong["Content-Type"] == archived["Content-Type"]
        assert "no-store" in wrong["Cache-Control"]

    def test_the_seventh_call_in_a_minute_is_429_with_retry_after(self, board: Watched) -> None:
        client = Client()
        for _ in range(6):
            assert client.get(board.url()).status_code == 200

        response = client.get(board.url())

        assert response.status_code == 429
        assert 1 <= int(response["Retry-After"]) <= 60
        assert "no-store" in response["Cache-Control"]

    def test_wrong_keys_count_toward_the_boards_limit(self, board: Watched) -> None:
        # K284.2 (Review): counted per connection and board, not per key, so
        # trying keys does not get a fresh counter on every guess.
        client = Client()
        for guess in range(6):
            assert client.get(board.url(f"guess-{guess}")).status_code == 404

        assert client.get(board.url()).status_code == 429

    @override_settings(CLIENT_IP_HEADER="HTTP_X_REAL_IP")
    def test_counts_per_client_ip_from_the_proxy_header(self, board: Watched) -> None:
        client = Client()
        for _ in range(6):
            client.get(board.url(), HTTP_X_REAL_IP="203.0.113.7")

        assert client.get(board.url(), HTTP_X_REAL_IP="203.0.113.7").status_code == 429
        assert client.get(board.url(), HTTP_X_REAL_IP="203.0.113.8").status_code == 200

    def test_only_get(self, board: Watched) -> None:
        assert Client().post(board.url()).status_code == 405

    def test_reads_the_database_a_few_times(
        self, board: Watched, django_assert_max_num_queries: DjangoAssertNumQueries
    ) -> None:
        with django_assert_max_num_queries(7):
            assert Client().get(board.url()).status_code == 200
