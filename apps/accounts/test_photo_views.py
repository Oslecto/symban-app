"""The Account photo (K219.3): a person changes and removes only their own."""

from uuid import UUID

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, override_settings
from pytest_django import DjangoCaptureOnCommitCallbacks

from apps.accounts._photo_helpers import is_square_webp, png
from apps.accounts.usecases import account_photo, change_account_photo
from apps.agents.domain.images import MAX_IMAGE_BYTES
from apps.workspaces.factories import MembershipFactory, UserFactory

ACCOUNT = "/settings/account/"
PHOTO = "/settings/account/photo/"
REMOVE = "/settings/account/photo/remove/"


def _person(first_name: str = "Ana", last_name: str = "Lima") -> User:
    """A person with their workspace, as after their first page."""
    user = UserFactory.create(
        first_name=first_name, last_name=last_name, email=f"{first_name.lower()}@example.com"
    )
    MembershipFactory.create(user=user)
    return user


def _upload(content: bytes, name: str = "me.png") -> SimpleUploadedFile:
    return SimpleUploadedFile(name, content, content_type="image/png")


def _photo_of(user: User) -> UUID | None:
    return account_photo.execute(user.pk).image_id


def _avatar(image_id: UUID | None) -> str:
    return f"/avatars/{image_id}.webp"


def _without_storage() -> dict[str, object]:
    return {k: v for k, v in settings.STORAGES.items() if k != "attachments"}


@pytest.mark.integration
@pytest.mark.django_db
class TestAccountPagePhoto:
    def test_without_a_photo_shows_initials_and_only_the_upload(self, client: Client) -> None:
        client.force_login(_person())

        html = client.get(ACCOUNT).content.decode()

        assert ">Upload photo" in html
        assert 'accept="image/png,image/jpeg,image/webp"' in html
        assert "PNG, JPEG or WebP, up to 2 MB. Cropped to a square." in html
        assert ">Remove photo</button>" not in html
        assert "/avatars/" not in html
        assert ">AL</span>" in html

    def test_with_a_photo_shows_it_in_the_identity_and_the_menu(self, client: Client) -> None:
        ana = _person()
        image_id = change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        client.force_login(ana)

        html = client.get(ACCOUNT).content.decode()

        assert ">Remove photo</button>" in html
        # Identity block and account menu; the name is beside it in both
        # (the menu's summary is labelled with it), so the image is decorative.
        assert html.count(f'src="{_avatar(image_id)}" alt=""') == 2

    def test_the_identity_and_the_menu_use_the_avatar_partial(self, client: Client) -> None:
        # K219.4: one avatar everywhere: round, the photo inside .av-photo.
        ana = _person()
        change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        client.force_login(ana)

        html = client.get(ACCOUNT).content.decode()

        assert html.count("rounded-full text-white av-photo") == 2

    def test_the_menu_shows_the_photo_on_other_pages(self, client: Client) -> None:
        ana = _person()
        image_id = change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        client.force_login(ana)

        html = client.get("/boards/welcome/").content.decode()

        assert f'src="{_avatar(image_id)}"' in html

    def test_without_storage_the_field_is_hidden(self, client: Client) -> None:
        client.force_login(_person())

        with override_settings(STORAGES=_without_storage()):
            html = client.get(ACCOUNT).content.decode()

        assert "Upload photo" not in html
        assert f'action="{PHOTO}"' not in html


