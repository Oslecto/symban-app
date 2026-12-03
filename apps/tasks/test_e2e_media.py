"""Audio and video in the attachment viewer, in a real browser (K311): a
video loads its first frame's metadata in a <video>, and seeking near the
end of an audio file asks /files for that range and gets a 206 from past
the first piece, so a player can jump without reading the whole file."""

import io
import math
import struct
import wave
from collections.abc import Callable
from pathlib import Path

import pytest
from django.conf import settings
from django.contrib.auth.models import User
from playwright.sync_api import Page, Response, expect

from apps.agents.domain.actors import Actor
from apps.tasks._e2e_helpers import a_signed_in_board
from apps.tasks.domain.attachments import MAX_CHUNK_BYTES, UI_MAX_BYTES
from apps.tasks.usecases import add_attachment

pytestmark = [pytest.mark.e2e, pytest.mark.django_db(transaction=True)]

# The home page's tour (VP9 in WebM): a video the bundled Chromium plays,
# unlike H.264 in MP4.
WEBM = Path(settings.BASE_DIR, "core/static/core/home/symban-tour.webm").read_bytes()
WAV_RATE = 44_100
WAV_SECONDS = 30  # 2.6 MB of 16-bit mono: its end is past the first piece


def _wav() -> bytes:
    frames = struct.pack(
        f"<{WAV_RATE}h",
        *(int(4000 * math.sin(2 * math.pi * 440 * i / WAV_RATE)) for i in range(WAV_RATE)),
    )
    out = io.BytesIO()
    with wave.open(out, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(WAV_RATE)
        file.writeframes(frames * WAV_SECONDS)
    return out.getvalue()


def _range_start(response: Response) -> int:
    # "bytes <start>-<end>/<size>"
    return int(response.headers["content-range"].split()[1].split("-")[0])


def _a_late_piece(response: Response) -> bool:
    return (
        "/files/" in response.url
        and response.status == 206
        and _range_start(response) >= MAX_CHUNK_BYTES
    )


LOADED_METADATA = """media => media.readyState >= 1 ? media.duration : new Promise(done =>
    media.addEventListener("loadedmetadata", () => done(media.duration), {once: true}))"""
SEEK_NEAR_THE_END = """media => new Promise(done => {
    media.addEventListener("seeked", () => done(media.currentTime), {once: true});
    media.currentTime = media.duration - 1;
})"""


def test_video_and_audio_play_and_seek_in_the_viewer(
    page: Page, sign_in: Callable[[User], None]
) -> None:
    board = a_signed_in_board(sign_in)
    task_id = board.task("Record the demo")
    for name, content in (("tour.webm", WEBM), ("tone.wav", _wav())):
        add_attachment.execute(
            board.workspace_id,
            task_id,
            name,
            content,
            limit=UI_MAX_BYTES,
            actor=Actor.person(board.user.id),
        )
    page.goto(f"/t/{task_id}/")
    card = page.locator("#task-modal")
    expect(card.locator("#task-modal-title")).to_be_visible()

    card.locator("#attachments").get_by_role("link", name="tour.webm").press("Enter")

    viewer = page.get_by_role("dialog", name="tour.webm")
    expect(viewer).to_be_visible()
    video = viewer.locator("video")
    expect(video).to_have_attribute("preload", "metadata")
    assert video.evaluate(LOADED_METADATA) > 0
    assert video.evaluate("v => [v.videoWidth > 0, v.paused]") == [True, True]  # no autoplay
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")

    page.keyboard.press("ArrowRight")

    viewer = page.get_by_role("dialog", name="tone.wav")
    expect(viewer).to_be_visible()
    audio = viewer.locator("audio")
    duration = audio.evaluate(LOADED_METADATA)
    assert round(duration) == WAV_SECONDS

    with page.expect_response(_a_late_piece) as late:
        position = audio.evaluate(SEEK_NEAR_THE_END)

    assert round(position) == WAV_SECONDS - 1
    assert late.value.headers["content-type"] == "audio/wav"
    assert late.value.headers["accept-ranges"] == "bytes"
