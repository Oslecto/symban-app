"""The MCP parity gate (ADR-001, #28): CI fails when a person can do
something in the UI that an agent cannot do through MCP.

A use case a person reaches from the UI carries `@user_action(...)`
(core/user_action.py), naming the MCP tools that cover it. This module
checks those marks against the tool registry and the views. The table
people read is docs/mcp-parity.md.

The gate checks that each named tool is registered, not that it really
covers the use case: whether `@user_action("get_board")` is the right
name is decided in review, against docs/mcp-parity.md.
"""

import ast
import importlib
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from apps.mcp.tools.registry import TOOLS
from core.user_action import UserAction, user_action_of

ROOT = Path(__file__).resolve().parents[2]
# apps.<app>.usecases.<module>, or the bare package when no module follows.
USE_CASE_MODULE = re.compile(r"apps\.\w+\.usecases(\.\w+)?")

# ADR-001, "Exceptions". These use cases have no MCP tool, so a bot cannot
# mint credentials (creating the agent itself is not: K31.4, approval #6,
# `create_agent` emits no token). Workspace MCP tokens (K31.1) are issued,
# listed, rotated and revoked by people only. The webhook settings
# are UI-only so an agent cannot redirect its own deliveries or rotate its
# own signing secret. The workspace webhook settings (K31.6) follow the same
# rule for the manager's channel. OAuth connections (K107) are workspace
# credentials approved on a UI-only consent screen, and admitting a client
# registration is the OAuth protocol itself. Password reset (K117) is for a
# person with no session, and an agent has no password; a tool would let an
# agent send reset emails to people. Renaming yourself (K156) is the
# signed-in person's account, and an agent must not rename a person.
# Changing your own password (K156.2) is that same account: an agent has no
# password and must not set one on a person. Your own photo (K219.3) is the
# same account as the name: an agent must not change or remove a person's
# photo (an agent's own image goes through update_agent).
# Changing the sign-in email (K156.3) is that person's credential: an agent
# must not request, resend, cancel, confirm or see that a change is waiting.
# Integration secrets (K134, ADR-002) are generated, pasted and rotated by
# people only, like the other credentials;
# taking an inbound delivery is the webhook protocol itself, not a
# capability of anyone (like admitting a client registration). An email
# integration's address (K136) is its credential, issued like a secret, and
# receiving Resend's email webhook is a protocol too. The public form's
# page (K135.2, ADR-003) is the same: opening and sending it is a protocol
# anyone with the link speaks; an agent uses create_task. Who manages a
# workspace's people (K141: changing a role, removing a person) is an
# access decision people make, so a leaked token cannot promote itself or
# lock the owners out; reading them stays on `list_people`. Accepting an
# invitation (K141.3) is a person joining with the emailed link, as an
# account of their own: an agent has no inbox and no password. Signing up
# (K166.1) is the same: a person proves their own address by email and
# makes their own credential; a tool would let a token email anyone or mint
# accounts. A person's mentions read receipt (K115.5) moves only the
# signed-in person's own cursor when they open the @ panel; an agent keeps
# its own cursor in list_my_inbox's `since`, so a tool would serve no agent
# and would let a token mark a person's mentions as seen. Analytics of a
# page a person opens (K207's landing, K320's onboarding steps) is
# telemetry, not a capability. The unsubscribe link of a lifecycle email
# (K322.3, approval #303) is for a person with no session, like a reset
# link; agents get no such email, and a tool would let a token silence
# people's emails. Any new entry needs its own decision recorded in ADR-001.
ADR_001_EXCEPTIONS = {
    "apps.agents.usecases.generate_agent_token",
    "apps.agents.usecases.revoke_agent_token",
    "apps.agents.usecases.issue_workspace_token",
    "apps.agents.usecases.list_workspace_tokens",
    "apps.agents.usecases.list_keys_by_issuer",
    "apps.agents.usecases.rotate_workspace_token",
    "apps.agents.usecases.revoke_workspace_token",
    "apps.agents.usecases.set_agent_webhook",
    "apps.agents.usecases.rotate_webhook_secret",
    "apps.dispatches.usecases.send_test_dispatch",
    "apps.dispatches.usecases.get_workspace_webhook",
    "apps.dispatches.usecases.set_workspace_webhook",
    "apps.dispatches.usecases.set_workspace_webhook_enabled",
    "apps.dispatches.usecases.rotate_workspace_webhook_secret",
    "apps.dispatches.usecases.send_workspace_webhook_test",
    "apps.oauth.usecases.approve_connection",
    "apps.oauth.usecases.admit_client_registration",
    "apps.oauth.usecases.list_oauth_connections",
    "apps.accounts.usecases.request_password_reset",
    "apps.accounts.usecases.password_reset_available",
    "apps.accounts.usecases.rename_account",
    "apps.accounts.usecases.account_photo",
    "apps.accounts.usecases.change_account_photo",
    "apps.accounts.usecases.remove_account_photo",
    "apps.accounts.usecases.change_password",
    "apps.accounts.usecases.request_email_change",
    "apps.accounts.usecases.resend_email_change",
    "apps.accounts.usecases.cancel_email_change",
    "apps.accounts.usecases.confirm_email_change",
    "apps.accounts.usecases.pending_email_change",
    "apps.integrations.usecases.generate_integration_secret",
    "apps.integrations.usecases.paste_integration_secret",
    "apps.integrations.usecases.ingest_delivery",
    "apps.integrations.usecases.open_form",
    "apps.integrations.usecases.send_form",
    "apps.integrations.usecases.issue_email_address",
    "apps.integrations.usecases.receive_email",
    "apps.workspaces.usecases.change_member_role",
    "apps.workspaces.usecases.remove_member",
    "apps.workspaces.usecases.invite_person",
    "apps.workspaces.usecases.resend_invitation",
    "apps.workspaces.usecases.revoke_invitation",
    "apps.workspaces.usecases.list_invitations",
    "apps.workspaces.usecases.invitations_available",
    "apps.workspaces.usecases.open_invitation",
    "apps.workspaces.usecases.accept_invitation",
    "apps.workspaces.usecases.sign_up_and_accept",
    "apps.workspaces.usecases.signup_available",
    "apps.workspaces.usecases.request_signup",
    "apps.workspaces.usecases.open_signup",
    "apps.workspaces.usecases.complete_signup",
    "apps.tasks.usecases.mark_mentions_seen_for_person",
    "apps.accounts.usecases.notification_preferences",
    "apps.accounts.usecases.set_notification_preferences",
    "apps.analytics.usecases.record_page_view",
    "apps.analytics.usecases.record_onboarding_step",
    # K322.3, approval #303: the unsubscribe link in a lifecycle email.
    "apps.lifecycle.usecases.unsubscribe",
    "apps.lifecycle.usecases.undo_unsubscribe",
    # K395.6, the owner 21172 and approval #449: who opens a board is managed on
    # its Access page only; MCP keeps the filter (ADR-001, Board access).
    "apps.boards.usecases.get_board_access",
    "apps.boards.usecases.set_board_visibility",
    "apps.boards.usecases.add_board_member",
    "apps.boards.usecases.remove_board_member",
    # K398.5: list_owner_access became list_apart_access ("Owner access"
    # and "Leader access"); get_new_board_teams is the New board form's.
    "apps.boards.usecases.list_apart_access",
    "apps.boards.usecases.get_new_board_teams",
    # K398.3, approvals #449 (decision 9) and #464: teams are managed on the
    # Teams page only; MCP keeps the filter (ADR-001, Teams).
    "apps.workspaces.usecases.get_teams_page",
    "apps.workspaces.usecases.create_team",
    "apps.workspaces.usecases.rename_team",
    "apps.workspaces.usecases.delete_team",
    "apps.workspaces.usecases.add_team_member",
    "apps.workspaces.usecases.remove_team_member",
    "apps.workspaces.usecases.set_team_leader",
    # K398.5: each person's teams on the Members page, read only.
    "apps.workspaces.usecases.list_member_teams",
}
# Tool names an exempt capability could hide behind.
EXEMPT_TOOL_NAMES = {
    "list_teams",
    "get_team",
    "create_team",
    "update_team",
    "rename_team",
    "delete_team",
    "set_team_members",
    "add_team_member",
    "remove_team_member",
    "set_team_leader",
    "get_board_access",
    "set_board_access",
    "set_board_visibility",
    "add_board_member",
    "remove_board_member",
    "generate_agent_token",
    "rotate_agent_token",
    "revoke_agent_token",
    "issue_workspace_token",
    "list_workspace_tokens",
    "rotate_workspace_token",
    "revoke_workspace_token",
    "set_agent_webhook",
    "rotate_webhook_secret",
    "send_test_dispatch",
    "get_workspace_webhook",
    "set_workspace_webhook",
    "set_workspace_webhook_enabled",
    "rotate_workspace_webhook_secret",
    "send_workspace_webhook_test",
    "approve_connection",
    "approve_oauth_connection",
    "register_oauth_client",
    "list_oauth_connections",
    "request_password_reset",
    "reset_password",
    "password_reset_available",
    "rename_account",
    "update_name",
    "update_profile",
    "change_name",
    "account_photo",
    "change_account_photo",
    "remove_account_photo",
    "set_account_photo",
    "update_photo",
    "set_photo",
    "remove_photo",
    "change_password",
    "update_password",
    "set_password",
    "change_account_password",
    "request_email_change",
    "resend_email_change",
    "cancel_email_change",
    "confirm_email_change",
    "change_email",
    "update_email",
    "set_email",
    "generate_integration_secret",
    "paste_integration_secret",
    "rotate_integration_secret",
    "set_integration_secret",
    "ingest_delivery",
    "open_form",
    "send_form",
    "submit_form",
    "issue_email_address",
    "create_email_address",
    "change_email_address",
    "receive_email",
    "change_member_role",
    "set_member_role",
    "remove_member",
    "remove_person",
    "invite_person",
    "invite_member",
    "create_invitation",
    "resend_invitation",
    "revoke_invitation",
    "list_invitations",
    "invitations_available",
    "signup_available",
    "request_signup",
    "sign_up",
    "signup",
    "open_signup",
    "complete_signup",
    "create_account",
    "mark_mentions_seen",
    "mark_mentions_seen_for_person",
    "notification_preferences",
    "set_notification_preferences",
    "get_notification_preferences",
    "record_page_view",
    "track_page_view",
    "landing_viewed",
    "record_onboarding_step",
    "track_onboarding_step",
    "onboarding_step_viewed",
    "unsubscribe",
    "undo_unsubscribe",
    "resubscribe",
    "opt_out",
    "opt_in",
    "email_opt_out",
    "unsubscribe_from_emails",
}

