"""K175: what every agent session pays to load the tools. tools/list and the
server instructions are sent to the model on every session, so their size
is a budget, not a detail. Raising a ceiling below is a decision recorded
in the PR that does it."""

import json

import pytest

from apps.mcp._mcp_helpers import agent_session
from apps.mcp.protocol import INVALID_PARAMS, LATEST_PROTOCOL_VERSION, handle_message
from apps.mcp.tools.base import JSONObject
from apps.mcp.tools.registry import TOOLS

# 67,080 characters before K175 (68,572 once K165 and K169 merged); K175
# brought it to 41,964. The ~3k of headroom is reserved for the tools of
# K174, K176 and K177 (approval 149); K177's archive_tasks and move_tasks
# took 1,978 (43,942).
# Raised to 47,000 by the owner (request 164, 12/11/2026) for K174/K178/K179.
# K203.1 dropped move_task and archive_task: 46,250 -> 45,156; with K203.3
# (list_deliveries agent_id, +129) merged: 45,285. K203.4 (list_tasks
# assignee_person_id and q, +228): 45,513.
# K203.5 (get_board column_id/compact/limit/cursor, get_task text cut): +462
# (45,975).
# K212.1 (set_task_dependencies, approval 201): +733 (46,708).
# K157.2 replaced rename_board with update_board (optional name, event_id):
# +95 (46,803).
# K220 (replace on assign_task and transition_task, +217) paid for by
# dropping "retry-safe" from every event_id description (-324; the retry
# rule stays in the server instructions): 46,672 merged with K212.1 and K157.2.
# K219.2 (update_agent image, approval 207; "name, color or both" became
# "name, color, image"): +97 (46,769).
# Measured on main before K157.5: 46,829. K157.5 (update_board archived,
# approval 203: no new tool): +87 (46,916). K157.6 (list_boards archived,
# no property description): +72 (46,988).
# Raised to 47,700 by the owner (approval 248, 20/11/2026) for K257's card
# fields, with no new tool: K257.1 (update_board fields, get_board fields
# out of tools/list): +470 (47,458). K257.2 (fields on update_task and
# create_task; the reads' fields are out of tools/list): +216 (47,674).
# Raised to 48,000 by the owner (approval 264, 20/11/2026) for K269's approval
# options, with no new tool: K269.1 (request_approval options and multiple,
# approve choices): +321 (47,995).
# Raised to 50,000 by the owner (approval 272, 20/11/2026) for K276's card field
# filter and K284.2's watch URL rotation (request 274), with no new tool:
# K276.1 (list_tasks fields): +111 (48,106). K284.2 (update_board
# rotate_watch_url, description says where the URL is): +83 (48,189).
# Measured on main before K400.2: 48,673. K400.2 (get_work_report, the
# Reports page's tool, ADR-001): +411 (49,084).
# Measured on main before K407.1: 49,168. K407.1 (get_work_report time per
# column, no new tool or property): +33 (49,201).
# K412 (list_people board_id, no property description; the tool's says it):
# +72 (49,273).
# K413.1 (request_approval to_person_id, approval 506; the reads' `to` is
# out of tools/list): +121 alone, +118 on top of K412 (49,391).
# Measured on main before K434: 49,394. K434 (create_upload_link, the upload
# link's tool, request 605; add_attachment's description points to it): +542
# (49,936).
# Raised to 50,200 by the owner (request 627, 01/12/2026) for K438's "Keep it
# running" instruction, with no new tool. K438.1 (keep_running on the 4
# playbook tools, no property description): +220 (50,156).
# K438.2 ("mine" in the same enum, the person layer): +32 (50,188).
# Raised to 50,230 for K444 (update_board drop_old_values, no property
# description: the refusal names it), asked of the owner on the K444 card (request 786):
# +40 (50,228).
# K443 (get_board q, no property description, request 787): +25, paid
# for by trimming get_board's description (-20) and dropping list_tasks'
# "Archived ones with include_archived." (its property says it, -37):
# 50,196.
TOOLS_LIST_BUDGET = 50_230
TOOL_DESCRIPTION_BUDGET = 200
PROPERTY_DESCRIPTION_BUDGET = 70
INSTRUCTIONS_BUDGET = 1_800
# The integration settings whose shape the schema cannot say (nested objects,
# the template syntax, the action rules): described once, in the tool that
# takes them, at more length.
DETAILED_PROPERTIES = {
    ("create_integration", "preset"),
    ("update_integration", "title_template"),
    ("update_integration", "action_rules"),
    ("update_integration", "form"),
    ("update_integration", "email"),
}
DETAILED_PROPERTY_BUDGET = 400

