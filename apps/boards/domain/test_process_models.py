import re

import pytest

from apps.agents.domain.entities import AgentColor
from apps.boards.domain.exceptions import UnknownProcessArea
from apps.boards.domain.process_models import (
    COORDINATOR_NAME,
    GOOD_PRACTICES,
    PROCESS_MODELS,
    ProcessModel,
    area_draft,
    coordinator_role,
    process_model,
)
from apps.boards.domain.templates import board_template
from apps.playbooks.domain.entities import PLAYBOOK_MAX_LENGTH, ROLE_MAX_LENGTH

# Words only a software team uses (K148: "nothing software-only in the
# default text"). Matched as whole words, case-insensitive, except "PR"/"CI".
SOFTWARE_JARGON = re.compile(
    r"\b(pull request|merge|merged|merging|deploy|commit|code|bug|repository|branch)\b"
    r"|\bPRs?\b|\bCI\b",
    re.IGNORECASE,
)
SOFTWARE_ACRONYMS = re.compile(r"\bPRs?\b|\bCI\b")


def _all_text(key: str) -> str:
    draft = area_draft(process_model(key))
    stages = [f"{s.name} {s.goal} {s.exit_rule}" for s in draft.model.stages]
    return "\n".join([draft.playbook, *stages, *(content for _, content in draft.roles)])


@pytest.mark.unit
class TestProcessModels:
    def test_offers_the_six_areas_in_order(self) -> None:
        assert [(m.key, m.name, m.template) for m in PROCESS_MODELS] == [
            ("sales", "Sales", "prospecting"),
            ("support", "Customer support", "support"),
            ("accounts_payable", "Finance: bills to pay", "accounts_payable"),
            ("recruiting", "HR: hiring", "recruiting"),
            ("software", "Software development", "dev"),
            ("generic", "Other (generic)", "blank"),
        ]

    @pytest.mark.parametrize("key", ["support", "accounts_payable", "recruiting"])
    def test_a_new_template_starts_with_the_stages_of_its_area(self, key: str) -> None:
        model = process_model(key)

        assert board_template(model.template).columns == tuple(s.name for s in model.stages)

    @pytest.mark.parametrize("model", PROCESS_MODELS, ids=lambda m: m.key)
    def test_every_area_has_3_to_7_stages_with_an_exit_rule(self, model: ProcessModel) -> None:
        assert 3 <= len(model.stages) <= 7
        assert all(s.goal and s.exit_rule for s in model.stages)

    @pytest.mark.parametrize("model", PROCESS_MODELS, ids=lambda m: m.key)
    def test_every_stage_agent_has_a_role_and_a_valid_color(self, model: ProcessModel) -> None:
        roles = {agent.name for agent in model.agents}

        assert {s.agent for s in model.stages if s.agent} == roles
        assert {agent.color for agent in model.agents} <= {c.value for c in AgentColor}

    def test_finds_an_area_by_key(self) -> None:
        assert process_model("sales").board_name == "Sales"

    @pytest.mark.parametrize("key", ["", "Sales", "dev", "finance"])
    def test_rejects_an_unknown_area(self, key: str) -> None:
        with pytest.raises(UnknownProcessArea, match=r"^Unknown area .*; use one of: sales, "):
            process_model(key)


@pytest.mark.unit
class TestDefaultTextIsForAnyArea:
    @pytest.mark.parametrize(
        "key", ["sales", "support", "accounts_payable", "recruiting", "generic"]
    )
    def test_no_software_jargon_outside_the_software_area(self, key: str) -> None:
        assert SOFTWARE_JARGON.findall(_all_text(key)) == []

    def test_the_software_area_does_speak_software(self) -> None:
        assert SOFTWARE_ACRONYMS.search(_all_text("software"))

    def test_only_the_software_playbook_has_the_delivery_rule(self) -> None:
        assert "- **Delivery:** every change is a pull request (PR)" in (
            area_draft(process_model("software")).playbook
        )
        assert "**Delivery:**" not in area_draft(process_model("generic")).playbook

    @pytest.mark.parametrize("model", PROCESS_MODELS, ids=lambda m: m.key)
    def test_no_webhooks_anywhere(self, model: ProcessModel) -> None:
        assert "webhook" not in _all_text(model.key).lower()


@pytest.mark.unit
class TestPlaybookDraft:
    def test_has_the_eight_rules_the_coordination_and_every_stage(self) -> None:
        playbook = area_draft(process_model("accounts_payable")).playbook

        assert playbook.startswith("# Bills to pay: stages and rules\n")
        assert len(GOOD_PRACTICES) == 8
        for rule in GOOD_PRACTICES:
            assert rule.split(":")[0] in playbook
        assert "\n## Coordination\n" in playbook
        assert "### 3. Approval\nOwner: <person>" in playbook
        assert "### 2. Check\nOwner: Triage (AI agent)" in playbook

    def test_the_approval_points_include_the_fixed_ones(self) -> None:
        playbook = area_draft(process_model("sales")).playbook

        assert "before sending anything to a customer" in playbook
        assert "money" in playbook and "deleting anything" in playbook

    def test_the_last_stage_keeps_the_ten_most_recent(self) -> None:
        assert (
            '"Won / lost" keeps the 10 most recent cards'
            in area_draft(process_model("sales")).playbook
        )

    def test_out_of_scope_work_goes_to_the_first_stage(self) -> None:
        assert 'becomes a new card in "New"' in area_draft(process_model("support")).playbook

    def test_names_the_coordinator_once_for_the_whole_board(self) -> None:
        playbook = area_draft(process_model("generic")).playbook

        assert f"{COORDINATOR_NAME} (AI agent) follows the whole board" in playbook
        assert f"Owner: {COORDINATOR_NAME}" not in playbook

    @pytest.mark.parametrize("model", PROCESS_MODELS, ids=lambda m: m.key)
    def test_fits_the_playbook_and_role_limits(self, model: ProcessModel) -> None:
        draft = area_draft(model)

        assert len(draft.playbook) <= PLAYBOOK_MAX_LENGTH
        assert all(len(content) <= ROLE_MAX_LENGTH for _, content in draft.roles)


@pytest.mark.unit
class TestRoles:
    def test_every_role_has_does_never_and_before_acting(self) -> None:
        draft = area_draft(process_model("sales"))

        assert [name for name, _ in draft.roles] == [COORDINATOR_NAME, "SDR", "Proposals"]
        for _, content in draft.roles:
            assert re.search(
                r"\n\n## Does\n(- .+\n)+\n## Never\n(- .+\n)+\n## Before acting\n- ", content
            )

    def test_a_stage_agent_never_skips_the_approval_points(self) -> None:
        sdr = dict(area_draft(process_model("sales")).roles)["SDR"]

        assert sdr.startswith("# SDR\nQualifies new leads")
        assert "\n- Never promise a price or a deadline.\n" in sdr
        assert "- Never act without asking a person first: before sending anything" in sdr

    def test_the_coordinator_follows_up_moves_and_summarises_but_does_no_stage_work(
        self,
    ) -> None:
        role = coordinator_role("Ops lead")

        assert role.name == "Ops lead"
        assert role.color == "slate"
        does, never = "\n".join(role.does), "\n".join(role.never)
        assert "stalled" in does and "request_approval" in does
        assert "exit rule" in does and "summary" in does
        assert "Never do the work of a stage" in never

    def test_the_coordinator_is_the_first_agent_of_every_area(self) -> None:
        for model in PROCESS_MODELS:
            assert area_draft(model).roles[0][0] == COORDINATOR_NAME