# User actions with no tool and no exemption yet, each waiting on a recorded
# decision. This ledger only shrinks: a new user action ships with its tool
# (ADR-001), and a gap that gets a tool or an exemption leaves the ledger
# (the test below fails until it does). Empty since the webhook settings
# became an ADR-001 exception.
OPEN_PARITY_GAPS: set[str] = set()


def _use_case_modules() -> list[str]:
    """Every public use case module: apps/<app>/usecases/<name>.py."""
    return sorted(
        f"apps.{path.parts[-3]}.usecases.{path.stem}"
        for path in (ROOT / "apps").glob("*/usecases/*.py")
        if not path.name.startswith(("_", "test_"))
    )


def _user_actions() -> dict[str, UserAction]:
    actions = {}
    for module in _use_case_modules():
        execute: Callable[..., object] | None = getattr(
            importlib.import_module(module), "execute", None
        )
        action = user_action_of(execute) if execute else None
        if action is not None:
            actions[module] = action
    return actions


def _imported_names(path: Path) -> set[str]:
    """Every dotted name a source file imports, relative imports resolved:
    `from a.b import c` gives `a.b.c`, whether `c` is a module or not."""
    package = ".".join(path.relative_to(ROOT).parts[:-1])
    found = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = package.rsplit(".", node.level - 1)[0] if node.level else ""
            module = ".".join(part for part in (base, node.module) if part)
            found |= {f"{module}.{alias.name}" for alias in node.names}
    return found


