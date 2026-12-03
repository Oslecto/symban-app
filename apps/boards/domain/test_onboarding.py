import re

import pytest

from apps.boards.domain.onboarding import (
    KEEP_IT_RUNNING,
    ONBOARDING_GUIDE,
    ROUTINE_PROMPT,
    RUNNING_OPTIONS,
    BoardAgent,
    RunningOption,
    keep_it_running_request,
    running_option_line,
    start_message,
    with_instructions,
)
from apps.boards.domain.process_models import BEFORE_ACTING

# K198: feature names of one AI app, never in the guide nor the request.
# K289: nor one app's or system's way to run a script in the background.
APP_SPECIFIC_TERMS = (
    "claude",
    "/schedule",
    "/loop",
    "routine",
    "connector",
    "subagent",
    "monitor",
    "cron",
    "launchd",
)
# K289 raised it from 9000 for the watcher paragraph; K349 from 10000 for
# its order on waking (inbox before the board).
GUIDE_BUDGET = 10200


def _routine_step(number: str) -> str:
    """The text of one numbered step of the routine."""
    match = re.search(rf"\n{number}\. (.*?)(?=\n\d\. |\Z)", ROUTINE_PROMPT, re.S)
    assert match, number
    return match.group(1)


def _section(title: str) -> str:
    """The text of one `## title` section of the guide."""
    match = re.search(rf"\n## {re.escape(title)}\n(.*?)(?=\n## |\Z)", ONBOARDING_GUIDE, re.S)
    assert match, title
    return match.group(1)


