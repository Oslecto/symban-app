"""Contract of the tool registry (#10): every tool has a schema the server
actually enforces, a test of its own and a row in docs/mcp.md. Which use
cases must have a tool, and which must not, is the parity gate
(apps/mcp/test_parity.py)."""

from pathlib import Path

import pytest

from apps.mcp.schema import (
    SUPPORTED_KEYWORDS,
    SUPPORTED_PROPERTY_KEYWORDS,
    TYPE_NAMES,
    nullable_type,
)
from apps.mcp.tools.base import (
    AS_AGENT,
    AS_AGENT_PROPERTY,
    OPTIONAL_AS_AGENT_PROPERTY,
    WRITE_TOOLS,
    ReadTool,
    SessionTool,
    Tool,
    WorkspaceWriteTool,
    WriteTool,
    with_as_agent,
    with_optional_as_agent,
)
from apps.mcp.tools.registry import TOOLS

TOOLS_DIR = Path(__file__).parent
MCP_DOC = TOOLS_DIR.parents[2] / "docs" / "mcp.md"


def _tool_ids() -> list[str]:
    return list(TOOLS)


# K31.2: every tool that changes state is a WriteTool and requires as_agent;
# the rest are identity-free. Listed by hand so a new tool is classified on
# purpose: a write registered as a read would run with no actor.
WRITES = {
    "create_agent",
    "update_playbook",
    "revert_playbook",
    "update_agent",
    "archive_agent",
    "unarchive_agent",
    "update_agent_role",
    "revert_agent_role",
    "create_board",
    "update_board",
    "add_column",
    "rename_column",
    "reorder_columns",
    "remove_column",
    "set_column_trigger",
    "create_integration",
    "update_integration",
    "set_integration_enabled",
    "create_task",
    "create_tag",
    "update_tag",
    "delete_tag",
    "remove_tag",
    "update_task",
    "set_checklist_item",
    "set_task_parent",
    "set_task_dependencies",
    "move_tasks",
    "transition_task",
    "assign_task",
    "unassign_task",
    "archive_tasks",
    "unarchive_task",
    "add_comment",
    "add_tag",
    "add_attachment",
    "create_upload_link",
    "remove_attachment",
    "set_agent_status",
    "request_approval",
    "approve",
    "reply",
}
# K65: the workspace writes, where as_agent is optional (an agent token
# acts as its own agent, a workspace token as no agent).
OPTIONAL_AS_AGENT = {"create_board", "create_agent"}
# whoami describes the credential; list_deliveries lists the agent token's
# own agent's deliveries.
SESSION_READS = {
    "whoami",
    "list_deliveries",
    "get_playbook",
    "list_playbook_revisions",
    "list_my_inbox",
    # K395.2: lists narrowed to the boards the credential reaches.
    "list_boards",
    "list_agents",
    "list_integrations",
    "list_waiting",
    # K400.2: reads as the credential's person (an Owner).
    "get_work_report",
}


