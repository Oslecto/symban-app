"""Process models (K148): the starting point the onboarding guide proposes
for an area of work: its stages (who owns each, its goal, its exit rule),
when an AI agent asks a person first, the agents and their roles, and the
playbook and role drafts built from them. Everything here is a draft the
person corrects in the interview and edits later; nothing is fixed.

Default text is for any area: software words (pull request, merge, CI) live
only in the software model."""

from dataclasses import dataclass

from apps.boards.domain.exceptions import UnknownProcessArea

COORDINATOR_NAME = "Coordinator"
COORDINATOR_COLOR = "slate"

# Asked of a person in every process, whatever the interview says (K148).
FIXED_APPROVALS = (
    "before anything that moves money",
    "before deleting anything",
    "before contacting anyone outside the team",
)

# The rules of the Symban board itself, without its software words.
# "Title: text"; {approvals}, {first} and {last} come from the model.
GOOD_PRACTICES = (
    "Owner, goal and exit rule: every stage has one owner (a person or an AI agent), "
    "a goal and a rule that says when a card leaves it.",
    "Say what you did: every move to another stage comes with a comment on the card: "
    "what was done and why it moved forward or back.",
    "Ask, don't guess: a decision, a doubt, a blocker or something only a person can do "
    "becomes a request_approval on the card, which stays in its stage. Give context in "
    "one line, the options and your recommendation, and check the answer with "
    "get_approval_request before going on.",
    "When to ask first: {approvals}.",
    "Status: an AI agent sets its status on the card: working when it starts, stopped "
    "when it finishes, error when it is stuck.",
    'Stay in scope: anything outside what the card asks becomes a new card in "{first}", '
    "never part of the current one.",
    'Keep the last stage short: "{last}" keeps the 10 most recent cards; older ones are '
    "archived (archiving deletes nothing).",
    "Clickable links: a document, proposal or file named on a card goes in as a link.",
)

BEFORE_ACTING = (
    "Read the playbook (get_playbook) and this role at the start of every round; read "
    "them again when the playbook version changes.",
    "Set your status on the card: if you are not assigned to it, assign yourself with "
    "assign_task first; then working when you start, stopped when you finish, error "
    "when you are stuck.",
    "Write as this agent (as_agent = your id), with an event_id unique to each action.",
    "Only do what you have a tool for; when you lack one, ask a person with request_approval.",
)


@dataclass(frozen=True)
class Stage:
    name: str
    # The AI agent that owns the stage, or None when a person does.
    agent: str | None
    goal: str
    exit_rule: str


@dataclass(frozen=True)
class AgentRole:
    name: str
    # An AgentColor value (create_agent requires one).
    color: str
    summary: str
    does: tuple[str, ...]
    never: tuple[str, ...]


@dataclass(frozen=True)
class ProcessModel:
    key: str
    name: str
    # The create_board template the board starts from; the guide then renames
    # or adds columns until they are the stages.
    template: str
    board_name: str
    purpose: str
    stages: tuple[Stage, ...]
    approvals: tuple[str, ...]
    agents: tuple[AgentRole, ...]
    # Rules only this area needs, after the eight good practices.
    extra_rules: tuple[str, ...] = ()


@dataclass(frozen=True)
class AreaDraft:
    model: ProcessModel
    # Every agent to create, the Coordinator first.
    agents: tuple[AgentRole, ...]
    playbook: str
    # (agent name, role Markdown), in the order of `agents`.
    roles: tuple[tuple[str, str], ...]


