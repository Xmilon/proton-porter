"""Emulator catalogue (data/emulators.json): which emulator opens which game file, and how to start it."""

from __future__ import annotations

import fnmatch
import json
import os
import re
import shlex
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

_CACHE: dict | None = None


def _data() -> dict:
    global _CACHE
    if _CACHE is None:
        from importlib import resources
        _CACHE = json.loads(resources.files("proton_porter").joinpath("data/emulators.json").read_text("utf-8"))
    return _CACHE


def load() -> list[dict]:
    return _data()["emulators"]


# Key and firmware material is the user's own dump: when a bundle's user data is copied to the native
# emulator it is left out unless asked for. Names are lower case; matched per file/folder name, and
# KEY_PATHS per path relative to the copied folder.
KEY_NAMES = {"keys", "firmware", "keys.bin", "otp.bin", "prod.keys", "title.keys", "console.keys"}
KEY_GLOBS = ("*.keys",)
KEY_PATHS = {"nand/system"}


def controller_hint(entry: dict) -> str:
    """Short generic advice for the controller layout in Steam's own settings (no config file is written)."""
    hints = _data()["controller"]
    return hints.get(entry.get("system", ""), hints["default"])


def roms_only() -> list[str]:
    """Game-file suffixes of systems that have no entry."""
    return _data().get("roms_only", [])


def by_exe_stem(stem: str) -> dict | None:
    stem = stem.lower()
    return next((e for e in load() if stem in e["windows_exes"]), None)


def for_rom(path: Path | str) -> list[dict]:
    """Emulators that open this game file by suffix; several for .iso, .chd, .cue."""
    suffix = Path(path).suffix.lower()
    return [e for e in load() if suffix in e["rom_suffixes"]]


def _appimage_dirs() -> list[Path]:
    home = Path(os.path.expanduser("~"))
    return [home / "Applications", home / ".local/bin", home / "AppImages"]


def find_native(entry: dict) -> list[str] | None:
    """Command prefix of an installed native build: Flatpak, then PATH, then an AppImage."""
    fid = entry.get("flatpak")
    if fid and shutil.which("flatpak"):
        try:
            if subprocess.run(["flatpak", "info", fid], capture_output=True, timeout=15).returncode == 0:
                return ["flatpak", "run", fid]
        except (OSError, subprocess.SubprocessError):
            pass
    for name in entry.get("linux_bins", []):
        found = shutil.which(name)
        if found:
            return [found]
    prefix = entry.get("appimage")
    if prefix:
        for d in _appimage_dirs():
            try:
                for p in sorted(d.iterdir()):
                    if p.name.lower().startswith(prefix) and p.name.lower().endswith(".appimage") and p.is_file():
                        return [str(p)]
            except OSError:
                continue
    return None


def command(entry: dict, native: list[str], rom: Path | str) -> list[str]:
    """Start `rom` in the emulator without its own UI where it supports that."""
    args = entry.get("args") or ["{rom}"]
    return [*native, *(a.replace("{rom}", str(rom)) for a in args)]


def proton_preset() -> bool:
    """Default for a Windows emulator bundle under Proton: GameMode on when it is installed."""
    return shutil.which("gamemoderun") is not None


def install_command(entry: dict) -> list[str] | None:
    """Flathub install command; run it only on the user's click."""
    fid = entry.get("flatpak")
    return ["flatpak", "install", "--user", "-y", "flathub", fid] if fid else None


# ------------------------------------------------------------ game files as shortcuts

def clean_name(rom: Path | str) -> str:
    """Game title from a file name: no [ids]/(region, revision) tags, underscores as spaces."""
    stem = Path(rom).stem
    name = re.sub(r"\s*[\[(][^\])]*[\])]", "", stem.replace("_", " "))
    return re.sub(r"\s+", " ", name).strip(" -.") or stem


def rom_job(rom: Path | str, entry: dict, native: list[str], user, name: str = "", collection: str = "",
            artwork_key: str = "", overlay: bool = True):
    """A Job that adds `rom` as a native shortcut: the emulator is the program, the file its argument."""
    from . import runners
    from .analyze import Analysis
    from .apply import Choices, Job
    rom = Path(rom).expanduser().resolve()
    cmd = command(entry, native, rom)
    exe = Path(shutil.which(cmd[0]) or cmd[0])
    if not exe.is_absolute():
        raise FileNotFoundError(f"{cmd[0]} was not found")
    native_runner = runners.pseudo(runners.NATIVE)
    assert native_runner is not None
    title = name.strip() or clean_name(rom)
    a = Analysis(exe=exe, root=rom.parent, name=title, engine="Native Linux", native=True, rom=rom)
    a.notes.append(controller_hint(entry))
    c = Choices(name=title, proton=native_runner, user=user, args=shlex.join(cmd[1:]),
                collection=entry["collection"] if collection == "" else collection, overlay=overlay,
                artwork_key=artwork_key)
    return Job(a, "", c)


