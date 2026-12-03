import re
from typing import TYPE_CHECKING

import pytest
from django.contrib.auth.models import User
from django.test import Client

from apps.agents.domain.actors import Actor
from apps.agents.factories import AgentFactory
from apps.boards.factories import BoardFactory, a_workspace_with_a_board
from apps.playbooks._playbook_helpers import stored
from apps.playbooks.usecases import update_playbook
from apps.workspaces.factories import MembershipFactory, UserFactory

if TYPE_CHECKING:
    from django.test.client import _MonkeyPatchedWSGIResponse


@pytest.fixture
def person(db: None) -> User:
    return MembershipFactory.create(
        workspace=a_workspace_with_a_board(),
        user=UserFactory.create(first_name="Ana", last_name="Lima"),
    ).user


def _workspace_id(user: User) -> int:
    return user.membership.workspace_id


def _pb(user: User) -> str:
    """The playbook pages of the person's first board (K57.2)."""
    board = user.membership.workspace.boards.order_by("created_at", "id").first()
    assert board is not None
    return f"/b/{board.id}/settings/playbook/"


def _signed_in(client: Client) -> User:
    return User.objects.get(pk=client.session["_auth_user_id"])


def _save(user: User, *texts: str) -> None:
    for text in texts:
        update_playbook.execute(_workspace_id(user), text, actor=Actor.person(user.pk))


def _edit(
    client: Client, content: str, base_version: int, action: str = "save"
) -> "_MonkeyPatchedWSGIResponse":
    data = {"content": content, "base_version": base_version, "action": action}
    return client.post(f"{_pb(_signed_in(client))}edit/", data)