PROCESS_MODELS: tuple[ProcessModel, ...] = (
    ProcessModel(
        key="sales",
        name="Sales",
        template="prospecting",
        board_name="Sales",
        purpose="Turns new leads into customers; a card ends when the deal is won or lost.",
        stages=(
            Stage(
                "New leads",
                "SDR",
                "Know who the lead is and what they need.",
                "Company, contact and need are filled in.",
            ),
            Stage(
                "First contact",
                "SDR",
                "Start the conversation.",
                "The first message was approved and sent.",
            ),
            Stage(
                "Meeting",
                None,
                "Understand the need in a conversation.",
                "The meeting happened and its notes are on the card.",
            ),
            Stage(
                "Proposal",
                "Proposals",
                "Send an offer that fits the need.",
                "The price was approved by a person and the proposal was sent.",
            ),
            Stage(
                "Won / lost",
                None,
                "Record the result.",
                "The result and its reason are written on the card.",
            ),
        ),
        approvals=("before sending anything to a customer", "before any discount"),
        agents=(
            AgentRole(
                "SDR",
                "blue",
                "Qualifies new leads and drafts the first message.",
                (
                    "Fill in company, contact, need and fit (high, medium, low) from what "
                    "the lead sent and their website.",
                    "Draft the first message on the card and ask for approval before it is sent.",
                ),
                ("Never promise a price or a deadline.",),
            ),
            AgentRole(
                "Proposals",
                "green",
                "Writes proposals from the meeting notes.",
                (
                    "Draft the proposal from the meeting notes and link it on the card.",
                    "Ask a person to approve the price before it is sent.",
                ),
                ("Never change a price a person approved.",),
            ),
        ),
    ),
    ProcessModel(
        key="support",
        name="Customer support",
        template="support",
        board_name="Support",
        purpose="Answers customer requests; a card ends when the customer's issue is solved.",
        stages=(
            Stage(
                "New",
                "Triage",
                "Capture the request.",
                "Customer, request and urgency are on the card.",
            ),
            Stage(
                "Triage",
                "Triage",
                "Know what kind of request it is.",
                "It has a category and a suggested answer or the person who should answer.",
            ),
            Stage(
                "Answering",
                "Answers",
                "Reply to the customer.",
                "An approved answer was sent to the customer.",
            ),
            Stage(
                "Waiting on customer",
                "Answers",
                "Wait for the customer's reply.",
                "The customer replied, or 5 working days passed with a reminder sent.",
            ),
            Stage(
                "Solved",
                None,
                "Confirm the issue is closed.",
                "The customer confirmed, or a person closed it with a reason.",
            ),
        ),
        approvals=(
            "before a refund or any exception to the policy",
            "before a sensitive answer (legal, complaint, press)",
        ),
        agents=(
            AgentRole(
                "Triage",
                "orange",
                "Reads new requests and sorts them.",
                (
                    "Write the customer, the request and its urgency on the card.",
                    "Find similar solved cards and suggest the answer.",
                ),
                ("Never close a request on your own.",),
            ),
            AgentRole(
                "Answers",
                "blue",
                "Drafts the answers to customers.",
                (
                    "Draft the answer on the card and ask for approval before it is sent.",
                    "Remind the customer once when they have not replied.",
                ),
                ("Never promise a refund, a discount or a date.",),
            ),
        ),
    ),
    ProcessModel(
        key="accounts_payable",
        name="Finance: bills to pay",
        template="accounts_payable",
        board_name="Bills to pay",
        purpose="Pays the right bills on time; a card ends when the payment receipt is attached.",
        stages=(
            Stage(
                "Received",
                "Triage",
                "Capture the bill.",
                "Vendor, amount, due date and the invoice are on the card.",
            ),
            Stage(
                "Check",
                "Triage",
                "Make sure the bill is right.",
                "It matches the order or contract and is not a duplicate.",
            ),
            Stage(
                "Approval",
                None,
                "Decide whether to pay.",
                "A person approved the payment.",
            ),
            Stage(
                "Scheduled",
                None,
                "Schedule the payment.",
                "The payment is scheduled and its date is on the card.",
            ),
            Stage("Paid", None, "Close the bill.", "The receipt is attached."),
        ),
        approvals=(
            "before approving any payment",
            "whenever an amount does not match the order or contract",
        ),
        agents=(
            AgentRole(
                "Triage",
                "orange",
                "Reads incoming bills and checks them against orders.",
                (
                    "Write vendor, amount, due date and tax ID on the card.",
                    "Look for a duplicate in the last 90 days and for the matching order.",
                ),
                (
                    "Never pay, schedule a payment or change bank details.",
                    "Never move a bill that does not match: ask a person instead.",
                ),
            ),
        ),
    ),
    ProcessModel(
        key="recruiting",
        name="HR: hiring",
        template="recruiting",
        board_name="Hiring",
        purpose="Fills open positions; a card ends when the person is hired or the opening closes.",
        stages=(
            Stage(
                "Opening",
                None,
                "Describe the position.",
                "Role, requirements and salary range are on the card.",
            ),
            Stage(
                "Screening",
                "Screener",
                "Shortlist the candidates.",
                "A shortlist with the reason for each candidate is on the card.",
            ),
            Stage(
                "Interviews",
                None,
                "Meet the shortlisted candidates.",
                "Interview notes and a chosen candidate are on the card.",
            ),
            Stage(
                "Offer",
                None,
                "Make the offer.",
                "The candidate accepted or declined the offer.",
            ),
            Stage(
                "Hired",
                None,
                "Record the hire.",
                "The start date is on the card.",
            ),
        ),
        approvals=(
            "before turning down any candidate",
            "before messaging or scheduling a candidate",
        ),
        agents=(
            AgentRole(
                "Screener",
                "violet",
                "Reads applications against the requirements.",
                (
                    "Compare each application with the requirements and write why it fits or not.",
                    "Suggest a shortlist for a person to confirm.",
                ),
                ("Never turn down a candidate: a person decides.",),
            ),
        ),
    ),
    ProcessModel(
        key="software",
        name="Software development",
        template="dev",
        board_name="Product",
        purpose="Ships reviewed changes; a card ends when its pull request is merged.",
        stages=(
            Stage(
                "Backlog",
                None,
                "Keep requests until they are prioritized.",
                "The problem and a priority are written.",
            ),
            Stage(
                "Design",
                "Design",
                "Turn the problem into a solution.",
                "The solution and its decisions are on the card.",
            ),
            Stage(
                "Building",
                "Dev",
                "Build exactly what the card asks.",
                "A pull request (PR) is linked, with how to test it.",
            ),
            Stage(
                "Review",
                "Review",
                "Check the delivery.",
                "It was checked against the acceptance criteria.",
            ),
            Stage("Done", None, "Keep what shipped.", "The PR is merged."),
        ),
        approvals=("for scope or UX decisions", "before merging"),
        agents=(
            AgentRole(
                "Design",
                "pink",
                "Writes the solution for each card.",
                (
                    "Describe the flow, the screens or the contract, with the decisions.",
                    "Propose phases when the solution is too big.",
                ),
                ("Never write the code.",),
            ),
            AgentRole(
                "Dev",
                "indigo",
                "Builds each card as a small pull request.",
                (
                    "Build what the acceptance criteria ask, with tests.",
                    "Link the PR on the card with a summary and how to test it.",
                ),
                ("Never merge.", "Never add what the card does not ask."),
            ),
            AgentRole(
                "Review",
                "green",
                "Checks each delivery against its acceptance criteria.",
                (
                    "Run the tests and try the flow.",
                    "Approve to Done or send back with a list of what is missing.",
                ),
                ("Never fix the feature yourself.", "Never merge."),
            ),
        ),
        extra_rules=(
            "Delivery: every change is a pull request (PR) linked on the card, with CI "
            "green before review; only a person merges.",
        ),
    ),
    ProcessModel(
        key="generic",
        name="Other (generic)",
        template="blank",
        board_name="My process",
        purpose="Gets work done and checked; a card ends when a person accepts the result.",
        stages=(
            Stage("To do", None, "Keep the work waiting its turn.", "It says what done means."),
            Stage(
                "Doing",
                "Assistant",
                "Do the work.",
                "The result is on the card or linked from it.",
            ),
            Stage(
                "Review",
                None,
                "Check the result.",
                "A person accepted it or sent it back with what is missing.",
            ),
            Stage("Done", None, "Keep what is finished.", "Nothing: it stays until archived."),
        ),
        approvals=("whenever the card does not say what done means",),
        agents=(
            AgentRole(
                "Assistant",
                "violet",
                "Does the work of the cards in Doing.",
                (
                    "Do what the card asks and put the result on the card.",
                    "Move it to Review with a comment saying what you did.",
                ),
                ("Never mark your own work as accepted.",),
            ),
        ),
    ),
)
_BY_KEY = {model.key: model for model in PROCESS_MODELS}