def scan_roms(folder: Path | str, max_depth: int = 5, max_files: int = 3000) -> list[tuple[Path, list[dict]]]:
    """Game files under a folder with the emulators that open them, sorted by system then name."""
    found: list[tuple[Path, list[dict]]] = []
    base = len(Path(folder).parts)
    seen = 0
    for dirpath, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        if len(Path(dirpath).parts) - base >= max_depth:
            dirs[:] = []
        names = {f.lower() for f in files}
        for f in sorted(files):
            seen += 1
            if seen > max_files:
                break
            p = Path(dirpath) / f
            if p.suffix.lower() == ".bin" and p.with_suffix(".cue").name.lower() in names:
                continue  # the .cue opens the pair
            if (cands := for_rom(p)):
                found.append((p, cands))
    return sorted(found, key=lambda t: (t[1][0]["system"], t[0].name.lower()))


def resolve(found: list[tuple[Path, list[dict]]]) -> list[tuple[Path, dict, list[str] | None]]:
    """For each game file: the first candidate with an installed native build, else the first one that has a Flathub id (so the row can say what to install)."""
    installed: dict[str, list[str] | None] = {}  # find_native can run `flatpak info`
    out = []
    for rom, cands in found:
        for e in cands:
            if e["id"] not in installed:
                installed[e["id"]] = find_native(e)
            if installed[e["id"]]:
                out.append((rom, e, installed[e["id"]]))
                break
        else:
            out.append((rom, next((e for e in cands if e.get("flatpak")), cands[0]), None))
    return out


# ------------------------------------------------------------ run a Windows bundle natively

def native_offer(emu) -> tuple[dict, list[str] | None, Path] | None:
    """(catalogue entry, installed native command or None, game file) for a bundle's `knowledge.Emulator`.

    None when there is nothing to offer: no entry, no game file, or no native build that is installed or
    installable from Flathub. The game file is the largest one (a bundle's main game)."""
    entry = next((e for e in load() if e["id"] == emu.entry_id), None)
    if entry is None or not emu.roms:
        return None
    native = find_native(entry)
    if native is None and not entry.get("flatpak"):
        return None
    return entry, native, max(emu.roms, key=lambda p: p.stat().st_size if p.exists() else 0)


def moved_rom(rom: Path, root: Path, move_to: Path | None) -> Path:
    """Where a game file inside `root` will be once apply moves the folder into `move_to`."""
    if move_to and move_to.resolve() != root.parent.resolve():
        return move_to / root.name / rom.relative_to(root)
    return rom


def _ignore(root: Path, copy_keys: bool, skip_top: str, skipped: list[str]):
    def ignore(folder, names):
        rel = Path(folder).relative_to(root)
        out = []
        for n in names:
            low = n.lower()
            if rel == Path(".") and n == skip_top:
                out.append(n)
            elif not copy_keys and (low in KEY_NAMES or any(fnmatch.fnmatch(low, g) for g in KEY_GLOBS)
                                    or (rel / low).as_posix() in KEY_PATHS):
                out.append(n)
                skipped.append(str(rel / n))
        return out
    return ignore


def short_name(entry: dict) -> str:
    """"Eden" for "Eden (Switch)"."""
    return entry["name"].split(" (")[0]


def _native_dirs(entry: dict, native: list[str]) -> tuple[Path, Path] | None:
    """(data, config) folders of a native build, or None when the catalogue doesn't know them."""
    ud = entry.get("user_data") or {}
    if native[0] == "flatpak" and len(native) > 2 and ud.get("flatpak_dir"):
        base = Path.home() / ".var/app" / native[2]
        return base / "data" / ud["flatpak_dir"], base / "config" / ud["flatpak_dir"]
    if native[0] != "flatpak" and ud.get("linux"):
        data = Path(ud["linux"]).expanduser()
        conf = Path(ud["linux_config"]).expanduser() if ud.get("linux_config") else data
        legacy = Path(ud["linux_legacy"]).expanduser() if ud.get("linux_legacy") else None
        if legacy is not None and legacy.is_dir():  # the emulator prefers this folder when it exists
            return legacy, legacy
        return data, conf
    return None


# ------------------------------------------------------------ Steam entries that are emulators

