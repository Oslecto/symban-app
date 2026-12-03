from io import StringIO

import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings

from apps.agents.usecases import authenticate_token


@pytest.mark.integration
@pytest.mark.django_db
class TestSeedDemoCommand:
    @override_settings(DEBUG=False)
    def test_refuses_to_run_without_debug(self) -> None:
        with pytest.raises(CommandError, match="DEBUG=True"):
            call_command("seed_demo")

    @override_settings(DEBUG=True)
    def test_prints_the_login_board_and_a_working_token(self) -> None:
        out = StringIO()

        call_command("seed_demo", stdout=out)

        lines = out.getvalue().splitlines()
        assert lines[0] == "Sign in at /login/ with demo@example.com / kanban-demo"
        assert lines[1].startswith("Board: /b/") and lines[1].endswith("/")
        assert lines[2] == "Agent: Demo agent"
        token = lines[3].removeprefix("MCP token (shown once, reissued on every run): ")
        authenticate_token.execute(token)