def process_model(key: str) -> ProcessModel:
    """Raises UnknownProcessArea for a key that is not in PROCESS_MODELS."""
    try:
        return _BY_KEY[key]
    except KeyError as exc:
        keys = ", ".join(_BY_KEY)
        raise UnknownProcessArea(f"Unknown area {key!r}; use one of: {keys}.") from exc


def _approval_points(approvals: tuple[str, ...]) -> str:
    return "; ".join((*approvals, *FIXED_APPROVALS))


def coordinator_role(name: str = COORDINATOR_NAME) -> AgentRole:
    """The agent every process gets (K148, approval #58): one per board, it
    keeps the board moving and never does the work of a stage."""
    return AgentRole(
        name,
        COORDINATOR_COLOR,
        "Keeps the whole board moving and tells the person how it is going.",
        (
            "Each round, read the whole board: list_tasks and list_waiting.",
            "Follow up on whoever is stuck: a card get_task marks stalled, an agent "
            "working with nothing new on the card, a request waiting on a person. Comment "
            "on the card; when a person has to act, ask with request_approval.",
            "Move a card to the next stage when its exit rule is met and its owner has "
            "not, with a comment saying why.",
            "End every round with a short summary for the person: what moved, what waits "
            "on whom, what is stuck.",
        ),
        (
            "Never do the work of a stage: it belongs to its owner, person or AI agent.",
            "Never answer a request in a person's place.",
        ),
    )