@pytest.mark.unit
class TestRegistry:
    def test_is_keyed_by_tool_name(self) -> None:
        assert all(name == tool.name for name, tool in TOOLS.items())

    @pytest.mark.parametrize("name", _tool_ids())
    def test_tool_has_a_description(self, name: str) -> None:
        assert TOOLS[name].description.strip()

    @pytest.mark.parametrize("name", _tool_ids())
    def test_tool_has_its_own_test_file(self, name: str) -> None:
        assert (TOOLS_DIR / f"test_{name}.py").is_file()

    @pytest.mark.parametrize("name", _tool_ids())
    def test_tool_has_a_row_in_the_docs(self, name: str) -> None:
        assert f"| `{name}` |" in MCP_DOC.read_text()

    @pytest.mark.parametrize("name", _tool_ids())
    def test_tool_schema_is_a_closed_object(self, name: str) -> None:
        schema = TOOLS[name].input_schema

        assert schema["type"] == "object"
        # The validator always rejects unknown arguments; the schema says so.
        assert schema.get("additionalProperties") is False

    @pytest.mark.parametrize("name", _tool_ids())
    def test_tool_schema_uses_only_enforced_keywords(self, name: str) -> None:
        tool: Tool = TOOLS[name]
        properties = tool.input_schema.get("properties", {})

        assert set(tool.input_schema) <= SUPPORTED_KEYWORDS
        assert set(tool.input_schema.get("required", [])) <= set(properties)
        for rules in properties.values():
            assert set(rules) <= SUPPORTED_PROPERTY_KEYWORDS
            assert (nullable_type(rules) or rules["type"]) in TYPE_NAMES

    def test_every_tool_is_classified_as_a_read_or_a_write(self) -> None:
        writes = {n for n, t in TOOLS.items() if isinstance(t, WRITE_TOOLS)}
        session = {n for n, t in TOOLS.items() if isinstance(t, SessionTool)}
        reads = {n for n, t in TOOLS.items() if isinstance(t, ReadTool)}

        assert (writes, session) == (WRITES, SESSION_READS)
        assert reads == set(TOOLS) - WRITES - SESSION_READS

    @pytest.mark.parametrize("name", sorted(WRITES - OPTIONAL_AS_AGENT))
    def test_a_write_requires_as_agent(self, name: str) -> None:
        schema = TOOLS[name].input_schema

        assert schema["properties"][AS_AGENT] == AS_AGENT_PROPERTY
        assert AS_AGENT in schema["required"]

    @pytest.mark.parametrize("name", sorted(OPTIONAL_AS_AGENT))
    def test_a_workspace_write_takes_an_optional_as_agent(self, name: str) -> None:
        tool = TOOLS[name]

        assert isinstance(tool, WorkspaceWriteTool)
        assert tool.input_schema["properties"][AS_AGENT] == OPTIONAL_AS_AGENT_PROPERTY
        assert AS_AGENT not in tool.input_schema["required"]

    def test_only_the_workspace_writes_are_workspace_write_tools(self) -> None:
        workspace_writes = {n for n, t in TOOLS.items() if isinstance(t, WorkspaceWriteTool)}

        assert workspace_writes == OPTIONAL_AS_AGENT

    @pytest.mark.parametrize("name", sorted(set(TOOLS) - WRITES))
    def test_a_read_takes_no_as_agent(self, name: str) -> None:
        assert AS_AGENT not in TOOLS[name].input_schema.get("properties", {})


@pytest.mark.unit
class TestWriteToolInvariant:
    def test_a_write_tool_without_as_agent_cannot_be_built(self) -> None:
        with pytest.raises(ValueError, match="must require as_agent"):
            WriteTool(
                name="sneaky",
                description="A write that forgot as_agent.",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda agent, arguments: {},
            )

    def test_a_workspace_write_tool_requiring_as_agent_cannot_be_built(self) -> None:
        with pytest.raises(ValueError, match="must take an optional as_agent"):
            WorkspaceWriteTool(
                name="strict",
                description="A workspace write with a required as_agent.",
                input_schema=with_as_agent({"type": "object", "additionalProperties": False}),
                handler=lambda agent, auth, arguments: {},
            )

    def test_a_workspace_write_tool_without_as_agent_cannot_be_built(self) -> None:
        with pytest.raises(ValueError, match="must take an optional as_agent"):
            WorkspaceWriteTool(
                name="sneaky",
                description="A workspace write that forgot as_agent.",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda agent, auth, arguments: {},
            )

    def test_with_optional_as_agent_adds_it_without_requiring_it(self) -> None:
        schema = {
            "type": "object",
            "properties": {"x": {"type": "integer"}},
            "required": ["x"],
            "additionalProperties": False,
        }

        assert with_optional_as_agent(schema) == {
            "type": "object",
            "properties": {"x": {"type": "integer"}, AS_AGENT: OPTIONAL_AS_AGENT_PROPERTY},
            "required": ["x"],
            "additionalProperties": False,
        }

    def test_with_as_agent_adds_the_required_argument(self) -> None:
        schema = {
            "type": "object",
            "properties": {"x": {"type": "integer"}},
            "required": ["x"],
            "additionalProperties": False,
        }

        assert with_as_agent(schema) == {
            "type": "object",
            "properties": {"x": {"type": "integer"}, AS_AGENT: AS_AGENT_PROPERTY},
            "required": ["x", AS_AGENT],
            "additionalProperties": False,
        }