@pytest.mark.integration
@pytest.mark.django_db
class TestAccess:
    @pytest.mark.parametrize(
        "url",
        [
            "/playbook/",
            "/b/1/settings/playbook/",
            "/b/1/settings/playbook/edit/",
            "/b/1/settings/playbook/history/",
            "/b/1/settings/playbook/history/1/",
        ],
    )
    def test_anonymous_is_sent_to_login(self, client: Client, url: str) -> None:
        response = client.get(url)

        assert response.status_code == 302
        assert response["Location"] == f"/login/?next={url}"

    def test_another_workspace_playbook_is_never_shown(self, client: Client, person: User) -> None:
        theirs = MembershipFactory.create(workspace=a_workspace_with_a_board()).user
        _save(theirs, "Their secret rules")
        client.force_login(person)

        assert "Their secret rules" not in client.get(f"{_pb(person)}").content.decode()
        assert "No versions yet." in client.get(f"{_pb(person)}history/").content.decode()
        assert client.get(f"{_pb(person)}history/1/").status_code == 404
        response = client.post(f"{_pb(person)}history/1/restore/", {"base_version": 0})
        assert response.status_code == 404
        assert stored(_workspace_id(person)) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestReadPage:
    def test_an_empty_playbook_invites_to_write_one(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = client.get(f"{_pb(person)}").content.decode()

        assert "No playbook for " in html
        assert f'href="{_pb(person)}edit/"' in html
        assert "Write playbook" in html

    def test_renders_the_current_version_with_who_edited_it(
        self, client: Client, person: User
    ) -> None:
        _save(person, "# Old")
        agent = AgentFactory.create(workspace_id=_workspace_id(person), name="Kanban CEO")
        update_playbook.execute(
            _workspace_id(person), "# Rules\n\n- **one**", actor=Actor.agent(agent.pk)
        )
        client.force_login(person)

        html = client.get(f"{_pb(person)}").content.decode()

        assert "<h4>Rules</h4>" in html  # the K32 renderer, headings under the page's
        assert "<strong>one</strong>" in html
        assert "Version 2" in html
        assert "edited by Kanban CEO" in html
        assert ">Agent</span>" in html
        assert f'href="{_pb(person)}history/"' in html

    def test_injected_html_is_not_rendered(self, client: Client, person: User) -> None:
        _save(person, "<script>alert(1)</script>\n\n[x](javascript:alert(2))")
        client.force_login(person)

        html = client.get(f"{_pb(person)}").content.decode()

        assert "<script>alert(1)" not in html
        assert 'href="javascript' not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestEditPage:
    def test_opens_with_the_current_text_and_its_version(
        self, client: Client, person: User
    ) -> None:
        _save(person, "v1", "# v2")
        client.force_login(person)

        html = client.get(f"{_pb(person)}edit/").content.decode()

        assert 'name="base_version" value="2"' in html
        assert "# v2</textarea>" in html
        assert "inline_edit.js" not in html
        assert "4</span> / 20,000 characters" in html

    def test_saving_creates_the_next_version_by_the_person(
        self, client: Client, person: User
    ) -> None:
        _save(person, "v1")
        client.force_login(person)

        response = _edit(client, "# v2\r\n- one", base_version=1)

        assert response.status_code == 302
        assert response["Location"] == f"{_pb(person)}"
        assert stored(_workspace_id(person))[1] == (2, "# v2\n- one", "person", person.pk, None)
        assert "Playbook saved (version 2)." in client.get(f"{_pb(person)}").content.decode()

    def test_the_same_text_saves_nothing(self, client: Client, person: User) -> None:
        _save(person, "v1")
        client.force_login(person)

        _edit(client, "v1", base_version=1)

        assert len(stored(_workspace_id(person))) == 1
        assert "No changes to save." in client.get(f"{_pb(person)}").content.decode()

    def test_preview_renders_the_text_and_saves_nothing(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = _edit(client, "**bold** draft", base_version=0, action="preview")

        html = response.content.decode()
        assert response.status_code == 200
        assert "<strong>bold</strong> draft" in html
        assert "**bold** draft</textarea>" in html
        assert stored(_workspace_id(person)) == []

    def test_preview_of_a_text_over_the_limit_warns_and_saves_nothing(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = _edit(client, "x" * 20_001, base_version=0, action="preview")

        html = response.content.decode()
        assert response.status_code == 200
        assert "must be at most 20,000 characters. Yours has 20,001, so saving it" in html
        assert 'aria-invalid="true"' in html
        assert stored(_workspace_id(person)) == []

    def test_preview_within_the_limit_warns_nothing(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = _edit(client, "x" * 20_000, base_version=0, action="preview").content.decode()

        assert 'role="alert"' not in html
        assert "aria-invalid" not in html

    def test_a_text_over_the_limit_is_refused_and_kept(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = _edit(client, "x" * 21_340, base_version=0)

        html = response.content.decode()
        assert response.status_code == 422
        assert "must be at most 20,000 characters. Yours has 21,340." in html
        assert 'role="alert"' in html
        assert 'aria-invalid="true"' in html
        assert "x" * 21_340 + "</textarea>" in html
        assert stored(_workspace_id(person)) == []

    def test_a_save_on_a_stale_version_is_refused_and_keeps_the_text(
        self, client: Client, person: User
    ) -> None:
        _save(person, "v1")
        agent = AgentFactory.create(workspace_id=_workspace_id(person), name="Kanban CEO")
        update_playbook.execute(_workspace_id(person), "their v2", actor=Actor.agent(agent.pk))
        client.force_login(person)

        response = _edit(client, "my text", base_version=1)

        html = response.content.decode()
        assert response.status_code == 409
        assert "changed while you were editing (now version 2, by Kanban CEO)" in html
        assert "my text</textarea>" in html
        assert 'name="base_version" value="2"' in html
        assert [row[1] for row in stored(_workspace_id(person))] == ["v1", "their v2"]

    def test_a_form_without_a_base_version_is_a_bad_request(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = client.post(f"{_pb(person)}edit/", {"content": "x", "action": "save"})

        assert response.status_code == 400
        assert stored(_workspace_id(person)) == []


@pytest.mark.integration
@pytest.mark.django_db
class TestHistoryPages:
    def test_lists_versions_newest_first_with_their_changes(
        self, client: Client, person: User
    ) -> None:
        _save(person, "a", "a\nb\nc")
        client.force_login(person)
        client.post(f"{_pb(person)}history/1/restore/", {"base_version": 2})

        html = client.get(f"{_pb(person)}history/").content.decode()

        assert html.index(">Version 3<") < html.index(">Version 2<") < html.index(">Version 1<")
        assert 'aria-label="2 lines added, 0 removed"' in html
        assert "Restored v1" in html
        assert html.count(">Current<") == 1
        assert f'href="{_pb(person)}history/2/"' in html

    def test_pages_older_versions(self, client: Client, person: User) -> None:
        _save(person, *(f"v{n}" for n in range(1, 53)))
        client.force_login(person)

        first = client.get(f"{_pb(person)}history/").content.decode()
        older = client.get(f"{_pb(person)}history/?before=3").content.decode()

        assert ">Version 3<" in first and ">Version 2<" not in first
        assert f'href="{_pb(person)}history/?before=3"' in first
        assert ">Version 2<" in older and ">Version 1<" in older
        assert "Older versions" not in older

    def test_a_version_shows_its_lines_added_and_removed(
        self, client: Client, person: User
    ) -> None:
        _save(person, "# Rules\n- one\n- two", "# Rules\n- ONE\n- two")
        client.force_login(person)

        html = client.get(f"{_pb(person)}history/2/").content.decode()

        assert '<span class="sr-only">Removed: </span>- one' in html
        assert '<span class="sr-only">Added: </span>- ONE' in html
        assert "1 unchanged line</summary>" in html
        assert "Changes against version 1." in html
        assert "Restore this version" not in html  # it is the current one

    def test_the_full_text_tab_renders_the_version(self, client: Client, person: User) -> None:
        _save(person, "**v1**", "v2")
        client.force_login(person)

        html = client.get(f"{_pb(person)}history/1/?view=full").content.decode()

        assert "<strong>v1</strong>" in html
        assert 'name="base_version" value="2"' in html
        assert "Restore this version" in html

    def test_restore_creates_a_new_version_by_the_person(
        self, client: Client, person: User
    ) -> None:
        _save(person, "v1", "v2")
        client.force_login(person)

        response = client.post(f"{_pb(person)}history/1/restore/", {"base_version": 2})

        assert response["Location"] == f"{_pb(person)}"
        assert stored(_workspace_id(person))[2] == (3, "v1", "person", person.pk, 1)
        html = client.get(f"{_pb(person)}").content.decode()
        assert "Restored version 1 as version 3." in html
        assert "restored from version 1 by Ana Lima" in html

    def test_restore_on_a_stale_page_restores_nothing(self, client: Client, person: User) -> None:
        _save(person, "v1", "v2", "v3")
        client.force_login(person)

        response = client.post(f"{_pb(person)}history/1/restore/", {"base_version": 2})

        assert response["Location"] == f"{_pb(person)}history/1/"
        assert len(stored(_workspace_id(person))) == 3
        html = client.get(f"{_pb(person)}history/1/").content.decode()
        assert "changed since you opened this page (now version 3). Nothing was restored." in html

    def test_restoring_the_current_text_says_so(self, client: Client, person: User) -> None:
        _save(person, "v1", "v2", "v1")
        client.force_login(person)

        client.post(f"{_pb(person)}history/1/restore/", {"base_version": 3})

        assert len(stored(_workspace_id(person))) == 3
        html = client.get(f"{_pb(person)}").content.decode()
        assert "Version 1 is already the current text." in html

    def test_a_restore_without_a_base_version_is_a_bad_request(
        self, client: Client, person: User
    ) -> None:
        _save(person, "v1", "v2")
        client.force_login(person)

        assert client.post(f"{_pb(person)}history/1/restore/", {}).status_code == 400


@pytest.mark.integration
@pytest.mark.django_db
class TestPlaybookPerBoard:
    """K57.2: each board has its playbook (in its settings since K409.3);
    the old /playbook/ opens the board asked for or come from, else the
    first."""

    def test_playbook_opens_the_first_board(self, client: Client, person: User) -> None:
        BoardFactory.create(workspace_id=_workspace_id(person), name="Newer")
        client.force_login(person)

        response = client.get("/playbook/")

        assert response.status_code == 302
        assert response["Location"] == _pb(person)

    def test_playbook_opens_the_board_asked_for(self, client: Client, person: User) -> None:
        newer = BoardFactory.create(workspace_id=_workspace_id(person))
        client.force_login(person)

        response = client.get(f"/playbook/?board={newer.id}")

        assert response["Location"] == f"/b/{newer.id}/settings/playbook/"

    def test_playbook_opens_the_board_the_person_came_from(
        self, client: Client, person: User
    ) -> None:
        newer = BoardFactory.create(workspace_id=_workspace_id(person))
        client.force_login(person)

        response = client.get("/playbook/", HTTP_REFERER=f"http://testserver/b/{newer.id}/")

        assert response["Location"] == f"/b/{newer.id}/settings/playbook/"

    def test_a_board_of_another_workspace_or_another_site_falls_back_to_the_first(
        self, client: Client, person: User
    ) -> None:
        foreign = BoardFactory.create()
        newer = BoardFactory.create(workspace_id=_workspace_id(person))
        client.force_login(person)

        asked = client.get(f"/playbook/?board={foreign.id}")
        # Another site's link is not where the person came from on this one.
        elsewhere = client.get("/playbook/", HTTP_REFERER=f"https://evil.example/b/{newer.id}/")

        assert asked["Location"] == elsewhere["Location"] == _pb(person)

    @pytest.mark.parametrize("asked", ["²", "9" * 19])
    def test_a_board_that_is_not_an_id_falls_back_to_the_first(
        self, client: Client, person: User, asked: str
    ) -> None:
        # K192: "²".isdigit() is True and int("²") raised, a 500; 19 digits
        # overflowed the bigint lookup.
        BoardFactory.create(workspace_id=_workspace_id(person))
        client.force_login(person)
        client.raise_request_exception = False

        response = client.get("/playbook/", {"board": asked})

        assert response.status_code == 302
        assert response["Location"] == _pb(person)

    def test_old_sub_pages_open_on_the_first_board(self, client: Client, person: User) -> None:
        client.force_login(person)

        response = client.get("/playbook/history/")

        assert response["Location"] == f"{_pb(person)}history/"

    def test_a_workspace_without_boards_is_told_to_create_one(self, client: Client) -> None:
        person = MembershipFactory.create().user
        client.force_login(person)

        response = client.get("/playbook/", follow=True)

        # /boards/ sends a workspace without boards on to the welcome (K189.3).
        assert response.redirect_chain == [("/boards/", 302), ("/boards/welcome/", 302)]
        assert "Create a board first: the playbook belongs to a board." in (
            response.content.decode()
        )

    def test_another_workspace_board_is_not_found(self, client: Client, person: User) -> None:
        foreign = BoardFactory.create()
        client.force_login(person)

        for page in ("", "edit/", "history/", "history/1/"):
            assert client.get(f"/b/{foreign.id}/settings/playbook/{page}").status_code == 404
        restore = client.post(
            f"/b/{foreign.id}/settings/playbook/history/1/restore/", {"base_version": 0}
        )
        assert restore.status_code == 404

    def test_saving_one_board_leaves_the_other_board_alone(
        self, client: Client, person: User
    ) -> None:
        newer = BoardFactory.create(workspace_id=_workspace_id(person), name="Security")
        _save(person, "kanban v1")
        client.force_login(person)

        response = client.post(
            f"/b/{newer.id}/settings/playbook/edit/",
            {"content": "security v1", "base_version": 0, "action": "save"},
        )

        assert response["Location"] == f"/b/{newer.id}/settings/playbook/"
        assert "security v1" in client.get(f"/b/{newer.id}/settings/playbook/").content.decode()
        html = client.get(_pb(person)).content.decode()
        assert "kanban v1" in html and "security v1" not in html

    def test_the_board_settings_link_to_the_playbook_of_that_board(
        self, client: Client, person: User
    ) -> None:
        # K409.3: the account menu has no Playbook any more; each board's
        # settings index and nav lead to its own.
        newer = BoardFactory.create(workspace_id=_workspace_id(person))
        client.force_login(person)

        index = client.get(f"/b/{newer.id}/settings/").content.decode()
        playbook_page = client.get(f"/b/{newer.id}/settings/playbook/history/").content.decode()

        assert f'href="/b/{newer.id}/settings/playbook/"' in index
        assert f'href="/b/{newer.id}/settings/playbook/"' in playbook_page


@pytest.mark.integration
@pytest.mark.django_db
class TestAiShell:
    """K126 (Design option A): the playbook's look (since K409.3 in the
    board's settings: test_settings_playbook_views.py)."""

    def test_the_read_page_shows_the_text_at_reading_size_in_a_card(
        self, client: Client, person: User
    ) -> None:
        _save(person, "**rules**")
        client.force_login(person)

        html = client.get(_pb(person)).content.decode()

        assert re.search(r'class="md doc-text">\s*<p><strong>rules</strong></p>', html)
        assert "Your AI reads it before it works on a card." in html

    def test_the_editor_opens_on_the_write_tab(self, client: Client, person: User) -> None:
        client.force_login(person)

        html = client.get(f"{_pb(person)}edit/").content.decode()

        assert re.search(
            r'<button type="submit" name="action" value="write"[^>]*aria-pressed="true"', html
        )
        assert re.search(
            r'<button type="submit" name="action" value="preview"[^>]*aria-pressed="false"', html
        )
        assert re.search(r'<div data-pane="write">\s*<label for="doc-content"', html)

    def test_the_preview_tab_hides_the_text_field_and_keeps_its_text(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        html = _edit(client, "**bold**", base_version=0, action="preview").content.decode()

        assert re.search(r'value="preview"[^>]*aria-pressed="true"', html)
        assert re.search(r'<div data-pane="write" hidden>\s*<label for="doc-content"', html)
        assert "**bold**</textarea>" in html
        assert re.search(
            r'<div data-pane="preview" class="[^"]*">\s*<div class="md doc-text"><p><strong>bold</strong></p>',
            html,
        )

    def test_the_write_tab_comes_back_with_the_typed_text_and_saves_nothing(
        self, client: Client, person: User
    ) -> None:
        client.force_login(person)

        response = _edit(client, "draft", base_version=0, action="write")

        html = response.content.decode()
        assert response.status_code == 200
        assert re.search(r'value="write"[^>]*aria-pressed="true"', html)
        assert "draft</textarea>" in html
        assert 'data-pane="preview"' not in html
        assert stored(_workspace_id(person)) == []

    def test_history_rows_look_like_the_agents_rows(self, client: Client, person: User) -> None:
        _save(person, "a", "a\nb")
        client.force_login(person)

        html = client.get(f"{_pb(person)}history/").content.decode()

        assert html.count('class="agent-row"') == 2
        assert ">Version 2<" in html
        assert '<span class="agent-badge agent-badge-current">Current</span>' in html

    def test_older_versions_is_a_secondary_button(self, client: Client, person: User) -> None:
        _save(person, *(f"v{n}" for n in range(1, 53)))
        client.force_login(person)

        html = client.get(f"{_pb(person)}history/").content.decode()

        assert re.search(r'<a href="[^"]*\?before=3" class="ai-btn">Older versions</a>', html)

    def test_the_version_views_are_a_segmented_control(self, client: Client, person: User) -> None:
        _save(person, "v1", "v2")
        client.force_login(person)

        html = client.get(f"{_pb(person)}history/1/").content.decode()

        assert '<nav aria-label="Version views" class="doc-seg">' in html
        assert re.search(r'<a href="[^"]*/history/1/" aria-current="page">Changes</a>', html)
        assert re.search(r'<a href="[^"]*/history/1/\?view=full">Full text</a>', html)
        assert re.search(r'class="ai-btn">Restore this version</button>', html)
