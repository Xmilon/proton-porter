"""Repack installers (FitGirl, DODI and similar): a setup.exe plus .bin archives.

These can't be unpacked directly (they use their own compressors), so the
installer itself runs under Proton, with the install folder preset to the
games folder. The repack's MD5 list is checked first. Plain installers
(a game's setup.exe without .bin files) go the same way.

Each install gets a prefix of its own. Whatever the installer puts there
(registry keys, Visual C++ / DirectX runtimes, files in AppData) is what the
game needs, so when the game is added to Steam that prefix becomes the game's
prefix (adopt_prefix) instead of a fresh, empty one.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import steam

Progress = Callable[[str, float | None], None]


@dataclass
class Repack:
    kind: str  # "FitGirl", "DODI", "Repack" or "Installer"
    folder: Path
    setup: Path
    bins: list[Path] = field(default_factory=list)
    md5_file: Path | None = None

    @property
    def name(self) -> str:
        if self.kind == "Installer" and self.setup.name.lower() != "setup.exe":
            # setup_my_game_1.2.exe, MyGameInstaller.exe: the file says what it installs.
            n = re.sub(r"(?i)^(setup|install)[_\- ]*|[_\- ]*(setup|installer|install)$", "", self.setup.stem)
            n = n.replace("_", " ").strip(" -.")
            if n:
                return n
        n = re.sub(r"\[[^\]]*\]|\([^)]*\)", "", self.folder.name)
        n = re.sub(r"(?i)\b(fitgirl|dodi)\b.*$|[-_.]?repack.*$", "", n)
        return n.strip(" -_.") or self.folder.name


INSTALLER_NAME = re.compile(r"(?i)^(setup|install).*\.exe$|.*(setup|installer)\.exe$")


def detect(path: Path) -> Repack | None:
    """A repack folder (or its setup.exe), a chosen installer .exe, or None.

    A folder counts only as a repack (setup.exe with .bin files): plenty of
    installed games keep a setup.exe of their own next to the game.
    """
    path = Path(path)
    picked = path.is_file()
    folder = path.parent if picked else path
    if not folder.is_dir():
        return None
    try:
        names = {p.name.lower(): p for p in folder.iterdir()}
    except OSError:
        return None
    setup = names.get("setup.exe")
    if picked and (setup is None or path.name.lower() != "setup.exe") and INSTALLER_NAME.match(path.name):
        return Repack("Installer", folder, path)
    if setup is None:
        return None
    bins = sorted(p for n, p in names.items() if n.endswith(".bin") or re.match(r".*\.(bin|dat)\d*$", n))
    low = folder.name.lower()
    if "dodi" in low:  # the folder name is the strongest hint
        kind = "DODI"
    elif "fitgirl" in low or any(n.startswith("fg-") for n in names):
        kind = "FitGirl"
    elif any("dodi" in n for n in names):
        kind = "DODI"
    elif bins:
        kind = "Repack"
    elif picked:
        return Repack("Installer", folder, setup)
    else:
        return None
    md5 = next((p for p in folder.rglob("*.md5")), None)
    return Repack(kind, folder, setup, bins, md5)


def _md5(path: Path, progress: Progress, done: int, total: int) -> str:
    h = hashlib.md5()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(4 << 20), b""):
            h.update(chunk)
            done += len(chunk)
            progress(f"Checking {path.name}", done / total if total else None)
    return h.hexdigest()


def md5_entries(r: Repack) -> list[tuple[str, Path]]:
    """(hash, file) pairs from the repack's .md5 list. Paths are relative to the list's folder."""
    if not r.md5_file:
        return []
    out = []
    for line in r.md5_file.read_text(errors="replace").splitlines():
        line = line.strip()
        m = re.match(r"^([0-9a-fA-F]{32})\s+\*?(.+)$", line)
        if not m or line.startswith(";"):
            continue
        rel = m.group(2).strip().replace("\\", "/")
        out.append((m.group(1).lower(), (r.md5_file.parent / rel).resolve()))
    return out


def verify(r: Repack, progress: Progress = lambda *_: None) -> list[str]:
    """Problems found; [] = every listed file is present with the right MD5."""
    entries = md5_entries(r)
    if not entries:
        return []
    total = sum(p.stat().st_size for _, p in entries if p.is_file())
    done, problems = 0, []
    for want, p in entries:
        if not p.is_file():
            problems.append(f"missing: {p.name}")
            continue
        if _md5(p, progress, done, total) != want:
            problems.append(f"damaged: {p.name} (re-download it)")
        done += p.stat().st_size
    return problems


PREFIX_MARKER = ".proton-porter-prefix"  # in the installed game's folder: "<runner> <prefix path>"


def installer_prefix(name: str) -> Path:
    """A fresh prefix for one install. For Proton it's the compat folder (holding pfx/)."""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower() or "game"
    base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "proton-porter/installer-prefixes" / slug
    base.mkdir(parents=True, exist_ok=True)
    return base


