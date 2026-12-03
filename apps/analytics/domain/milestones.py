"""Milestones (K209): firsts the app records once, so the event that marks
each one goes out once, whatever the replays and the races. Pure: no Django.

The subject is an id whose kind the milestone names.
"""

from enum import StrEnum


class MilestoneKind(StrEnum):
    # subject: an agent. Its first MCP call that names it.
    AGENT_CONNECTED = "agent_connected"
    # subject: a workspace. The first of its agents to connect.
    WORKSPACE_FIRST_AGENT = "workspace_first_agent"
    # subject: a workspace. The first write on a card by one of its agents (K210).
    WORKSPACE_FIRST_AGENT_WRITE = "workspace_first_agent_write"
    # subject: a workspace. Its `workspace` group got its name (K274).
    WORKSPACE_GROUP_IDENTIFIED = "workspace_group_identified"
