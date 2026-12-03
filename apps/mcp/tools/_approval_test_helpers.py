"""Shared by the approve and reply tool tests."""

from dataclasses import dataclass, field, replace

from apps.mcp._mcp_helpers import FakeApproval, FakeDomainError

OPEN = FakeApproval(id=4, task_id=10, agent_id=1, question="Send?")


@dataclass
class FakeAnswer:
    """Answers OPEN once, the way the real use case's compare and set does:
    later calls get the request as the first answer left it."""

    state: str
    calls: list[tuple[int, int, int, str | None]] = field(default_factory=list)
    # What approve passed as choices, one per call (reply passes none).
    choices: list[list[str] | None] = field(default_factory=list)
    request: FakeApproval = OPEN

    def __call__(
        self,
        agent_id: int,
        workspace_id: int,
        request_id: int,
        text: str | None,
        choices: list[str] | None = None,
    ) -> FakeApproval:
        self.calls.append((agent_id, workspace_id, request_id, text))
        self.choices.append(choices)
        if request_id != OPEN.id:
            raise FakeDomainError("This request was superseded by a newer one on the same task.")
        if self.request.state == "open":
            self.request = replace(
                self.request, state=self.state, answer=text or "", answered_by_agent_id=agent_id
            )
        return self.request
