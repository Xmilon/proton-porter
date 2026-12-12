"""Turn an Analysis plus the user's choices into a working Steam shortcut."""

from __future__ import annotations

import os
import re
import shlex
import shutil
import sys
import time
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Callable

from . import library, steam
from .analyze import Analysis, SaveCandidate
from .config import Settings
from .pe import PEError, PEFile

Progress = Callable[[str, float | None], None]


@dataclass
class Choices:
    name: str
    proton: steam.Proton
    user: steam.SteamUser | None = None  # unused: Steam is only looked at when syncing
    move_to: Path | None = None  # parent folder to move the game into
    args: str = ""  # arguments for the game itself
    extra_env: str = ""  # e.g. "DXVK_HUD=fps"
    collection: str = "Linux"
    saves: list[SaveCandidate] = field(default_factory=list)
    overlay: bool = True
    restart_steam: bool = True  # unused: see apply_many(reopen_steam)
    in_steam: bool = True  # also put it in the Steam library (a sync; ignored when Steam isn't installed)
    mangohud: bool = False
    gamemode: bool = False
    proton_log: bool = False
    artwork_key: str = ""  # SteamGridDB API key; "" = no artwork


@dataclass
class Result:
    appid: int
    name: str
    exe: Path
    launch_options: str
    updated: bool
    backup: Path | None
    moved_to: Path | None = None
    saves_copied: list[str] = field(default_factory=list)
    collection_ok: bool = True
    notes: list[str] = field(default_factory=list)
    entry: steam.LibraryEntry | None = None


@dataclass
class Job:
    analysis: Analysis
    dll_overrides: str
    choices: Choices


def data_dir() -> Path:
    d = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "proton-porter"
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- moving files

def _tree_size(path: Path) -> tuple[int, int]:
    files = size = 0
    for p in path.rglob("*"):
        if p.is_file() and not p.is_symlink():
            files += 1
            size += p.stat().st_size
    return files, size


# A folder whose files changed this recently is probably still being extracted.
# Uses ctime too: extractors restore the archive's old mtimes.
MOVE_QUIET_SECONDS = 20.0


def folder_busy(src: Path, quiet_seconds: float | None = None) -> str | None:
    """Why the folder shouldn't be moved yet (still being extracted or copied), or None."""
    if quiet_seconds is None:
        quiet_seconds = MOVE_QUIET_SECONDS
    src = src.resolve()
    prefix = str(src) + os.sep
    # Another program has a file in it open for writing.
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit() or int(proc.name) == os.getpid():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                try:
                    target = os.readlink(fd)
                except OSError:
                    continue
                if target.startswith(prefix):
                    flags = (proc / "fdinfo" / fd.name).read_text().split("flags:")[1].split()[0]
                    if int(flags, 8) & (os.O_WRONLY | os.O_RDWR):
                        comm = (proc / "comm").read_text().strip()
                        return f"{comm} is still writing to it"
        except (OSError, IndexError, ValueError):
            continue
    # Something changed in it a moment ago.
    newest = 0.0
    for p in [src, *src.rglob("*")]:
        try:
            newest = max(newest, p.lstat().st_mtime, p.lstat().st_ctime)
        except OSError:
            continue
    if time.time() - newest < quiet_seconds:
        return "files in it changed a few seconds ago"
    return None


