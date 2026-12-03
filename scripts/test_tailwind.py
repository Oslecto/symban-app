"""Tests for the Tailwind build script (K90.2): which pinned CLI a machine
gets, and that a download is run only when its sha256 is the pinned one.
No network: the download is replaced at its one function."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from scripts import tailwind

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    ("system", "machine", "name"),
    [
        ("Darwin", "arm64", "macos-arm64"),
        ("Darwin", "x86_64", "macos-x64"),
        ("Linux", "x86_64", "linux-x64"),
        ("Linux", "aarch64", "linux-arm64"),
    ],
)
def test_platform_name(system: str, machine: str, name: str) -> None:
    assert tailwind.platform_name(system, machine) == name


def test_refuses_a_platform_without_a_pinned_cli() -> None:
    with pytest.raises(tailwind.TailwindError, match="No pinned Tailwind CLI for Linux/armv7l"):
        tailwind.platform_name("Linux", "armv7l")


def _pin(monkeypatch: pytest.MonkeyPatch, content: bytes) -> None:
    monkeypatch.setitem(tailwind.SHA256, "linux-x64", hashlib.sha256(content).hexdigest())


def test_downloads_the_pinned_cli_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _pin(monkeypatch, b"the cli")
    urls: list[str] = []

    def download(url: str, to: Path) -> None:
        urls.append(url)
        to.write_bytes(b"the cli")

    monkeypatch.setattr(tailwind, "_download", download)

    first = tailwind.cli("linux-x64", cache=tmp_path)
    second = tailwind.cli("linux-x64", cache=tmp_path)

    assert first == second == tmp_path / f"tailwindcss-{tailwind.VERSION}-linux-x64"
    assert first.read_bytes() == b"the cli"
    assert first.stat().st_mode & 0o111
    assert urls == [
        f"https://github.com/tailwindlabs/tailwindcss/releases/download/v{tailwind.VERSION}/tailwindcss-linux-x64"
    ]


def test_refuses_a_download_with_another_sha256(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pin(monkeypatch, b"the cli")
    monkeypatch.setattr(tailwind, "_download", lambda url, to: to.write_bytes(b"tampered"))

    with pytest.raises(tailwind.TailwindError, match="refusing to run it"):
        tailwind.cli("linux-x64", cache=tmp_path)

    assert list(tmp_path.iterdir()) == []


def test_replaces_a_cached_cli_that_changed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _pin(monkeypatch, b"the cli")
    cached = tmp_path / f"tailwindcss-{tailwind.VERSION}-linux-x64"
    cached.write_bytes(b"tampered")
    monkeypatch.setattr(tailwind, "_download", lambda url, to: to.write_bytes(b"the cli"))

    assert tailwind.cli("linux-x64", cache=tmp_path).read_bytes() == b"the cli"


def test_build_runs_once_and_watch_watches() -> None:
    binary = Path("/cache/tailwindcss")
    common = [
        "/cache/tailwindcss",
        "-c",
        str(tailwind.ROOT / "tailwind.config.js"),
        "-i",
        str(tailwind.ROOT / "core" / "tailwind" / "input.css"),
        "-o",
        str(tailwind.ROOT / "core" / "static" / "css" / "tailwind.css"),
    ]

    assert tailwind.command(binary, "build") == common
    assert tailwind.command(binary, "watch") == [*common, "--watch"]


def test_usage_without_a_known_command(capsys: pytest.CaptureFixture[str]) -> None:
    assert tailwind.main(["deploy"]) == 2
    assert "scripts/tailwind.py build" in capsys.readouterr().out