@pytest.mark.integration
@pytest.mark.django_db
class TestUploadPhoto:
    def test_upload_sets_the_photo_and_the_avatar_serves_it(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        response = client.post(PHOTO, {"photo": _upload(png())}, follow=True)

        image_id = _photo_of(ana)
        assert image_id is not None
        assert response.redirect_chain == [(ACCOUNT, 302)]
        assert "Your photo was updated." in response.content.decode()
        served = client.get(_avatar(image_id))
        assert served.status_code == 200
        assert is_square_webp(b"".join(served.streaming_content))  # type: ignore[attr-defined] # a FileResponse streams

    def test_replacing_deletes_the_old_file(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ana = _person()
        client.force_login(ana)
        client.post(PHOTO, {"photo": _upload(png())})
        first = _photo_of(ana)

        with django_capture_on_commit_callbacks(execute=True):
            client.post(PHOTO, {"photo": _upload(png(color=(0, 0, 200)))})

        second = _photo_of(ana)
        assert second not in (None, first)
        assert client.get(_avatar(second)).status_code == 200
        assert client.get(_avatar(first)).status_code == 404

    def test_a_posted_user_id_changes_only_the_signed_in_person(self, client: Client) -> None:
        ana, bia = _person(), _person("Bia", "Costa")
        client.force_login(ana)

        client.post(PHOTO, {"photo": _upload(png()), "user_id": bia.pk})

        assert _photo_of(ana) is not None
        assert _photo_of(bia) is None

    def test_an_invalid_file_is_refused_with_the_message(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        response = client.post(PHOTO, {"photo": _upload(b"<svg xmlns='x'/>", "me.svg")})

        html = response.content.decode()
        assert response.status_code == 422
        assert "Use a PNG, JPEG or WebP image." in html
        assert 'role="alert"' in html
        assert "<h1" in html
        assert _photo_of(ana) is None

    def test_an_unreadable_file_is_refused_with_the_message(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        response = client.post(PHOTO, {"photo": _upload(b"\x89PNG\r\n\x1a\n broken")})

        assert response.status_code == 422
        assert "This file is not an image we can read." in response.content.decode()
        assert _photo_of(ana) is None

    def test_an_oversized_file_is_refused_before_it_is_read(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        response = client.post(PHOTO, {"photo": _upload(b"x" * (MAX_IMAGE_BYTES + 1))})

        assert response.status_code == 422
        assert "This image is 2.1 MB. The limit is 2 MB." in response.content.decode()
        assert _photo_of(ana) is None

    def test_no_file_is_refused_with_the_message(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        response = client.post(PHOTO, {})

        assert response.status_code == 422
        assert "Choose an image to upload." in response.content.decode()

    def test_without_storage_it_is_404(self, client: Client) -> None:
        ana = _person()
        client.force_login(ana)

        with override_settings(STORAGES=_without_storage()):
            response = client.post(PHOTO, {"photo": _upload(png())})

        assert response.status_code == 404
        assert _photo_of(ana) is None

    def test_only_posts(self, client: Client) -> None:
        client.force_login(_person())

        assert client.get(PHOTO).status_code == 405

    def test_anonymous_is_sent_to_login(self, client: Client) -> None:
        response = client.post(PHOTO, {"photo": _upload(png())})

        assert (response.status_code, response["Location"]) == (
            302,
            f"/login/?next={PHOTO}",
        )


@pytest.mark.integration
@pytest.mark.django_db
class TestRemovePhoto:
    def test_remove_clears_the_photo_and_its_file(
        self, client: Client, django_capture_on_commit_callbacks: DjangoCaptureOnCommitCallbacks
    ) -> None:
        ana = _person()
        image_id = change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        client.force_login(ana)

        with django_capture_on_commit_callbacks(execute=True):
            response = client.post(REMOVE, follow=True)

        assert response.redirect_chain == [(ACCOUNT, 302)]
        assert "Your photo was removed." in response.content.decode()
        assert _photo_of(ana) is None
        assert client.get(_avatar(image_id)).status_code == 404

    def test_removes_only_the_signed_in_persons_photo(self, client: Client) -> None:
        ana, bia = _person(), _person("Bia", "Costa")
        bias = change_account_photo.execute(bia.membership.workspace_id, bia.pk, png())
        client.force_login(ana)

        client.post(REMOVE, {"user_id": bia.pk})

        assert _photo_of(bia) == bias


@pytest.mark.integration
@pytest.mark.django_db
class TestPhotoAcrossWorkspaces:
    def test_a_photo_is_404_in_another_workspace(self, client: Client) -> None:
        ana = _person()
        image_id = change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        client.force_login(_person("Bia", "Costa"))

        assert client.get(_avatar(image_id)).status_code == 404

    def test_a_member_of_the_same_workspace_sees_it(self, client: Client) -> None:
        ana = _person()
        image_id = change_account_photo.execute(ana.membership.workspace_id, ana.pk, png())
        colleague = MembershipFactory.create(workspace=ana.membership.workspace).user
        client.force_login(colleague)

        assert client.get(_avatar(image_id)).status_code == 200
