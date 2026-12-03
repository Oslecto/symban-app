import pytest

from apps.boards.domain.setup_banner import (
    FirstWrite,
    SetupBanner,
    SetupStage,
    resume_step,
    setup_banner,
    with_setup_news,
)

FIRST = FirstWrite(activity_id=40, task_id=7, board_id=3, key="M-1")


@pytest.mark.unit
class TestSetupBanner:
    def test_without_a_connection_asks_to_connect(self) -> None:
        assert setup_banner(None, connected=False, since=None) == SetupBanner(SetupStage.CONNECT)

    def test_connected_asks_to_send_the_message(self) -> None:
        assert setup_banner(None, connected=True, since=12) == SetupBanner(SetupStage.TALK)

    def test_a_workspace_where_an_agent_wrote_shows_nothing(self) -> None:
        assert setup_banner(FIRST, connected=True, since=None) is None

    def test_a_first_write_the_page_has_seen_shows_nothing(self) -> None:
        assert setup_banner(FIRST, connected=True, since=40) is None

    def test_a_first_write_after_what_the_page_saw_is_the_done_note(self) -> None:
        assert setup_banner(FIRST, connected=True, since=39) == SetupBanner(
            SetupStage.DONE, first_card=FIRST
        )


@pytest.mark.unit
class TestWithSetupNews:
    def test_the_done_note_is_read_out_after_the_boards_own_news(self) -> None:
        done = SetupBanner(SetupStage.DONE, first_card=FIRST)

        assert with_setup_news("Agent created M-1 “First” in To do.", done) == (
            "Agent created M-1 “First” in To do. Your AI wrote its first card: M-1."
        )

    def test_alone_when_the_board_has_no_other_news(self) -> None:
        done = SetupBanner(SetupStage.DONE, first_card=FIRST)

        assert with_setup_news("", done) == "Your AI wrote its first card: M-1."

    @pytest.mark.parametrize("banner", [None, SetupBanner(SetupStage.TALK)])
    def test_a_call_to_finish_setting_up_adds_nothing(self, banner: SetupBanner | None) -> None:
        assert with_setup_news("Ana moved M-2.", banner) == "Ana moved M-2."


@pytest.mark.unit
class TestResumeStep:
    def test_connect_resumes_on_the_app_already_picked(self) -> None:
        assert resume_step(SetupStage.CONNECT, "claude") == "connect"

    def test_connect_without_an_app_starts_on_picking_one(self) -> None:
        assert resume_step(SetupStage.CONNECT, None) == "app"

    @pytest.mark.parametrize("app", ["claude", None])
    def test_connected_resumes_on_the_message(self, app: str | None) -> None:
        assert resume_step(SetupStage.TALK, app) == "talk"
