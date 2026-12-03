"""Build the app's Tailwind CSS with the pinned standalone Tailwind CLI (K90.2).

    uv run python scripts/tailwind.py build    # once (Docker, e2e)
    uv run python scripts/tailwind.py watch    # dev: rebuild on every save

Reads tailwind.config.js and core/tailwind/input.css and writes
core/static/css/tailwind.css, which base.html links and which is not in git.
The CLI is the single binary Tailwind publishes per platform (no Node), pinned
by version and sha256 below and kept in .cache/tailwind/. A download whose
sha256 differs is refused and never run. The Dockerfile runs `build` before
collectstatic, so the image needs no Node either.

Upgrading: change VERSION and every SHA256 (the release's sha256sums.txt),
build, and compare the pages before and after.
"""

from __future__ import annotations

import hashlib
import os
import platform
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

VERSION = "3.4.17"
# https://github.com/tailwindlabs/tailwindcss/releases/download/v3.4.17/sha256sums.txt
SHA256 = {
    "linux-arm64": "69b1378b8133192d7d2feb12a116fa12d035594f58db3eff215879e4ad8cf39b",  # pragma: allowlist secret
    "linux-x64": "7d24f7fa191d2193b78cd5f5a42a6093e14409521908529f42d80b11fde1f1d4",  # pragma: allowlist secret
    "macos-arm64": "a1d0c7985759accca0bf12e51ac1dcbf0f6cf2fffb62e6e0f62d091c477a10a3",  # pragma: allowlist secret
    "macos-x64": "6cbdad74be776c087ffa5e9a057512c54898f9fe8828d3362212dfe32fc933a3",  # pragma: allowlist secret
}
URL = "https://github.com/tailwindlabs/tailwindcss/releases/download/v{version}/tailwindcss-{name}"

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / ".cache" / "tailwind"
CONFIG = ROOT / "tailwind.config.js"
INPUT = ROOT / "core" / "tailwind" / "input.css"
OUTPUT = ROOT / "core" / "static" / "css" / "tailwind.css"

_SYSTEMS = {"Darwin": "macos", "Linux": "linux"}
_MACHINES = {"arm64": "arm64", "aarch64": "arm64", "x86_64": "x64", "AMD64": "x64"}


class TailwindError(Exception):
    """The CLI cannot be had for this machine, or its download is not the pinned one."""


def platform_name(system: str, machine: str) -> str:
    name = f"{_SYSTEMS.get(system, system)}-{_MACHINES.get(machine, machine)}"
    if name not in SHA256:
        raise TailwindError(
            f"No pinned Tailwind CLI for {system}/{machine}; pinned: {', '.join(sorted(SHA256))}."
        )
    return name


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _download(url: str, to: Path) -> None:
    with urllib.request.urlopen(url, timeout=120) as response:
        to.write_bytes(response.read())


def cli(name: str, cache: Path = CACHE) -> Path:
    """The pinned CLI for `name`, downloaded once and checked every time."""
    path = cache / f"tailwindcss-{VERSION}-{name}"
    if path.exists() and _sha256(path) == SHA256[name]:
        return path
    cache.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=cache)
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        _download(URL.format(version=VERSION, name=name), tmp)
        digest = _sha256(tmp)
        if digest != SHA256[name]:
            raise TailwindError(
                f"Tailwind CLI {VERSION} ({name}) has sha256 {digest}, expected {SHA256[name]}: "
                "refusing to run it. Check the release's sha256sums.txt before changing SHA256."
            )
        tmp.chmod(0o755)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def command(binary: Path, mode: str) -> list[str]:
    base = [str(binary), "-c", str(CONFIG), "-i", str(INPUT), "-o", str(OUTPUT)]
    # Not --minify: the minifier rewrites some values, and one of them moved a
    # card's shadow edge by 1/255 on the account page against the Play CDN's
    # output (K90.2 screenshots). WhiteNoise serves it compressed anyway.
    return base if mode == "build" else [*base, "--watch"]


def main(argv: list[str]) -> int:
    if argv not in (["build"], ["watch"]):
        print(__doc__)
        return 2
    try:
        binary = cli(platform_name(platform.system(), platform.machine()))
    except TailwindError as error:
        print(error, file=sys.stderr)
        return 1
    return subprocess.run(command(binary, argv[0]), cwd=ROOT, check=False).returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
