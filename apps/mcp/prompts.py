"""MCP prompts (K148.3): conversations a client offers its user to start,
such as `/mcp__symban__setup_process` in Claude Code.

Each prompt renders text from the same use cases the tools call, so a
prompt never says something its tool does not. Arguments are strings
(MCP spec); a bad one raises InvalidPromptArgument, which the protocol
answers with -32602.
"""

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from apps.boards.domain.exceptions import UnknownProcessArea
from apps.boards.domain.process_models import PROCESS_MODELS
from apps.boards.usecases import get_onboarding_guide
from apps.mcp.tools.get_onboarding_guide import draft_json


class InvalidPromptArgument(Exception):
    pass


@dataclass(frozen=True)
class PromptArgument:
    """An optional argument: every one is, so prompts/get checks no
    required ones (add that check with the first required argument)."""

    name: str
    description: str


@dataclass(frozen=True)
class Prompt:
    name: str
    title: str
    description: str
    # What prompts/get answers with, next to the messages.
    summary: str
    arguments: tuple[PromptArgument, ...]
    render: Callable[[Mapping[str, str]], str]


def _areas() -> str:
    keys = [model.key for model in PROCESS_MODELS]
    return f"{', '.join(keys[:-1])} or {keys[-1]}"


def _setup_process(arguments: Mapping[str, str]) -> str:
    try:
        result = get_onboarding_guide.execute(arguments.get("area"))
    except UnknownProcessArea as exc:
        raise InvalidPromptArgument(str(exc)) from exc
    follow = "Follow this guide (the get_onboarding_guide tool returns the same).\n\n"
    if result.area is None:
        return f"Help me set up my process in Symban. {follow}{result.guide}"
    name = result.area.model.name
    model = json.dumps(draft_json(result.area), indent=2, ensure_ascii=False)
    return (
        f'Help me set up my process in Symban, starting from the "{name}" model. '
        f'{follow}{result.guide}\n\n## The "{name}" model\n```json\n{model}\n```\n'
    )


SETUP_PROCESS = Prompt(
    name="setup_process",
    title="Set up a process",
    description=(
        "Set up how your work flows in Symban by talking with the AI: the board, its "
        "stages, the AI agents with their roles and the playbook, then a regular check that "
        "keeps it running. The same guide as the get_onboarding_guide tool."
    ),
    summary="Set up a process in Symban.",
    arguments=(PromptArgument("area", f"Optional starting model: {_areas()}."),),
    render=_setup_process,
)

PROMPTS: dict[str, Prompt] = {prompt.name: prompt for prompt in (SETUP_PROCESS,)}