def move_game(src: Path, parent: Path, progress: Progress) -> Path:
    """Move a game folder, verifying the copy before deleting the original."""
    busy = folder_busy(src)
    if busy:
        raise RuntimeError(f"Not moving {src.name}: {busy}. If it's still being extracted or "
                           "copied, wait for that to finish and try again.")
    parent.mkdir(parents=True, exist_ok=True)
    dest = parent / src.name
    if dest.resolve() == src.resolve():
        return dest
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError(f"{dest} already exists and isn't empty")
    if os.stat(src).st_dev == os.stat(parent).st_dev:
        progress(f"Moving {src.name}", None)
        if dest.exists():
            dest.rmdir()
        os.replace(src, dest)
        return dest
    files, total = _tree_size(src)
    done = 0

    def copy(s, d):
        nonlocal done
        shutil.copy2(s, d)
        done += os.path.getsize(s)
        progress(f"Copying {src.name}: {Path(s).name}", done / total if total else None)

    shutil.copytree(src, dest, symlinks=True, copy_function=copy)
    progress("Checking the copy", None)
    if _tree_size(dest) != (files, total):
        raise RuntimeError("The copy doesn't match the original; nothing was deleted")
    if _tree_size(src) != (files, total):
        shutil.rmtree(dest)
        raise RuntimeError(f"{src.name} changed while it was being copied (still extracting?). "
                           "Nothing was deleted; try again once it's finished.")
    progress("Removing the original", None)
    shutil.rmtree(src)
    return dest


# --------------------------------------------------------------- launch files

def linux_bat(bat: Path) -> Path:
    """Copy a .bat without `pause`/`taskkill`, and make `start` wait for the game."""
    out = []
    for line in bat.read_text(errors="replace").splitlines():
        low = line.strip().lower()
        if re.match(r"pause\b", low) or low.startswith("taskkill"):
            continue
        line = re.sub(r'(?i)\bstart\s+""\s+(?!/wait)', 'start "" /wait ', line)
        out.append(line)
    dest = bat.with_name(bat.stem + "-linux.bat")
    dest.write_text("\r\n".join(out) + "\r\n")
    return dest


def wrapper_bat(exe: Path, args: str) -> Path:
    """Steam mangles `%command% args` for non-Steam games, so arguments go in a .bat."""
    dest = exe.with_name(exe.stem + "-linux.bat")
    dest.write_text(f'@echo off\r\ncd /d "%~dp0"\r\nstart "" /wait "{exe.name}" {args}\r\n')
    return dest


def command_prefix(dll_overrides: str, c: Choices) -> str:
    """Everything that goes before %command%: variables, then wrappers."""
    parts = []
    if dll_overrides:
        parts.append(f'WINEDLLOVERRIDES="{dll_overrides}"')
    if c.proton_log:
        parts.append("PROTON_LOG=1")
    if c.extra_env.strip():
        parts.append(c.extra_env.strip())
    if c.gamemode:
        parts.append("gamemoderun")
    if c.mangohud:
        parts.append("mangohud")
    return " ".join(parts)


def launch_options(prefix: str, args: str) -> str:
    if prefix and not args:
        return f"{prefix} %command%"
    return args  # no prefix: Steam appends plain options to the command


def game_icon_file(exe: Path, root: Path) -> Path | None:
    """An .ico the game ships for itself (repacks often add icon.ico). Used for emulator bundles,
    where the .exe's own icon is the emulator's, not the game's."""
    for folder in dict.fromkeys((root, exe.parent)):
        for name in ("icon.ico", "game.ico", f"{root.name}.ico", f"{exe.stem}.ico"):
            p = folder / name
            if p.is_file():
                return p
    return None


def extract_icon(exe: Path, appid: int, ico_file: Path | None = None) -> str:
    """PNG (else .ico) of the game's icon, saved under the data folder. ico_file wins over the .exe's."""
    ico: bytes | None = b""
    if ico_file is not None:
        try:
            ico = ico_file.read_bytes()
        except OSError:
            ico = b""
    if not ico:
        try:
            ico = PEFile(exe).icon_ico()
        except (PEError, OSError):
            return ""
    if not ico:
        return ""
    folder = data_dir() / "icons"
    folder.mkdir(exist_ok=True)
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf
        loader = GdkPixbuf.PixbufLoader()
        loader.write(ico)
        loader.close()
        dest = folder / f"{appid}.png"
        loader.get_pixbuf().savev(str(dest), "png", [], [])
        return str(dest)
    except Exception:  # noqa: BLE001 - any loader failure falls back to the .ico
        dest = folder / f"{appid}.ico"
        dest.write_bytes(ico)
        return str(dest)


