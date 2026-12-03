from apps.workspaces.domain.entities import Person

# Avatar backgrounds behind white initials. Every entry keeps AA contrast
# (>= 4.5:1) with white, pinned by test_people.py. Status colors (ok, wait,
# err) are left out so an avatar never reads as a status.
AVATAR_PALETTE: tuple[str, ...] = (
    "#0369a1",
    "#4338ca",
    "#7c3aed",
    "#be185d",
    "#0f766e",
    "#a21caf",
)


def display_name(first_name: str, last_name: str, username: str) -> str:
    """Full name with whitespace collapsed, or the username when there is none.

    Django requires a username, so the result is never empty.
    """
    full_name = " ".join(f"{first_name} {last_name}".split())
    return full_name or username


def first_name(name: str) -> str:
    """The first word of a display name, where a sentence names someone
    briefly ("Waiting on Ana", K413). `name` must not be blank."""
    return name.split()[0]


def initials(name: str) -> str:
    """First letter of the first and last word ("Ana Maria Example" -> "AE").

    A one-word name gives one letter. `name` must not be blank (see
    display_name).
    """
    words = name.split()
    if len(words) == 1:
        return words[0][0].upper()
    return (words[0][0] + words[-1][0]).upper()


def avatar_color(person_id: int) -> str:
    """Pick the avatar color from the id, so it is stable without storing it."""
    return AVATAR_PALETTE[person_id % len(AVATAR_PALETTE)]


def build_person(person_id: int, first_name: str, last_name: str, username: str) -> Person:
    name = display_name(first_name, last_name, username)
    return Person(
        id=person_id, display_name=name, initials=initials(name), color=avatar_color(person_id)
    )
