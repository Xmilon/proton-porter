"""“Report a problem”: builds a pre-filled GitHub issue link. The app sends nothing; the browser opens it."""

from __future__ import annotations

import getpass
import platform
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import quote

from . import __version__
from .config import REPO_URL

URL_LIMIT = 7000  # browsers and GitHub cope with more, but some handlers and proxies do not
NOTE = "\n\n[Text shortened to fit the link.]"


def scrub(text: str) -> str:
    """Keep the home folder and the user name out of anything that leaves the app."""
    home = str(Path.home())
    if len(home) > 1:  # a home of "/" would turn every path into "~"
        text = text.replace(home, "~")
    try:
        user = getpass.getuser()
    except (KeyError, OSError):
        user = ""
    if len(user) >= 3:
        text = re.sub(rf"(?<!\w){re.escape(user)}(?!\w)", "<user>", text)
    return text


def distro() -> str:
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return shlex.split(line.partition("=")[2])[0]
    except (OSError, ValueError, IndexError):
        pass
    return "unknown"


def gpu() -> str:
    """The graphics card's name from lspci, e.g. 'NVIDIA Corporation GA104 [GeForce RTX 3070]'."""
    try:
        out = subprocess.run(["lspci", "-mm"], capture_output=True, text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return "unknown"
    for line in out.splitlines():
        try:
            parts = shlex.split(line)
        except ValueError:
            continue
        if len(parts) >= 4 and re.search(r"VGA|3D|Display", parts[1]):
            return f"{parts[2]} {parts[3]}"
    return "unknown"


def system_details(proton: str = "") -> list[tuple[str, str]]:
    """Exactly what “Include system details” adds, as (label, value); the dialog shows it before sending."""
    rows = [("Proton Porter", __version__), ("Distro", distro()), ("Kernel", platform.release()), ("GPU", gpu())]
    if proton:
        rows.append(("Proton of the open game", proton))
    return [(k, scrub(v)) for k, v in rows]


def issue_url(title: str, what: str, details: list[tuple[str, str]] | None = None,
              repo: str = REPO_URL, limit: int = URL_LIMIT) -> str:
    """<repo>/issues/new?title=..&body=.., at most `limit` characters; the text is cut (and says so), the details stay."""
    title, what = scrub(title.strip()), scrub(what.strip())
    tail = scrub("\n\n**System**\n" + "\n".join(f"- {k}: {v}" for k, v in details)) if details else ""
    head = f"{repo}/issues/new?title={quote(title[:200], safe='')}&body="
    url = head + quote(what + tail, safe="")
    cut = what
    while len(url) > limit and cut:
        cut = cut[:int(len(cut) * 0.9)]  # few passes; the text is short
        url = head + quote(cut.rstrip() + NOTE + tail, safe="")
    return url