@pytest.mark.unit
class TestOnboardingGuide:
    def test_reads_the_existing_boards_before_any_question(self) -> None:
        assert ONBOARDING_GUIDE.index("Call list_boards") < ONBOARDING_GUIDE.index(
            "## The 5 questions"
        )
        assert "Do you want to adjust it or create a new one?" in ONBOARDING_GUIDE

    def test_asks_at_most_five_questions_one_at_a_time(self) -> None:
        questions = _section("The 5 questions")

        assert "at most 5 questions" in ONBOARDING_GUIDE
        assert re.findall(r"^(\d)\. ([^:]+):", questions, re.M) == [
            ("1", "Process and end"),
            ("2", "Stages"),
            ("3", "Who does each stage"),
            ("4", "When to stop and ask"),
            ("5", "How it runs"),
        ]

    def test_shows_a_summary_and_creates_nothing_before_a_yes(self) -> None:
        summary = _section("Summary and confirmation")

        assert '"May I create it?" and create nothing' in summary
        assert "Write nothing before the person says yes" in ONBOARDING_GUIDE

    def test_creates_with_the_existing_tools_in_order_with_deterministic_event_ids(
        self,
    ) -> None:
        creating = _section("Creating it (after the yes)")
        tools = ["create_board", "create_agent", "update_playbook", "update_agent_role"]

        positions = [creating.index(tool) for tool in tools]
        assert positions == sorted(positions)
        for event_id in [
            "setup-<slug>-board",
            "setup-<slug>-agent-coordinator",
            "setup-<slug>-playbook-1",
            "setup-<slug>-role-<agent slug>",
        ]:
            assert f"`{event_id}`" in creating
        assert "never random" in creating

    def test_the_coordinator_is_the_first_agent_and_acts_for_every_later_write(
        self,
    ) -> None:
        creating = _section("Creating it (after the yes)")

        assert "2. create_agent for the Coordinator" in creating
        assert "every write uses as_agent = the Coordinator's id" in creating
        assert "(not one per stage)" in _section("The Coordinator")

    def test_offers_to_set_it_up_itself_and_pastes_only_as_a_fallback(self) -> None:
        running = _section("Keep it running (last step)")

        assert "offer to set it up yourself" in running
        assert "Only when you cannot set it up, give the instructions below as text" in running
        assert "Never say it is set up unless your app confirmed it" in running

    def test_lists_the_ways_to_run_by_what_the_app_can_do(self) -> None:
        running = _section("Keep it running (last step)")

        assert "Find which of these your app can do and what each needs" in running
        assert "for example a paid plan, or Symban connected to the app" in running
        assert "keeps going with the computer off" in running
        assert "stops when it closes" in running

    def test_a_watcher_wakes_the_coordinator_when_a_person_or_integration_acts(self) -> None:
        # K289: an app that runs a script in the background and is woken by
        # its output polls the public version URL (K284) instead of MCP.
        # K291: on attention_version (a person or an integration), 30 s.
        running = _section("Keep it running (last step)")

        assert "run a script in the background and wake you when it prints" in running
        assert "a person's or an integration's action wakes the" in running
        assert "watch_url from get_board_version" in running
        assert "every 15 seconds (at most 6 calls a minute)" in running
        assert "fails on an answer without attention_version" in running
        assert "changed and then stayed the same for 30 seconds" in running
        assert "a password: never put it in a card, a comment or the chat" in running
        assert "if it leaks rotate it (update_board rotate_watch_url)" in running

    def test_the_watcher_restarts_from_the_version_it_saw(self) -> None:
        # K294 (in K291): restarting from a fresh read would miss an action
        # made while the Coordinator runs.
        running = _section("Keep it running (last step)")

        assert (
            "start the watcher again from the version it printed, before you run the "
            "instructions below, so an action during the run is not lost"
        ) in running

    def test_on_waking_reads_the_inbox_before_the_board(self) -> None:
        # K349: a watcher woke an agent that read only the board and missed
        # a comment mentioning it; the mention was in list_my_inbox.
        running = _section("Keep it running (last step)")
        watcher = running[running.index("add a watcher") :]

        steps = (
            "start the watcher again from the version it printed",
            "list_my_inbox since the inbox cursor",
            "list_changes since the board cursor",
        )
        for step in steps:
            assert step in watcher
        assert [watcher.index(step) for step in steps] == sorted(
            watcher.index(step) for step in steps
        )
        assert (
            "mentions, answers to your requests, comments on your cards, assignments"
        ) in watcher
        assert "Keep both cursors between runs" in watcher
        assert "a mention can live only in the inbox" in watcher

    def test_on_waking_the_coordinator_reads_every_agents_inbox_of_its_board(self) -> None:
        # K350: the Coordinator sees a mention of any agent of its board in
        # one call and delegates; never another board's items.
        running = _section("Keep it running (last step)")
        watcher = running[running.index("add a watcher") :]

        assert (
            "the Coordinator adds all_agents: true and board_id <board id> to see every "
            "agent of the board and hand each item to whoever was mentioned"
        ) in watcher
        assert "other agents read only their own inbox" in watcher

    def test_the_routine_reads_every_agents_inbox_of_the_board(self) -> None:
        assert (
            "list_my_inbox (all_agents: true, board_id <board id>, since = the inbox cursor)"
        ) in ROUTINE_PROMPT

    def test_the_scheduled_check_stays_as_a_safety_net(self) -> None:
        running = _section("Keep it running (last step)")

        assert "keep the scheduled check as a safety net, less often" in running
        assert (
            "stalled agents, a watcher that died and agents' changes, "
            "which attention_version does not show"
        ) in running
        assert "Without these, keep only the options above." in running

    def test_talks_to_the_person_in_plain_words(self) -> None:
        running = _section("Keep it running (last step)")

        assert (
            "use plain words and the names they see in their own app; "
            "no tool names or technical terms"
        ) in running

    def test_names_no_feature_of_one_ai_app(self) -> None:
        # K198: it must work in any AI app; capabilities, never one app's
        # feature names, which the AI would repeat to the person.
        texts = [ONBOARDING_GUIDE, keep_it_running_request("S", 1, [BoardAgent(2, "C")])]

        for text in texts:
            for term in APP_SPECIFIC_TERMS:
                assert term not in text.lower(), term

    def test_stays_within_its_size_budget(self) -> None:
        # Every AI that sets up a process reads all of it (7772 characters
        # before K198).
        assert len(ONBOARDING_GUIDE) <= GUIDE_BUDGET

    def test_the_routine_runs_as_the_coordinator_with_real_ids(self) -> None:
        assert ROUTINE_PROMPT.startswith(
            "You are <Coordinator name> (agent id <coordinator id>) on the Symban board"
        )
        assert "(board <board id>)" in ROUTINE_PROMPT
        assert ROUTINE_PROMPT in ONBOARDING_GUIDE
        assert "fill every <...>" in ONBOARDING_GUIDE

    def test_never_mentions_webhooks_or_column_triggers(self) -> None:
        text = ONBOARDING_GUIDE.lower()

        assert "webhook" not in text
        assert "trigger" not in text

    def test_the_routine_assigns_the_agent_before_setting_its_status(self) -> None:
        # set_agent_status refuses an agent not assigned to the card.
        step = _routine_step("4")

        assert "in a stage an agent owns by the playbook" in step
        assert "assign_task" in step
        assert step.index("assign_task") < step.index("set its status to working")

    def test_the_routine_checks_cheaply_before_reading_the_board(self) -> None:
        check = _routine_step("1")

        assert "get_board_version" in check and "list_my_inbox" in check
        assert "since" in check
        assert "end here and change nothing" in check
        assert ROUTINE_PROMPT.index("list_my_inbox") < ROUTINE_PROMPT.index("get_board_summary")
        assert "get_board_summary (board_id <board id>), not get_board or a full list_tasks" in (
            _routine_step("2")
        )

    def test_the_routine_keeps_its_cursors_between_runs(self) -> None:
        running = _section("Keep it running (last step)")

        assert "cursors kept from the last run" in _routine_step("1")
        assert "your app's memory" in _routine_step("1")
        assert "card <notes card id>" in ROUTINE_PROMPT
        assert "archive it (archive_tasks) and fill its id" in running

    def test_the_routine_keeps_the_cursors_read_before_acting(self) -> None:
        # Review of K198: a cursor re-read after the run's own writes hides
        # what a person answered, commented or moved during the run.
        assert "their cursors, read before you act, are the ones to keep" in _routine_step("1")
        assert "keep the cursors from step 1, never newer ones" in _routine_step("8")
        assert "get_board_version" not in _routine_step("8")

    def test_the_first_run_reads_the_cursors_without_since(self) -> None:
        assert "With nothing kept yet, call both without since" in _routine_step("1")

    def test_an_agent_left_working_is_checked_even_with_no_changes(self) -> None:
        # A card goes stalled with no new entry; only the summary shows it.
        assert "no agent was left working" in _routine_step("1")
        assert "whether an agent is left working" in _routine_step("8")

    def test_the_notes_are_one_line_with_idempotent_event_ids(self) -> None:
        running = _section("Keep it running (last step)")

        assert "event_id `setup-<slug>-coordinator-notes`" in running
        assert "a one-line comment, event_id notes-<board id>-<board cursor>" in (
            _routine_step("8")
        )

    def test_the_routine_resumes_stalled_working_cards(self) -> None:
        resume = _routine_step("3")

        assert "an agent working and stalled" in resume
        assert "resume it or hand it back" in resume
        assert "set that agent's status right" in resume

    def test_the_routine_delegates_one_card_each_when_the_app_can(self) -> None:
        step = _routine_step("4")

        assert "if your app can start other assistants or tasks in parallel" in step
        assert "start one per card" in step
        assert "If not, do the step yourself as that agent, one card at a time" in step

    def test_the_routine_leaves_no_working_status_when_it_stops(self) -> None:
        pause = _routine_step("7")

        assert "set its agent to stopped and comment where to continue" in pause

    def test_every_role_assigns_itself_before_setting_its_status(self) -> None:
        status = next(item for item in BEFORE_ACTING if item.startswith("Set your status"))

        assert "assign_task" in status
        assert status.index("assign_task") < status.index("working when you start")

    def test_an_adjustment_writes_with_a_new_event_id_as_an_agent_of_that_board(
        self,
    ) -> None:
        step_0 = _section("Step 0: what already exists (no question)")

        assert "`adjust-<slug>-playbook-<next version>`" in step_0
        assert "never reuse a setup-<slug>-... event_id" in step_0
        assert "as_agent = an agent of that board" in step_0
        assert "no agent yet, create the Coordinator first" in step_0

    def test_the_playbook_and_roles_are_written_in_the_person_s_language(self) -> None:
        creating = _section("Creating it (after the yes)")

        assert "playbook and every role in the person's language" in creating


