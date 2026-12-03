import pytest

from apps.tasks.domain.exceptions import InvalidAgentStatus
from apps.tasks.domain.statuses import (
    AgentStatus,
    StatusVia,
    ViaKind,
    parse_agent_status,
    status_via,
)


@pytest.mark.unit
class TestParseAgentStatus:
    @pytest.mark.parametrize("raw", ["none", "working", "stopped", "error"])
    def test_accepts_each_status(self, raw: str) -> None:
        assert parse_agent_status(raw) == AgentStatus(raw)

    @pytest.mark.parametrize("raw", ["waiting", "Working", "", "done"])
    def test_rejects_anything_else_naming_the_allowed_values(self, raw: str) -> None:
        with pytest.raises(
            InvalidAgentStatus,
            match=r"^Agent status must be one of: none, working, stopped, error\.$",
        ):
            parse_agent_status(raw)


@pytest.mark.unit
class TestStatusVia:
    """K240: who an agent's status came through, as the board names it."""

    def test_an_oauth_connection_names_the_person_who_approved_it(self) -> None:
        assert status_via("oauth", "Claude", "Ana Souza") == StatusVia(ViaKind.PERSON, "Ana Souza")

    def test_a_static_token_names_its_label(self) -> None:
        assert status_via("static", "Claude desktop", "Ana Souza") == StatusVia(
            ViaKind.TOKEN, "Claude desktop"
        )

    def test_a_static_token_without_a_label_keeps_it_blank(self) -> None:
        assert status_via("static", "", None) == StatusVia(ViaKind.TOKEN, "")

    def test_a_connection_whose_person_is_gone_names_nobody(self) -> None:
        assert status_via("oauth", "Claude", None) is None

    @pytest.mark.parametrize(
        ("via", "label"),
        [
            (StatusVia(ViaKind.PERSON, "Ana Souza"), "via Ana Souza"),
            (StatusVia(ViaKind.TOKEN, "Claude desktop"), "via token Claude desktop"),
            (StatusVia(ViaKind.TOKEN, ""), "via workspace token"),
        ],
    )
    def test_reads_as_the_line_the_board_shows(self, via: StatusVia, label: str) -> None:
        # K240.2 (approval #221, decisions 1 and 3).
        assert via.label == label