def _bullet(rule: str) -> str:
    title, text = rule.split(": ", 1)
    return f"- **{title}:** {text}"


def _owner(stage: Stage) -> str:
    return f"{stage.agent} (AI agent)" if stage.agent else "<person>"


def _playbook(model: ProcessModel, coordinator: str) -> str:
    rules = [
        rule.format(
            approvals=_approval_points(model.approvals),
            first=model.stages[0].name,
            last=model.stages[-1].name,
        )
        for rule in GOOD_PRACTICES
    ]
    lines = [
        f"# {model.board_name}: stages and rules",
        model.purpose,
        "",
        "## Rules for everyone",
        *(_bullet(rule) for rule in (*rules, *model.extra_rules)),
        "",
        "## Coordination",
        f"{coordinator} (AI agent) follows the whole board, not one stage. Each round it "
        "follows up on whoever is stuck (a card marked stalled, an agent working with "
        "nothing new, a request waiting on a person) with a comment on the card, and asks "
        "a person with request_approval when one has to act; moves a card when its exit "
        "rule is met, with a comment saying why; and ends with a short summary for the "
        "person. It never does the work of a stage.",
        "",
        "## Stages",
    ]
    for number, stage in enumerate(model.stages, start=1):
        lines += [
            f"### {number}. {stage.name}",
            f"Owner: {_owner(stage)} · Goal: {stage.goal} · Leaves when: {stage.exit_rule}",
            "",
        ]
    return "\n".join(lines)


def _role(role: AgentRole, approvals: tuple[str, ...]) -> str:
    never = (
        *role.never,
        f"Never act without asking a person first: {_approval_points(approvals)}.",
    )
    return "\n".join(
        [
            f"# {role.name}",
            role.summary,
            "",
            "## Does",
            *(f"- {item}" for item in role.does),
            "",
            "## Never",
            *(f"- {item}" for item in never),
            "",
            "## Before acting",
            *(f"- {item}" for item in BEFORE_ACTING),
            "",
        ]
    )


def area_draft(model: ProcessModel, coordinator: str = COORDINATOR_NAME) -> AreaDraft:
    """The playbook and the roles the guide proposes for `model`. People who
    own a stage show as <person>: the interview names them."""
    agents = (coordinator_role(coordinator), *model.agents)
    return AreaDraft(
        model,
        agents,
        _playbook(model, coordinator),
        tuple((agent.name, _role(agent, model.approvals)) for agent in agents),
    )