# ------------------------------------------------------------------- one game

def _find_old(name: str, exe: Path, rom: bool) -> steam.LibraryEntry | None:
    """The game already in the list that this one replaces (same program or name; for game files, both)."""
    for e in library.entries():
        same_exe, same_name = e.exe == exe, e.name == name
        if (same_exe and same_name) if rom else (same_exe or same_name):
            return e
    return None


def _add_one(job: Job, progress: Progress) -> Result:
    """Put the game in Proton Porter's list: icon, prefix, artwork, saves. Steam isn't touched."""
    a, c = job.analysis, job.choices
    exe, root = a.exe, a.root
    moved = None
    notes: list[str] = []

    if c.move_to and c.move_to.resolve() != root.parent.resolve():
        new_root = move_game(root, c.move_to, progress)
        exe = new_root / exe.relative_to(root)
        root = moved = new_root

    from . import runners
    target = exe
    if a.bat_needs_copy:
        target = linux_bat(exe)
        notes.append(f"Made {target.name} (no pause/taskkill) and run that.")
    prefix = command_prefix(job.dll_overrides, c)
    args = c.args.strip()
    pseudo = runners.is_pseudo(c.proton)
    options = f"{prefix} %command% {args}".strip() if prefix else args
    name = c.name.strip()
    old = _find_old(name, target, a.rom is not None)
    appid = old.appid if old else steam.shortcut_appid(f'"{target}"', name)
    # New games keep their Proton folder with Proton Porter; one already in the list stays where it is.
    pfx = "" if pseudo else old.prefix if old else str(steam.own_dir() / "prefixes" / str(appid))
    start_dir = a.rom.parent if a.rom else target.parent
    progress(f"{name}: icon", None)
    icon = extract_icon(exe, appid, game_icon_file(exe, root) if a.emulator else None)
    entry = steam.LibraryEntry(appid, name, target, start_dir, options, c.proton.internal, icon, pfx,
                               old.extra_env if old else {}, old.cover if old else "", old.last_played if old else 0.0,
                               old.steam_appid if old else None, c.in_steam, old.synced if old else False,
                               c.collection.strip())
    library.save(entry)
    from . import repack
    if c.proton.internal != runners.NATIVE and repack.adopt_prefix(
            root, runners.wine_prefix(exe) if c.proton.internal == runners.WINE else steam.prefix_dir(appid),
            c.proton.internal == runners.WINE):
        notes.append("Uses the prefix it was installed in, with what its installer set up.")

    if c.artwork_key:
        progress(f"{name}: artwork", None)
        from .artwork import ArtworkError, download
        try:
            matched, files = download(name, appid, covers_dir(), c.artwork_key)
            if files:
                notes.append(f"Artwork from SteamGridDB (“{matched}”): {len(files)} image(s).")
                cover = next((f for f in files if f.startswith(f"{appid}p.")), "")
                if cover:
                    entry = library.update(entry, cover=str(covers_dir() / cover))
        except ArtworkError as error:
            notes.append(f"No artwork: {error}.")

    copied = []
    if c.saves and pseudo:
        notes.append("Saves weren't copied: that only works with Proton prefixes.")
    elif c.saves:
        progress(f"{name}: creating the Proton prefix (the game is not started)", None)
        user_dir = steam.create_prefix(c.proton, appid, steam.prefix_dir(appid))
        for s in c.saves:
            progress(f"{name}: copying saves to {s.dest}", None)
            dest = user_dir / s.dest
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(s.source, dest, dirs_exist_ok=True)
            copied.append(s.dest)
    return Result(appid, name, target, options, old is not None, None, moved, copied, True, notes, entry)


def covers_dir() -> Path:
    return data_dir() / "covers"


# ------------------------------------------------------------------ Steam sync

