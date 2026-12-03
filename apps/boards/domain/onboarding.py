"""The onboarding guide (K148): what an AI connected over MCP follows to set
up a person's process by talking to them. get_onboarding_guide returns it,
with the process models (process_models.py) it proposes from.

Written for the AI, in English like every product text; the AI talks to the
person in their own language. Outgoing webhooks are left out on purpose
(the owner, K148): the process runs from the AI's side, on a schedule."""

from collections.abc import Sequence
from dataclasses import dataclass

from apps.boards.domain.process_models import AreaDraft, ProcessModel
from apps.playbooks.domain.entities import Revision


@dataclass(frozen=True)
class OnboardingGuide:
    guide: str
    areas: tuple[ProcessModel, ...]
    # The drafts of the area asked for, if any.
    area: AreaDraft | None


@dataclass(frozen=True)
class KeepItRunning:
    """What "Keep it running" shows a person for a board (K438): `text`, the
    message to send, is `default` (the generated request) plus the board's
    own instruction and then the person's own. `instruction` and `mine` are
    their current versions (None with none yet; an empty one is a reset to
    the default)."""

    text: str
    default: str
    instruction: Revision | None
    mine: Revision | None = None


@dataclass(frozen=True)
class BoardAgent:
    id: int
    name: str


# The guide's last step. The board menu's shortcut (K148.3) asks the AI for
# it by this name, so both read it from here.
KEEP_IT_RUNNING = "Keep it running"


def keep_it_running_request(board_name: str, board_id: int, agents: Sequence[BoardAgent]) -> str:
    """What a person sends their AI to schedule an existing board's routine
    (the board menu's "Keep it running"): the guide's step, with the real
    ids the AI fills the routine with."""
    ask = (
        f'Keep my Symban board "{board_name}" (board {board_id}) running by itself. '
        f'Call get_onboarding_guide and follow its "{KEEP_IT_RUNNING}" step: offer to '
        "set up the Coordinator's regular check yourself, tell me in plain words what "
        "it needs first, and fill it with these ids."
    )
    if not agents:
        return (
            f"{ask}\nBoard {board_id} has no agent yet: create the Coordinator first "
            f"(create_agent with board_id {board_id})."
        )
    listed = ", ".join(f"{agent.name} (id {agent.id})" for agent in agents)
    return f"{ask}\nAgents of board {board_id}: {listed}."


def with_instructions(request: str, board: str, mine: str) -> str:
    """The request with the board's own "Keep it running" instruction and
    then the person's own (K438), each under its heading. The layers add up
    instead of replacing the default: the default carries the real ids and
    the guide's step, which a custom text would lose. Later text wins on a
    conflict. A blank layer is left out, so with neither the request is
    exactly the default."""
    text = request
    for heading, instruction in (
        ("This board's own instruction", board),
        ("My own instruction", mine),
    ):
        if instruction.strip():
            text += (
                f"\n\n{heading} (where it differs from the above, it wins):\n{instruction.strip()}"
            )
    return text


@dataclass(frozen=True)
class RunningOption:
    """One way to keep a process running from the AI's side (no webhooks,
    K148). Named by what an AI app can do, never by one app's feature
    (K198): the AI maps it to what its own app offers."""

    name: str
    facts: tuple[str, ...]


RUNNING_OPTIONS: tuple[RunningOption, ...] = (
    RunningOption("Runs by itself on a schedule", ("keeps going with the computer off",)),
    RunningOption(
        "Repeats while this chat or window stays open",
        ("stops when it closes or the computer sleeps",),
    ),
    RunningOption(
        "Only when asked",
        (
            "nothing runs alone",
            'the person opens a chat and says "Check my Symban board and do what is waiting"',
        ),
    ),
)


def running_option_line(option: RunningOption) -> str:
    """The option as a line of the guide's "Keep it running" list."""
    return f"- {option.name}: {'; '.join(option.facts)}."


def start_message() -> str:
    """What a person pastes into a new chat to start the setup (the welcome's
    talk screen, K189): the AI asks what they do."""
    return "Help me set up my process in Symban."


