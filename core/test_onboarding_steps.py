"""K320: `onboarding_step_viewed` from the onboarding assistant's pages.
Analytics on with a key, the send job never runs here: the row in the
outbox is what the page produced."""

from typing import Any

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.analytics.models import OutboxEvent
from apps.boards.domain.entities import BoardData
from apps.boards.usecases import create_board
from apps.workspaces.factories import MembershipFactory, WorkspaceFactory


@pytest.fixture(autouse=True)
def _analytics_on(db: None, settings: Any) -> None:
    """Any: pytest-django's settings wrapper is untyped."""
    settings.AMPLITUDE_API_KEY = "amp_test_key_k320"  # pragma: allowlist secret


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(workspace=WorkspaceFactory.create()).user


@pytest.fixture
def signed_in(client: Client, person: User) -> Client:
    client.force_login(person)
    return client


def recorded() -> list[tuple[str, str | None, dict[str, Any]]]:
    """(event_type, user_id, event_properties) of each stored event. Any:
    the stored Amplitude payload, JSON."""
    return [
        (row.payload["event_type"], row.payload.get("user_id"), row.payload["event_properties"])
        for row in OutboxEvent.objects.order_by("pk")
    ]


def step_event(person: User, **properties: Any) -> tuple[str, str, dict[str, Any]]:
    workspace_id = person.membership.workspace_id
    return (
        "onboarding_step_viewed",
        str(person.pk),
        {**properties, "workspace_id": workspace_id},
    )


@pytest.mark.integration
class TestTracksOnboardingStep:
    @pytest.mark.parametrize(
        ("path", "step", "app"),
        [
            ("/boards/welcome/", "app", None),
            ("/boards/welcome/?app=chatgpt", "app", "chatgpt"),
            ("/boards/welcome/connect/?app=claude", "connect", "claude"),
            ("/boards/welcome/talk/?app=grok", "talk", "grok"),
            ("/boards/welcome/talk/", "talk", None),
            ("/boards/welcome/board/", "board_manual", None),
        ],
    )
    def test_opening_a_step_records_it_under_the_person(
        self, signed_in: Client, person: User, path: str, step: str, app: str | None
    ) -> None:
        response = signed_in.get(path)

        assert response.status_code == 200
        properties = {"step": step, "source": "wizard"} | ({"app": app} if app else {})
        assert recorded() == [step_event(person, **properties)]

    def test_the_end_of_the_ai_path_is_the_ready_step(
        self, signed_in: Client, person: User
    ) -> None:
        board = create_board.execute(person.membership.workspace_id, BoardData(name="Sales"))

        response = signed_in.get(f"/boards/welcome/ready/?board={board.pk}")

        assert response.status_code == 200
        assert recorded() == [step_event(person, step="ready", source="wizard")]

    def test_the_banner_link_names_the_banner_as_the_source(
        self, signed_in: Client, person: User
    ) -> None:
        signed_in.get("/boards/welcome/connect/?app=claude&from=banner")

        assert recorded() == [step_event(person, step="connect", source="banner", app="claude")]

    def test_an_app_that_is_not_ours_is_left_out(self, signed_in: Client, person: User) -> None:
        signed_in.get("/boards/welcome/talk/?app=me@example.com")

        assert recorded() == [step_event(person, step="talk", source="wizard")]

    @pytest.mark.parametrize(
        "path", ["/boards/welcome/connect/?app=claude", "/boards/welcome/talk/?app=claude"]
    )
    def test_the_pages_own_htmx_check_records_nothing(self, signed_in: Client, path: str) -> None:
        signed_in.get(path, headers={"HX-Request": "true"})

        assert recorded() == []

    def test_a_redirect_records_nothing(self, signed_in: Client) -> None:
        response = signed_in.get("/boards/welcome/connect/")

        assert response.status_code == 302
        assert recorded() == []

    def test_a_page_that_is_not_found_records_nothing(self, signed_in: Client) -> None:
        assert signed_in.get("/boards/welcome/ready/").status_code == 404
        assert recorded() == []

    def test_a_refused_form_records_nothing(self, signed_in: Client) -> None:
        response = signed_in.post("/boards/welcome/board/", {"name": "Sales", "area": "nope"})

        assert response.status_code == 422
        assert recorded() == []