def run_command(appid: int) -> list[str]:
    """What starts a game through Proton Porter: the Steam shortcut and the app-launcher entry use it."""
    exe = shutil.which("proton-porter")
    return [exe, "run", str(appid)] if exe else [sys.executable, "-m", "proton_porter", "run", str(appid)]


def steam_edit(user: steam.SteamUser, work: Callable[[], object], progress: Progress = lambda *_: None,
               keep_backups: int = 20, reopen_steam: bool = True) -> tuple[object, Path]:
    """Run work() with Steam closed and its files backed up, then reopen Steam. Steam only restarts here."""
    if steam.game_running():
        raise RuntimeError("A Steam game is running. Close it first, Steam has to restart.")
    was_running = steam.steam_running()
    if was_running:
        progress("Closing Steam", None)
        steam.close_steam()
    progress("Backing up Steam's settings", None)
    saved = steam.backup(user, time.strftime("%Y%m%d-%H%M%S"))
    steam.prune_backups(keep_backups)
    try:
        return work(), saved
    finally:
        if was_running and reopen_steam:
            progress("Reopening Steam", None)
            steam.open_steam()


def _sync_one(user: steam.SteamUser, e: steam.LibraryEntry, progress: Progress) -> steam.LibraryEntry:
    if not e.in_steam:  # switched off: take the shortcut out
        if e.steam_appid is not None:
            steam.remove_shortcut(user, e.steam_appid)
        return library.update(e, steam_appid=None, synced=False)
    progress(f"{e.name}: adding to Steam", None)
    exe, *args = run_command(e.appid)
    appid, _ = steam.write_shortcut(user, steam.Shortcut(e.name, Path(exe), e.start_dir, shlex.join(args), e.icon,
                                                         Settings.load().overlay, appid=e.appid))
    steam.clear_compat_tool(appid)  # Steam starts Proton Porter itself; Proton Porter starts Proton
    if e.collection:
        steam.add_to_collection(user, e.collection, appid)
    grid = steam.grid_dir(user)
    for art in covers_dir().glob(f"{appid}[p_.]*"):
        grid.mkdir(parents=True, exist_ok=True)
        shutil.copy2(art, grid / art.name)
    return library.update(e, steam_appid=appid, synced=True)


def sync_to_steam(entries: list[steam.LibraryEntry], progress: Progress = lambda *_: None, keep_backups: int = 20,
                  reopen_steam: bool = True) -> tuple[list[steam.LibraryEntry | Exception], Path]:
    """Write the Steam shortcut (it starts `proton-porter run <id>`), art and collection of each game, or take the
    shortcut out of Steam for games switched off. Steam closes once for all of them. Returns (results, backup)."""
    users = steam.users()
    if not users:
        raise FileNotFoundError("No Steam account found. Open Steam and log in once.")

    def work() -> list[steam.LibraryEntry | Exception]:
        out: list[steam.LibraryEntry | Exception] = []
        for e in entries:
            try:
                out.append(_sync_one(users[0], e, progress))
            except Exception as error:  # noqa: BLE001 - report per game
                out.append(error)
        return out
    done, saved = steam_edit(users[0], work, progress, keep_backups, reopen_steam)
    return done, saved  # type: ignore[return-value]


def unsync_from_steam(entries: list[steam.LibraryEntry], progress: Progress = lambda *_: None, keep_backups: int = 20,
                      reopen_steam: bool = True) -> None:
    """Remove these games' Steam shortcuts (the games are being removed from the list too)."""
    users = steam.users()
    if users:
        steam_edit(users[0], lambda: [steam.remove_shortcut(users[0], e.steam_appid)
                                      for e in entries if e.steam_appid is not None], progress, keep_backups,
                   reopen_steam)


# ------------------------------------------------------------------------ main