# The instructions the AI sets up to run on their own at the end. They run
# as the Coordinator; the AI fills the <...> with the real names and ids.
# K198: a cheap check first, cursors kept between runs, resume after a
# crash, delegate when the app can.
ROUTINE_PROMPT = """\
You are <Coordinator name> (agent id <coordinator id>) on the Symban board \
"<board name>" (board <board id>). Use the Symban tools. Every write with \
as_agent = the id of the agent you act as, and an event_id unique to the action.
1. Check cheaply first. Take the cursors kept from the last run (in your app's \
memory, or the newest comment on card <notes card id>, read with get_task). Call \
get_board_version (board_id <board id>, since = the board cursor) and \
list_my_inbox (all_agents: true, board_id <board id>, since = the inbox cursor); their \
cursors, read before you act, are the ones to keep. With nothing kept yet, call \
both without since and go on. If changes is 0 (1 when it is only your own note), \
the inbox is empty and no agent was left working, end here and change nothing.
2. Read get_board_summary (board_id <board id>), not get_board or a full \
list_tasks; get_task only for a card you act on; get_playbook and \
get_agent_role when needed.
3. Resume after a crash: a card with an agent working and stalled was left half \
done. Read it, resume it or hand it back with a comment, and set that agent's \
status right.
4. For each card in a stage an agent owns by the playbook (<agent name> = id \
<agent id>, ...): if your app can start other assistants or tasks in parallel, \
start one per card with that agent's role, the card and the stage's exit rule, \
and only coordinate (read, delegate, follow up, sum up). If not, do the step \
yourself as that agent, one card at a time. Either way: assign_task the agent if \
it is not assigned (set_agent_status needs it), set its status to working, do \
the step, comment what was done, move the card when the exit rule is met, set it \
to stopped.
5. Then, as <Coordinator name>: follow up on whoever is stuck (an agent working \
with nothing new, a request waiting on a person) with a comment. Before acting \
on a card waiting on a person, read the answer with get_approval_request.
6. Anything that needs a person (see the playbook) becomes a request_approval on \
the card, which stays where it is.
7. If you stop before a card is done, set its agent to stopped and comment \
where to continue.
8. End: keep the cursors from step 1, never newer ones (so what others do \
meanwhile shows next run), and whether an agent is left working, where you \
took them from (on card <notes card id>: a one-line comment, event_id \
notes-<board id>-<board cursor>). Then a short summary: what moved, what waits \
on whom, what is stuck."""

_RUNNING_LINES = "\n".join(running_option_line(option) for option in RUNNING_OPTIONS)