# Every tool name, so a rename or a dropped tool is a visible decision.
# set_my_status, the deprecated alias of set_agent_status, left in K175
# (approval 149, option B).
TOOL_NAMES = {
    "add_attachment",
    "add_column",
    "add_comment",
    "add_tag",
    "approve",
    "archive_agent",
    "archive_tasks",
    "assign_task",
    "create_agent",
    "create_board",
    "create_integration",
    "create_tag",
    "create_task",
    "create_upload_link",
    "delete_tag",
    "get_agent_role",
    "get_approval_request",
    "get_attachment",
    "get_board",
    "get_board_summary",
    "get_board_version",
    "get_onboarding_guide",
    "get_playbook",
    "get_task",
    "get_work_report",
    "list_activity",
    "list_agent_role_revisions",
    "list_agents",
    "list_attachments",
    "list_board_templates",
    "list_boards",
    "list_changes",
    "list_deliveries",
    "list_integration_deliveries",
    "list_integrations",
    "list_my_inbox",
    "list_people",
    "list_playbook_revisions",
    "list_tags",
    "list_tasks",
    "list_waiting",
    "move_tasks",
    "preview_integration",
    "remove_attachment",
    "remove_column",
    "remove_tag",
    "rename_column",
    "reorder_columns",
    "reply",
    "request_approval",
    "revert_agent_role",
    "revert_playbook",
    "set_agent_status",
    "set_checklist_item",
    "set_column_trigger",
    "set_integration_enabled",
    "set_task_dependencies",
    "set_task_parent",
    "transition_task",
    "unarchive_agent",
    "unarchive_task",
    "unassign_task",
    "update_agent",
    "update_agent_role",
    "update_board",
    "update_integration",
    "update_playbook",
    "update_tag",
    "update_task",
    "whoami",
}


def _result(method: str, params: JSONObject | None = None) -> JSONObject:
    message: JSONObject = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}}
    response = handle_message(message, agent_session(), TOOLS)
    assert response is not None
    result: JSONObject = response["result"]
    return result


def _instructions() -> str:
    result = _result("initialize", {"protocolVersion": LATEST_PROTOCOL_VERSION})
    instructions: str = result["instructions"]
    return instructions


def _budget(tool: str, prop: str) -> int:
    if (tool, prop) in DETAILED_PROPERTIES:
        return DETAILED_PROPERTY_BUDGET
    return PROPERTY_DESCRIPTION_BUDGET


def _property_descriptions() -> list[tuple[str, str, str]]:
    return [
        (tool.name, name, rules["description"])
        for tool in TOOLS.values()
        for name, rules in tool.input_schema.get("properties", {}).items()
        if "description" in rules
    ]


@pytest.mark.unit
class TestToolsListBudget:
    def test_tools_list_fits_the_budget(self) -> None:
        size = len(json.dumps(_result("tools/list")))

        assert size <= TOOLS_LIST_BUDGET

    @pytest.mark.parametrize("name", sorted(TOOLS))
    def test_every_tool_description_is_short(self, name: str) -> None:
        assert len(TOOLS[name].description) <= TOOL_DESCRIPTION_BUDGET

    def test_every_property_description_is_short(self) -> None:
        too_long = [
            (tool, prop, len(text))
            for tool, prop, text in _property_descriptions()
            if len(text) > _budget(tool, prop)
        ]

        assert too_long == []

    def test_tool_names_are_unchanged(self) -> None:
        assert set(TOOLS) == TOOL_NAMES, (
            "Add or remove the tool in TOOL_NAMES of apps/mcp/test_tool_budget.py. "
            f"New: {sorted(set(TOOLS) - TOOL_NAMES)}. Gone: {sorted(TOOL_NAMES - set(TOOLS))}."
        )

    @pytest.mark.parametrize("name", ["move_task", "archive_task"])
    def test_the_single_task_move_and_archive_are_gone(self, name: str) -> None:
        # K203.1: move_tasks and archive_tasks take one task as well.
        message: JSONObject = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": {}},
        }
        response = handle_message(message, agent_session(), TOOLS)
        listed = [tool["name"] for tool in _result("tools/list")["tools"]]

        assert response is not None
        assert response.get("error") == {"code": INVALID_PARAMS, "message": f"Unknown tool: {name}"}
        assert name not in listed


@pytest.mark.unit
class TestInstructions:
    def test_fit_their_budget(self) -> None:
        assert len(_instructions()) <= INSTRUCTIONS_BUDGET

    def test_carry_the_write_rules_the_tools_no_longer_repeat(self) -> None:
        instructions = _instructions()

        assert "as_agent" in instructions
        assert "event_id" in instructions
        assert "same event_id" in instructions
        assert "do not retry" in instructions

    def test_no_longer_mention_the_removed_alias(self) -> None:
        assert "set_my_status" not in _instructions()