def apply_many(jobs: list[Job], progress: Progress = lambda *_: None, keep_backups: int = 20,
               reopen_steam: bool = True) -> list[Result | Exception]:
    """Add several games to the list, then mirror those wanted in Steam with one Steam restart.
    Failures don't stop the rest. Without Steam (or with every game switched off) Steam is never touched."""
    results: list[Result | Exception] = []
    moves: list[tuple[Path, Path]] = []  # (old root, new root) of folders moved earlier in this batch
    for job in jobs:
        try:
            a = job.analysis
            for old, new in moves:  # a later job inside a moved folder (the emulator entry) follows it
                if a.exe.is_relative_to(old):
                    a = replace(a, exe=new / a.exe.relative_to(old),
                                root=new / a.root.relative_to(old) if a.root.is_relative_to(old) else a.root)
                    job = replace(job, analysis=a)
            if job.choices.in_steam and not library.steam_ready():
                job = replace(job, choices=replace(job.choices, in_steam=False))
            r = _add_one(job, progress)
            if r.moved_to:
                moves.append((a.root, r.moved_to))
            results.append(r)
        except Exception as error:  # noqa: BLE001 - report per game
            results.append(error)
    added = [r for r in results if isinstance(r, Result) and r.entry is not None and r.entry.in_steam]
    if added:
        try:
            synced, saved = sync_to_steam([r.entry for r in added if r.entry], progress, keep_backups, reopen_steam)
            for r, got in zip(added, synced):
                r.backup = saved
                if isinstance(got, Exception):
                    r.notes.append(f"Not synced to Steam: {got}. Use “Sync now” on the game's page to try again.")
                else:
                    r.entry = got
        except (RuntimeError, OSError) as error:  # a Steam game is running, no account, ...
            for r in added:
                r.notes.append(f"Not synced to Steam: {error}. Use “Sync now” on the game's page when ready.")
    return results


def apply(a: Analysis, dll_overrides: str, c: Choices, progress: Progress = lambda *_: None,
          keep_backups: int = 20) -> Result:
    r = apply_many([Job(a, dll_overrides, c)], progress, keep_backups, c.restart_steam)[0]
    if isinstance(r, Exception):
        raise r
    return r


def describe(a: Analysis, dll_overrides: str, c: Choices) -> str:
    """A readable summary of what apply() would do."""
    prefix = command_prefix(dll_overrides, c)
    args = c.args.strip()
    lines = [f"Name:        {c.name}", f"Runs:        {a.exe}"]
    if c.move_to and c.move_to.resolve() != a.root.parent.resolve():
        lines.append(f"Moves:       {a.root} -> {c.move_to / a.root.name}")
    lines.append(f"Proton:      {c.proton.display} ({c.proton.internal})")
    if prefix and args:
        lines.append(f"Options:     {prefix} %command%   (arguments “{args}” via a -linux.bat)")
    else:
        lines.append(f"Options:     {launch_options(prefix, args) or '(none)'}")
    lines.append(f"Overlay:     {'on' if c.overlay else 'off'}")
    if c.collection:
        lines.append(f"Collection:  {c.collection}")
    if c.artwork_key:
        lines.append("Artwork:     from SteamGridDB")
    for s in c.saves:
        lines.append(f"Saves:       {s.source} -> C:\\users\\steamuser\\{s.dest.replace('/', chr(92))}")
    return "\n".join(lines)


def parse_env(text: str) -> str:
    """Validate 'A=1 B="x y"' style input; returns it normalised."""
    parts = shlex.split(text)
    for p in parts:
        if "=" not in p or not re.match(r"[A-Za-z_][A-Za-z0-9_]*=", p):
            raise ValueError(f"“{p}” isn't NAME=value")
    return " ".join(f"{k}={shlex.quote(v)}" for k, v in (p.split("=", 1) for p in parts))


def switch_runner(entry: steam.LibraryEntry, tool: steam.Proton) -> steam.LibraryEntry:
    """Make a game use another Proton, System Wine, or no Proton. Written to the game list only."""
    return library.update(entry, tool=tool.internal)