def _imported_use_cases(path: Path) -> set[str]:
    """The use case modules a source file imports, in any import form. A
    whole `usecases` package import hides which use cases are called, so it
    comes back as itself and fails the checks below."""
    found = set()
    for name in _imported_names(path):
        match = USE_CASE_MODULE.match(name)
        if match:
            found.add(match.group(0))
    return found


def _http_adapters() -> list[Path]:
    """The views (a module or a package), the WebSocket consumers (K38),
    and the core helpers they share (workspace, people)."""
    views = [
        *(ROOT / "apps").glob("*/views.py"),
        *(ROOT / "apps").glob("*/views/**/*.py"),
        *(ROOT / "apps").glob("*/consumers.py"),
    ]
    core = (p for p in (ROOT / "core").glob("*.py") if not p.name.startswith(("_", "test_")))
    return sorted([*views, *core])


def _tool_modules() -> list[Path]:
    tools = (ROOT / "apps" / "mcp" / "tools").glob("*.py")
    return sorted(p for p in tools if not p.name.startswith(("_", "test_")))


USER_ACTIONS = _user_actions()
# Not a user action: the access check every page and every tool runs on
# the ids it names (K395.4, core/reach.py; apps/mcp/reach.py). No tool of
# its own, because every tool already runs it.
ACCESS_CHECKS = {"apps.agents.usecases.check_reach"}
COVERED = sorted(m for m, a in USER_ACTIONS.items() if a.mcp_tools)


