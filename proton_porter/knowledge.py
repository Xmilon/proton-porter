"""Known cracks and mods, and what each needs under Proton (data/known_mods.json)."""

from __future__ import annotations

import fnmatch
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import emulators

_CACHE: list[dict] | None = None


@dataclass
class KnownMod:
    id: str
    name: str
    overrides: list[str] = field(default_factory=list)  # DLLs that need "native, builtin"
    notes: list[str] = field(default_factory=list)
    proton: str = ""  # Proton name that is known to work, if any


def load(path: Path | None = None) -> list[dict]:
    global _CACHE
    if path is not None:
        return json.loads(path.read_text(encoding="utf-8"))
    if _CACHE is None:
        try:
            from importlib import resources  # works inside the .pyz too
            _CACHE = json.loads(resources.files("proton_porter").joinpath("data/known_mods.json").read_text(encoding="utf-8"))
        except (OSError, ValueError, ModuleNotFoundError):
            _CACHE = []
    return _CACHE


class _Tree:
    """Lower-case relative paths below the folders, listed once (files and folders, not following links)."""

    def __init__(self, folders: list[Path]):
        self.folders = folders
        self._rels: list[str] | None = None

    @property
    def rels(self) -> list[str]:
        if self._rels is None:
            self._rels = []
            for folder in self.folders:
                top = str(folder)
                for dirpath, dirs, files in os.walk(top):
                    prefix = dirpath[len(top):].lstrip(os.sep).replace(os.sep, "/")
                    prefix = prefix + "/" if prefix else ""
                    self._rels.extend((prefix + n).lower() for n in dirs + files)
        return self._rels


def _matches(pattern: str, names: set[str], tree: _Tree) -> bool:
    pattern = pattern.lower()
    if "/" not in pattern and not any(c in pattern for c in "*?["):
        return pattern in names
    if "/" not in pattern:
        return any(fnmatch.fnmatch(n, pattern) for n in names)
    match = re.compile(fnmatch.translate(pattern)).match
    return any(map(match, tree.rels))


def detect(exe_dir: Path, root: Path, entries: list[dict] | None = None) -> list[KnownMod]:
    """Which known mods/cracks are in this game folder."""
    entries = load() if entries is None else entries
    tree = _Tree([exe_dir] if exe_dir == root else [exe_dir, root])
    folders = [exe_dir] if exe_dir == root else [exe_dir, root]
    names: set[str] = set()
    for f in folders:
        try:
            names |= {p.name.lower() for p in f.iterdir()}
        except OSError:
            pass
    dlls_here = {n[:-4] for n in names if n.endswith(".dll")}
    found = []
    for e in entries:
        hit = any(_matches(p, names, tree) for p in e.get("detect", []))
        for group in e.get("require", []):
            hit = hit and any(_matches(alt, names, tree) for alt in group.split("|"))
        if not hit:
            continue
        found.append(KnownMod(
            e["id"], e["name"],
            [o for o in e.get("overrides", []) if o.lower() in dlls_here],
            list(e.get("notes", [])), e.get("proton", "")))
    return found


# Emulators by .exe name (lower case, no .exe) and their game-file suffixes, from data/emulators.json.
EMULATORS = {stem: e["name"] for e in emulators.load() for stem in e["windows_exes"]}
_ENTRY_ID = {stem: e["id"] for e in emulators.load() for stem in e["windows_exes"]}
ROM_SUFFIXES = tuple(sorted({s for e in emulators.load() for s in e["rom_suffixes"]}
                            | set(emulators.roms_only())))


@dataclass
class Emulator:
    name: str  # what it emulates, for messages
    ui_exe: Path  # the emulator's own window
    roms: list[Path] = field(default_factory=list)  # game files found next to it
    entry_id: str = ""  # id in data/emulators.json


def detect_emulator(exe: Path, root: Path) -> Emulator | None:
    """An emulator bundle around this .exe: the emulator's main program and the game files in it."""
    found: list[tuple[int, Path]] = []
    for folder in {exe.parent, root}:
        try:
            for p in folder.iterdir():
                if p.suffix.lower() == ".exe" and p.stem.lower() in EMULATORS:
                    found.append((p.stat().st_size, p))
        except OSError:
            continue
    if not found:
        return None
    ui = max(found)[1]  # the emulator proper is the biggest of them (a launcher is small)
    roms: list[Path] = []
    try:
        for p in root.rglob("*"):
            if p.suffix.lower() in ROM_SUFFIXES and p.is_file():
                roms.append(p)
                if len(roms) >= 20:
                    break
    except OSError:
        pass
    return Emulator(EMULATORS[ui.stem.lower()], ui, sorted(roms), _ENTRY_ID[ui.stem.lower()])