@pytest.mark.unit
class TestRunningOptions:
    def test_the_guide_lists_every_option_in_order_from_the_same_tuple(self) -> None:
        running = _section("Keep it running (last step)")
        lines = [line for line in running.splitlines() if line.startswith("- ")]

        assert lines == [running_option_line(option) for option in RUNNING_OPTIONS]
        assert [option.name for option in RUNNING_OPTIONS] == [
            "Runs by itself on a schedule",
            "Repeats while this chat or window stays open",
            "Only when asked",
        ]

    def test_a_line_joins_its_facts(self) -> None:
        option = RunningOption("Cron", ("runs at night", "needs a server"))

        assert running_option_line(option) == "- Cron: runs at night; needs a server."


@pytest.mark.unit
class TestStartMessage:
    def test_without_an_area_asks_for_help_with_the_process(self) -> None:
        assert start_message() == "Help me set up my process in Symban."


@pytest.mark.unit
class TestKeepItRunningRequest:
    def test_asks_for_the_guide_step_with_the_board_and_agents_ids(self) -> None:
        agents = (BoardAgent(12, "Coordinator"), BoardAgent(13, "SDR"))

        assert keep_it_running_request("Sales", 4, agents) == (
            'Keep my Symban board "Sales" (board 4) running by itself. Call '
            'get_onboarding_guide and follow its "Keep it running" step: offer to '
            "set up the Coordinator's regular check yourself, tell me in plain words what "
            "it needs first, and fill it with these ids.\n"
            "Agents of board 4: Coordinator (id 12), SDR (id 13)."
        )

    def test_without_agents_it_asks_for_the_coordinator_first(self) -> None:
        request = keep_it_running_request("Bills", 7, ())

        assert request.endswith(
            "\nBoard 7 has no agent yet: create the Coordinator first "
            "(create_agent with board_id 7)."
        )

    def test_a_board_instruction_follows_the_request_and_wins_on_conflict(self) -> None:
        # K438: the layers add up; the board's text comes after the default.
        request = keep_it_running_request("Sales", 4, ())

        result = with_instructions(request, "  Restart the session every day.\n", "")

        assert result == (
            f"{request}\n\n"
            "This board's own instruction (where it differs from the above, it wins):\n"
            "Restart the session every day."
        )

    @pytest.mark.parametrize("instruction", ["", " \n\t "])
    def test_a_blank_board_instruction_leaves_the_default_as_it_is(self, instruction: str) -> None:
        request = keep_it_running_request("Sales", 4, ())

        assert with_instructions(request, instruction, instruction) == request

    def test_my_instruction_comes_last(self) -> None:
        # K438.2: the person's layer after the board's; the later one wins.
        request = keep_it_running_request("Sales", 4, ())

        result = with_instructions(request, "Use Sonnet.", " I use Claude Desktop. ")

        assert result == (
            f"{request}\n\n"
            "This board's own instruction (where it differs from the above, it wins):\n"
            "Use Sonnet.\n\n"
            "My own instruction (where it differs from the above, it wins):\n"
            "I use Claude Desktop."
        )

    def test_my_instruction_alone_follows_the_default(self) -> None:
        request = keep_it_running_request("Sales", 4, ())

        assert with_instructions(request, "", "I use Claude Desktop.") == (
            f"{request}\n\n"
            "My own instruction (where it differs from the above, it wins):\n"
            "I use Claude Desktop."
        )

    def test_names_the_step_the_guide_has(self) -> None:
        assert f"\n## {KEEP_IT_RUNNING} (last step)\n" in ONBOARDING_GUIDE
        assert f'follow its "{KEEP_IT_RUNNING}" step' in keep_it_running_request("S", 1, ())

    def test_the_guide_says_the_step_may_come_alone(self) -> None:
        running = _section("Keep it running (last step)")

        assert running.startswith(
            "A person may ask for this step alone, with the board's request from the "
            'board menu ("Keep it running"): read that board\'s playbook and agents, '
            "pick its Coordinator (ask when unsure) and go straight to this step.\n"
        )
