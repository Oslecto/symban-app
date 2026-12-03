import pytest

from apps.mcp._mcp_helpers import FakeApproval, FakeDomainError, FakeTask
from apps.mcp.tools.base import ToolError
from apps.mcp.tools.ports import approval_json, domain_errors_as_tool_errors, task_json


@pytest.mark.unit
class TestTaskJson:
    def test_describes_the_task(self) -> None:
        task = FakeTask(id=5, title="Ship", description="Today", column_id=2, position=0, key="K5")

        assert task_json(task) == {
            "id": 5,
            "key": "K5",
            "title": "Ship",
            "description": "Today",
            "column_id": 2,
            "position": 0,
            "archived": False,
            "parent_id": None,
        }


@pytest.mark.unit
class TestDomainErrorsAsToolErrors:
    def test_turns_a_listed_domain_error_into_a_tool_error(self) -> None:
        with (
            pytest.raises(ToolError, match=r"^Task not found\.$"),
            domain_errors_as_tool_errors((FakeDomainError,)),
        ):
            raise FakeDomainError("Task not found.")

    def test_lets_any_other_error_through(self) -> None:
        # Not a domain error = a failure on our side: it must reach the
        # view and become a 500 the agent may retry.
        with pytest.raises(RuntimeError), domain_errors_as_tool_errors((FakeDomainError,)):
            raise RuntimeError("database down")


@pytest.mark.unit
class TestApprovalJson:
    def test_describes_the_request(self) -> None:
        request = FakeApproval(id=4, task_id=10, agent_id=7, question="Send?", state="superseded")

        assert approval_json(request) == {
            "id": 4,
            "task_id": 10,
            "task_key": "K10",
            "agent_id": 7,
            "question": "Send?",
            "action_label": "Approve",
            "state": "superseded",
            "answer": "",
            "answered_by": None,
            "options": [],
            "multiple": False,
            "choices": [],
        }

    def test_keys_the_options_by_order(self) -> None:
        request = FakeApproval(
            id=4,
            task_id=10,
            agent_id=7,
            question="Which?",
            state="approved",
            options=("Ship", "Wait"),
            multiple=True,
            choices=("B",),
        )

        result = approval_json(request)

        assert (result["options"], result["multiple"], result["choices"]) == (
            [{"key": "A", "label": "Ship"}, {"key": "B", "label": "Wait"}],
            True,
            ["B"],
        )

    @pytest.mark.parametrize(
        ("person_id", "agent_id", "answered_by"),
        [(5, None, {"kind": "person", "id": 5}), (None, 8, {"kind": "agent", "id": 8})],
    )
    def test_names_who_answered(
        self, person_id: int | None, agent_id: int | None, answered_by: dict[str, object]
    ) -> None:
        request = FakeApproval(
            id=4,
            task_id=10,
            agent_id=7,
            question="Send?",
            state="replied",
            answer="Not yet.",
            answered_by_person_id=person_id,
            answered_by_agent_id=agent_id,
        )

        assert approval_json(request)["answered_by"] == answered_by
        assert approval_json(request)["answer"] == "Not yet."
