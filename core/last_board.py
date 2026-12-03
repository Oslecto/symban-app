from django.http import HttpRequest

# Navigation memory, not business state: which board `/boards/` reopens. It lives in
# the session, so it is per browser and never shared with agents.
LAST_BOARD_SESSION_KEY = "last_board_id"


def remember_board(request: HttpRequest, board_id: int) -> None:
    request.session[LAST_BOARD_SESSION_KEY] = board_id


def last_board_id(request: HttpRequest) -> int | None:
    return request.session.get(LAST_BOARD_SESSION_KEY)
