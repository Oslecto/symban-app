"""The steps to add Symban to each AI app, shown by the "Connect an AI app"
assistant (K121.3, agents/_connect_wizard.html).

Kept here, in one place, because the vendors move their menus (K121 Design,
decision 4): when a menu changes, only this file does. Each `steps` is a
Markdown ordered list, rendered by the `markdown` filter; **bold** names a
button or menu as the app shows it, *italics* what the person types into it.
Everything else is Symban's own words, plain for any team (K189.3): no MCP,
connector or server outside a button's name. Checked against each vendor's docs on
2026-11-08 (sources in the K121 card, Design part 2/2).
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AppPlace:
    """Where an app is used, with its own steps. Most apps have one place;
    Grok has two (grok.com and Grok Bot), picked on the second step."""

    key: str
    name: str  # how the steps call the app: "In <name>", "If <name> asks..."
    steps: str  # Markdown ordered list
    note: str = ""  # plan or admin limits, shown under the steps
    label: str = ""  # the pick between places; only for an app with several


@dataclass(frozen=True)
class ConnectApp:
    key: str
    name: str  # the choice on the first step
    summary: str  # the line under the choice
    target: str  # "Add Symban to <target>"
    places: tuple[AppPlace, ...]


CONNECT_APPS: tuple[ConnectApp, ...] = (
    ConnectApp(
        key="claude",
        name="Claude",
        summary="The Claude app or claude.ai.",
        target="Claude",
        places=(
            AppPlace(
                key="claude-app",
                name="Claude",
                steps=(
                    "1. Open **Customize**, then **Connectors**.\n"
                    "2. Click **+ Add**, then **Add custom connector**.\n"
                    "3. Name it Symban, paste the address and continue."
                    " Keep sign-in on and click **Add**.\n"
                ),
                note=(
                    "Works on every Claude plan (Free allows one app added this way)."
                    " On Team and Enterprise, an owner adds Symban first in Organization"
                    " settings, then each person connects."
                ),
            ),
        ),
    ),
    ConnectApp(
        key="chatgpt",
        name="ChatGPT",
        summary="chatgpt.com. Some plans can only read your boards.",
        target="ChatGPT",
        places=(
            AppPlace(
                key="chatgpt-app",
                name="ChatGPT",
                steps=(
                    "1. Open **Plugins** (chatgpt.com/plugins), click **+**,"
                    " then **Add custom MCP server**.\n"
                    "2. Name it Symban. Under Connection, choose **Public endpoint**"
                    " and paste the address. If asked how to sign in, choose **OAuth**.\n"
                    "3. Accept the warning (**I understand and want to continue**),"
                    " then click **Create as a plugin**.\n"
                ),
                # Decision 5: say it up front, so a read-only plan is no surprise.
                note=(
                    "To update cards, ChatGPT needs a Business, Enterprise or Edu plan,"
                    " and an admin may have to allow apps added this way. On other plans"
                    " ChatGPT may only read your boards, not change them."
                ),
            ),
        ),
    ),
    ConnectApp(
        key="grok",
        name="Grok",
        summary="grok.com or Grok Bot.",
        target="Grok",
        places=(
            AppPlace(
                key="grok-com",
                name="Grok",
                steps=(
                    "1. Open **grok.com/connectors**.\n"
                    "2. Click **New Connector**, then **Custom**.\n"
                    "3. Paste the address and sign in when Grok asks.\n"
                ),
                note=(
                    "On Grok Business and Enterprise, an admin adds Symban first"
                    " in the xAI console; then each person connects it."
                ),
                label="grok.com",
            ),
            # Grok Bot has no form for a URL: the person asks the bot.
            AppPlace(
                key="grok-bot",
                name="Grok Bot",
                steps=(
                    "1. In a Grok Bot chat, ask: *Add the MCP server at* and paste the address.\n"
                    "2. When a **Connect** card shows up, click it and sign in.\n"
                    "3. Check that Symban is listed under **Installed** in **Connect apps**.\n"
                ),
                note="In a team, Grok Bot can only use the apps your admin allowed for the team.",
                label="Grok Bot",
            ),
        ),
    ),
    ConnectApp(
        key="other",
        name="Another AI app",
        summary="Any app where you can add Symban by its address.",
        target="your app",
        places=(
            AppPlace(
                key="other-app",
                name="your app",
                steps=(
                    "1. Look in its settings for **Add connector** or **Add MCP server**.\n"
                    "2. Paste the address and save.\n"
                    "3. Sign in when the app asks.\n"
                    # K323.2: the public repository's installer adds Symban to
                    # these three in one command. A paragraph after the list,
                    # so it is no fourth step.
                    "\n"
                    "Using Claude Code, Codex or Cursor? One command adds Symban to them:"
                    " see [github.com/Oslecto/symban](https://github.com/Oslecto/symban).\n"
                ),
            ),
        ),
    ),
)