ONBOARDING_GUIDE = f"""\
# Set up a process in Symban

You help a person set up how their work flows in Symban: a board whose stages \
(columns) each have an owner (a person or an AI agent), a goal and an exit rule; \
the AI agents with their roles; and the playbook everyone follows. It works for \
any area: sales, support, finance, hiring, software, anything else.

## How to talk
- Speak the person's language and avoid jargon: say "stage", not "column" or \
"status".
- One question at a time, at most 5 questions, then one confirmation.
- Always propose from the area's model (`areas` below; call \
get_onboarding_guide again with `area` for its details) and ask only for \
corrections. The person never writes from scratch. If they say "you decide", go \
with the model.
- Write nothing before the person says yes to the summary.

## Step 0: what already exists (no question)
Call list_boards.
- No board: go to the questions.
- A board exists: ask "You already have the board X. Do you want to adjust it or \
create a new one?" To adjust: read get_board, get_playbook and list_agents, ask \
only what is missing, show what would change (stages, rules, roles), and apply it \
after a yes with update_playbook and update_agent_role (each a revertible \
version). Write with as_agent = an agent of that board: the \
Coordinator, or any agent list_agents shows on it; with no agent yet, create the \
Coordinator first (create_agent with its board_id). Every adjustment takes a new \
event_id, such as `adjust-<slug>-playbook-<next version>` and \
`adjust-<slug>-role-<agent slug>-<next version>`: never reuse a setup-<slug>-... \
event_id, or the replay of the first version swallows the change. Never remove a stage that has cards without asking where \
they go. For a new one, ask for another name.

## The 5 questions
1. Process and end: "What is the process, in one sentence, and when is an item \
finished?" Infer the area from the answer; ask when unsure.
2. Stages: "For <area> it usually goes A → B → C → D. Should I change, remove or \
add anything?" Keep 3 to 7 stages; suggest merging above that. Each stage \
keeps the model's exit rule, shown in the summary, not asked.
3. Who does each stage: propose a person (by name) or an AI agent (a short name, \
like "SDR" or "Triage") for each stage, and let the person correct it.
4. When to stop and ask: "When should the AI stop and ask you before going on?" \
Propose the model's approval points. These are always added, without asking: \
anything that moves money, deleting anything, contacting anyone outside the team.
5. How it runs: "Should the AI work by itself (every hour, for example) or only \
when you ask?" When by itself, also ask the hours.

## Summary and confirmation
Show a short table: board name; stages with the exit rule of each; who owns each \
stage; the AI agents, the Coordinator included; when the AI asks first; the rules \
for everyone; how it will run. Then ask "May I create it?" and create nothing \
before a yes. When the person changes something, show the summary again.

## The Coordinator
Every process gets one Coordinator agent, for the whole board (not one per \
stage); the person may rename it. It follows up on whoever is stuck, moves cards \
when their exit rule is met, and sums up how things are going. It never does the \
work of a stage. Its role comes in the area's `roles`.

## Creating it (after the yes)
Use these tools, in order. Every event_id is derived from the board's \
name made lowercase with dashes (<slug>), never random, so repeating a call after \
a dropped connection returns the first result, not a duplicate.
1. create_board: name, template = the area's template, event_id \
`setup-<slug>-board`.
2. create_agent for the Coordinator: board_id of the new board, color slate, \
event_id `setup-<slug>-agent-coordinator`. From here on every write uses as_agent \
= the Coordinator's id: writes on a board need an agent of that board.
3. create_agent for each AI agent the person agreed on: the color from its role, \
event_id `setup-<slug>-agent-<agent slug>`.
4. Columns until they are the agreed stages, in the person's language: \
rename_column (renaming again gives the same name), add_column (event_id \
`setup-<slug>-col-<n>`), remove_column, reorder_columns.
5. update_playbook with the area's `playbook`, adjusted to the answers: names of \
the people (replace <person>), stages, approval points. event_id \
`setup-<slug>-playbook-1`.
6. update_agent_role for each agent, the Coordinator included, with its role from \
`roles` adjusted the same way. event_id `setup-<slug>-role-<agent slug>`.
Write the names, the playbook and every role in the person's language (the \
drafts are in English). People who own a stage are named in the playbook, not \
invited. Then tell the person what was created, with the board's link, and offer \
one test card in the first stage (create_task) to watch it flow.

## {KEEP_IT_RUNNING} (last step)
A person may ask for this step alone, with the board's request from the board \
menu ("{KEEP_IT_RUNNING}"): read that board's playbook and agents, pick its \
Coordinator (ask when unsure) and go straight to this step.
An AI only works when something starts it. Find which of these your app can do \
and what each needs (for example a paid plan, or Symban connected to the app):
{_RUNNING_LINES}
Then offer to set it up yourself: "Do you want me to set it up now, so it runs by \
itself?" With a yes, set up the instructions below with the real names and ids \
(from create_board and create_agent). Keep the cursors in your app's memory if it \
lasts between runs; if not, create a card "Coordinator notes" (create_task, \
event_id `setup-<slug>-coordinator-notes`), archive it (archive_tasks) and fill its id. Never say it is set up unless your app \
confirmed it, and never promise it reacts the moment something changes. Only when \
you cannot set it up, give the instructions below as text to paste into their AI app.
If your app can also run a script in the background and wake you when it prints \
a line, add a watcher, so a person's or an integration's action wakes the \
Coordinator in under a minute. Read the board's watch_url from get_board_version; \
it is a password: never put it in a card, a comment or the chat, and if it leaks \
rotate it (update_board rotate_watch_url). The script reads it every 15 seconds \
(at most 6 calls a minute), fails on an answer without attention_version, and \
prints that version and ends only when it changed and then stayed the same for 30 \
seconds, so a burst of edits wakes you once. On waking, in this order: 1. start the \
watcher again from the version it printed, before you run the instructions below, so \
an action during the run is not lost; 2. list_my_inbox since the inbox cursor \
(mentions, answers to your requests, comments on your cards, assignments); the \
Coordinator adds all_agents: true and board_id <board id> to see every agent of \
the board and hand each item to whoever was mentioned (other agents read only \
their own inbox); 3. \
list_changes since the board cursor. Keep both cursors between runs: a mention can \
live only in the inbox. Even then, keep the scheduled check as a safety net, less often: \
it catches stalled agents, a watcher that died and agents' changes, which \
attention_version does not show. Without these, keep only the options above.
When you explain this to the person, use plain words and the names they see in \
their own app; no tool names or technical terms. Remind them: what needs a \
person shows as "Waiting on you".

Instructions for each run (fill every <...>):
```
{ROUTINE_PROMPT}
```
"""