def adopt_prefix(game_root: Path, target: Path, wine: bool) -> bool:
    """Make the prefix the game was installed in the game's own prefix.

    target is the game's compat folder (Proton) or WINEPREFIX (system Wine).
    Nothing happens when the game wasn't installed by us, the runner changed
    in between (a Wine prefix isn't a Proton one), or the game already has a
    prefix: that one may hold saves, so it's never replaced.
    """
    root = Path(game_root)
    # The game's .exe may sit a few folders below the folder the installer filled.
    marker = next((d / PREFIX_MARKER for d in [root, *root.parents][:4] if (d / PREFIX_MARKER).is_file()), None)
    if marker is None:
        return False
    try:
        runner, _, path = marker.read_text().strip().partition(" ")
    except OSError:
        return False
    source = Path(path)
    if (runner == "wine") != wine or not source.is_dir() or target.exists():
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    marker.unlink()
    return True


def windows_path(path: Path) -> str:
    return "Z:" + str(Path(path).resolve()).replace("/", "\\")


def install_command(r: Repack, dest: Path, proton: steam.Proton, prefix: Path) -> tuple[list[str], dict[str, str]]:
    """Proton (or the system's Wine) runs the installer; /DIR presets the install folder (Inno Setup)."""
    from . import runners
    if proton.internal == runners.WINE:
        env = dict(os.environ, WINEPREFIX=str(prefix))
        return ["wine", str(r.setup), f"/DIR={windows_path(dest)}"], env
    env = dict(os.environ,
               STEAM_COMPAT_DATA_PATH=str(prefix),
               STEAM_COMPAT_CLIENT_INSTALL_PATH=str(steam.steam_root()),
               SteamGameId="0", SteamAppId="0")
    env.pop("PROTON_LOG", None)
    return [str(proton.path / "proton"), "waitforexitandrun", str(r.setup), f"/DIR={windows_path(dest)}"], env


def install(r: Repack, games_dir: Path, proton: steam.Proton, progress: Progress = lambda *_: None,
            check: bool = True) -> Path:
    """Check the MD5 list, run the installer (the user clicks through it), return the game folder."""
    if check:
        problems = verify(r, progress)
        if problems:
            raise RuntimeError("The repack's files don't match its MD5 list: " + "; ".join(problems[:5]))
    from . import runners
    dest = Path(games_dir) / r.name
    dest.mkdir(parents=True, exist_ok=True)
    wine = proton.internal == runners.WINE
    prefix = installer_prefix(r.name)
    cmd, env = install_command(r, dest, proton, prefix)
    progress(f"Running the {r.kind} installer: click through it. The folder is already set to {dest}", None)
    subprocess.run(cmd, env=env, cwd=r.folder, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
    if not any(dest.rglob("*.exe")):
        raise RuntimeError(f"The installer finished but nothing was installed in {dest}. "
                           "If you changed the folder in the installer, add the game from there.")
    (dest / PREFIX_MARKER).write_text(f"{'wine' if wine else 'proton'} {prefix}\n")
    return dest