@pytest.mark.unit
class TestParityGate:
    @pytest.mark.parametrize("module", COVERED)
    def test_user_action_names_registered_tools(self, module: str) -> None:
        unregistered = sorted(set(USER_ACTIONS[module].mcp_tools) - set(TOOLS))

        assert unregistered == [], (
            f"{module} names MCP tools missing from TOOLS of apps/mcp/tools/registry.py: "
            f"{unregistered}"
        )

    def test_every_user_action_has_a_tool_or_an_exemption(self) -> None:
        toolless = {m for m, a in USER_ACTIONS.items() if not a.mcp_tools and not a.ui_only}

        missing, closed = sorted(toolless - OPEN_PARITY_GAPS), sorted(OPEN_PARITY_GAPS - toolless)

        assert missing == [], (
            "User actions without an MCP tool (ADR-001): add the tool in apps/mcp/tools/, "
            f"register it in TOOLS of apps/mcp/tools/registry.py, name it in @user_action: {missing}"
        )
        assert closed == [], f"Closed gaps, remove them from OPEN_PARITY_GAPS: {closed}"

    def test_ui_only_use_cases_are_exactly_the_adr_001_exceptions(self) -> None:
        ui_only = sorted(m for m, a in USER_ACTIONS.items() if a.ui_only)

        assert ui_only == sorted(ADR_001_EXCEPTIONS), "Only ADR-001 Exceptions are UI-only"

    @pytest.mark.parametrize("path", _tool_modules(), ids=lambda p: p.stem)
    def test_no_tool_calls_an_exempt_use_case(self, path: Path) -> None:
        exempt = sorted(_imported_use_cases(path) & ADR_001_EXCEPTIONS)

        assert exempt == [], f"A tool calls UI-only use cases (ADR-001): {exempt}"

    def test_no_tool_is_named_after_an_exempt_capability(self) -> None:
        assert EXEMPT_TOOL_NAMES & set(TOOLS) == set()

    @pytest.mark.parametrize("path", _http_adapters(), ids=lambda p: str(p.relative_to(ROOT)))
    def test_every_use_case_a_view_calls_is_a_user_action(self, path: Path) -> None:
        unmarked = sorted(_imported_use_cases(path) - set(USER_ACTIONS) - ACCESS_CHECKS)

        assert unmarked == [], (
            f"Mark with @user_action (core/user_action.py); import use cases by module: {unmarked}"
        )
