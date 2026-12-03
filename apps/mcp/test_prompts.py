import json
import re

import pytest

from apps.boards.domain.onboarding import ONBOARDING_GUIDE
from apps.mcp._mcp_helpers import FakeAgent, agent_session
from apps.mcp.protocol import INVALID_PARAMS, handle_message
from apps.mcp.tools import get_onboarding_guide
from apps.mcp.tools.base import JSONObject

AREAS = "sales, support, accounts_payable, recruiting, software or generic"


def _call(method: str, params: JSONObject | None = None) -> JSONObject:
    message: JSONObject = {"jsonrpc": "2.0", "id": 7, "method": method}
    if params is not None:
        message["params"] = params
    response = handle_message(message, agent_session(), {})
    assert response is not None
    return response


def _result(method: str, params: JSONObject | None = None) -> JSONObject:
    response = _call(method, params)
    assert "error" not in response, response
    result: JSONObject = response["result"]
    return result


def _error(params: JSONObject) -> JSONObject:
    response = _call("prompts/get", params)
    assert "result" not in response, response
    error: JSONObject = response["error"]
    return error


def _text(result: JSONObject) -> str:
    [message] = result["messages"]
    assert message["role"] == "user"
    assert message["content"]["type"] == "text"
    text: str = message["content"]["text"]
    return text


@pytest.mark.unit
class TestPromptsList:
    def test_lists_setup_process_with_its_optional_area(self) -> None:
        assert _result("prompts/list") == {
            "prompts": [
                {
                    "name": "setup_process",
                    "title": "Set up a process",
                    "description": (
                        "Set up how your work flows in Symban by talking with the AI: "
                        "the board, its stages, the AI agents with their roles and the "
                        "playbook, then a regular check that keeps it running. The same guide "
                        "as the get_onboarding_guide tool."
                    ),
                    "arguments": [
                        {
                            "name": "area",
                            "description": f"Optional starting model: {AREAS}.",
                            "required": False,
                        }
                    ],
                }
            ]
        }


@pytest.mark.unit
class TestSetupProcess:
    def test_without_an_area_it_is_the_onboarding_guide(self) -> None:
        result = _result("prompts/get", {"name": "setup_process"})

        assert result["description"] == "Set up a process in Symban."
        assert _text(result) == (
            "Help me set up my process in Symban. Follow this guide (the "
            "get_onboarding_guide tool returns the same).\n\n" + ONBOARDING_GUIDE
        )

    def test_with_an_area_it_adds_the_tools_model_of_that_area(self) -> None:
        result = _result(
            "prompts/get", {"name": "setup_process", "arguments": {"area": "accounts_payable"}}
        )
        text = _text(result)
        model = re.search(r"\n```json\n(.*)\n```\n\Z", text, re.S)
        tool = get_onboarding_guide.TOOL.handler(FakeAgent(), {"area": "accounts_payable"})

        assert text.startswith(
            'Help me set up my process in Symban, starting from the "Finance: bills to pay" '
            "model. Follow this guide (the get_onboarding_guide tool returns the "
            "same).\n\n" + ONBOARDING_GUIDE + '\n\n## The "Finance: bills to pay" model\n'
        )
        assert model is not None
        assert json.loads(model.group(1)) == tool["area"]

    def test_empty_arguments_are_the_same_as_none(self) -> None:
        with_empty = _result("prompts/get", {"name": "setup_process", "arguments": {}})

        assert with_empty == _result("prompts/get", {"name": "setup_process"})


@pytest.mark.unit
class TestPromptErrors:
    def test_an_unknown_prompt_is_invalid_params(self) -> None:
        assert _error({"name": "deploy"}) == {
            "code": INVALID_PARAMS,
            "message": "Unknown prompt: deploy",
        }

    def test_a_missing_name_is_invalid_params(self) -> None:
        assert _error({"arguments": {}}) == {
            "code": INVALID_PARAMS,
            "message": "prompts/get needs a 'name' and object 'arguments'.",
        }

    def test_an_unknown_argument_is_invalid_params(self) -> None:
        error = _error({"name": "setup_process", "arguments": {"team": "x"}})

        assert error == {
            "code": INVALID_PARAMS,
            "message": "Unknown argument for setup_process: team",
        }

    def test_an_argument_that_is_not_a_string_is_invalid_params(self) -> None:
        error = _error({"name": "setup_process", "arguments": {"area": 3}})

        assert error == {
            "code": INVALID_PARAMS,
            "message": "Prompt arguments are strings: area",
        }

    def test_an_unknown_area_is_invalid_params_with_the_areas(self) -> None:
        error = _error({"name": "setup_process", "arguments": {"area": "finance"}})

        assert error["code"] == INVALID_PARAMS
        assert error["message"].startswith("Unknown area 'finance'; use one of: sales, ")