@dataclass
class ShortcutEmulator:
    """What a Steam entry is when an emulator runs it."""
    entry: dict  # catalogue entry
    windows: bool  # a Windows build run through Proton (a bundle), else a native Linux build
    program: Path  # the emulator's own program (for a bundle the .exe, not our -linux.bat)
    native: list[str]  # native command prefix without the game file ([] for a bundle)
    rom: Path | None  # the game file it starts, when the entry names one

    def label(self) -> str:
        """"Switch · Eden, Windows build" for row subtitles."""
        return f"{self.entry['system']} · {short_name(self.entry)}, " + ("Windows build" if self.windows else "Linux build")

    def game_file(self) -> Path | None:
        """The entry's game file, or for a bundle the biggest game file in its folder (looked up on demand)."""
        if self.rom is not None or not self.windows:
            return self.rom
        from .knowledge import detect_emulator  # local: knowledge imports this module
        found = detect_emulator(self.program, self.program.parent)
        roms = [p for p in found.roms if p.exists()] if found else []
        return max(roms, key=lambda p: p.stat().st_size) if roms else None

    def data_folder(self) -> Path | None:
        """Where the emulator keeps saves, keys and caches, if that folder exists."""
        if self.windows:
            portable = (self.entry.get("user_data") or {}).get("windows_portable")
            folder = self.program.parent / portable if portable else None
        else:
            dirs = _native_dirs(self.entry, self.native)
            folder = dirs[0] if dirs else None
        return folder if folder is not None and folder.is_dir() else None


def for_shortcut(exe: Path, launch_options: str) -> ShortcutEmulator | None:
    """The emulator behind a Steam entry: a Windows emulator .exe (or our -linux.bat around one), or a
    native build (Flatpak, PATH program, AppImage) with its game file in the launch options."""
    name, suffix = exe.name.lower(), exe.suffix.lower()
    try:
        args = shlex.split(launch_options.split("%command%")[-1])
    except ValueError:
        args = []
    if suffix in (".exe", ".bat"):
        stem = name[:-len("-linux.bat")] if name.endswith("-linux.bat") else exe.stem.lower()
        entry = by_exe_stem(stem)
        if entry is None:
            return None
        program = next((p for p in exe.parent.glob("*") if p.name.lower() == stem + ".exe"), exe.with_name(stem + ".exe"))
        return ShortcutEmulator(entry, True, program, [], None)
    if name == "flatpak":
        entry = next((e for e in load() if e.get("flatpak") and e["flatpak"] in args), None)
        native = [str(exe), "run", entry["flatpak"]] if entry else []
    else:
        entry = next((e for e in load() if name in e.get("linux_bins", []) or (
            e.get("appimage") and name.startswith(e["appimage"]) and name.endswith(".appimage"))), None)
        native = [str(exe)]
    if entry is None:
        return None
    rom = next((Path(a) for a in reversed(args) if Path(a).suffix.lower() in entry["rom_suffixes"]), None)
    return ShortcutEmulator(entry, False, exe, native, rom)


def copy_user_data(entry: dict, native: list[str], bundle: Path, copy_keys: bool = False) -> list[str]:
    """Copy (never move) a bundle's portable user folder to where the native build keeps its data.

    Only into a destination that doesn't exist or is empty; returns notes saying what happened."""
    ud = entry.get("user_data") or {}
    portable = ud.get("windows_portable")
    if not portable:
        return []
    src = next((p for p in bundle.iterdir() if p.is_dir() and p.name.lower() == portable.lower()), None) \
        if bundle.is_dir() else None
    if src is None:
        return []
    name = short_name(entry)
    dirs = _native_dirs(entry, native)
    if dirs is None:
        return [f"{name}'s user data wasn't copied: this build's data folder isn't known. Open {name} once and "
                f"use its “Open user folder” menu, then copy the contents of {src} there."]
    data, conf = dirs
    sub = ud.get("config_subdir", "")
    pairs = [(src, data, sub if conf != data and sub else "")]
    if sub and conf != data and (src / sub).is_dir():
        pairs.append((src / sub, conf, ""))
    notes: list[str] = []
    skipped: list[str] = []
    for from_, to, skip in pairs:
        if to.exists() and any(to.iterdir()):
            notes.append(f"Kept your existing {name} data at {to}.")
            continue
        shutil.copytree(from_, to, ignore=_ignore(from_, copy_keys, skip, skipped), dirs_exist_ok=True)
        notes.append(f"Copied {name} data from {from_} to {to}.")
    if skipped:
        notes.append("Left out keys and firmware (" + ", ".join(sorted(set(skipped))[:5]) + "): copy them yourself "
                     "or add them with the “Also copy keys and firmware” option.")
    return notes
