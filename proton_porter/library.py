"""Proton Porter's own game list, ~/.local/share/proton-porter/library.json.

Games run from this list without Steam. Steam is a front-end: "Sync to Steam" mirrors a game there
(see apply.sync_to_steam). Prefixes, shader caches and art of games that came from Steam stay where they are.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import replace
from pathlib import Path

from . import steam
from .steam import LibraryEntry

# JSON key -> LibraryEntry field
KEYS = {"id": "appid", "name": "name", "exe": "exe", "start_dir": "start_dir", "proton": "tool",
        "prefix": "prefix", "launch_options": "launch_options", "extra_env": "extra_env", "icon": "icon",
        "cover": "cover", "last_played": "last_played", "steam_appid": "steam_appid", "in_steam": "in_steam",
        "synced": "synced", "collection": "collection"}


def path() -> Path:
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "proton-porter/library.json"


def _dump(e: LibraryEntry) -> dict:
    out = {k: getattr(e, a) for k, a in KEYS.items()}
    out["id"] = str(e.appid)
    out["exe"], out["start_dir"] = str(e.exe), str(e.start_dir)
    return out


def _load(d: dict) -> LibraryEntry:
    kw = {a: d[k] for k, a in KEYS.items() if k in d}
    kw["appid"] = int(kw["appid"])
    kw["exe"] = Path(kw["exe"])
    kw["start_dir"] = Path(kw.get("start_dir") or kw["exe"].parent)
    kw.setdefault("launch_options", "")
    kw.setdefault("tool", "")
    return LibraryEntry(**kw)


def _tips_file() -> Path:
    return path().with_name("dismissed-tips.json")


def tips_dismissed(appid: int) -> bool:
    try:
        return appid in json.loads(_tips_file().read_text())
    except (OSError, ValueError):
        return False


def dismiss_tips(appid: int) -> None:
    """The game page's recommendation card is closed for good (the same text stays in the game's settings)."""
    try:
        seen = json.loads(_tips_file().read_text())
    except (OSError, ValueError):
        seen = []
    if appid not in seen:
        _tips_file().write_text(json.dumps(seen + [appid]))


def _read() -> list[LibraryEntry]:
    try:
        return [_load(d) for d in json.loads(path().read_text()).get("games", [])]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def _write(entries: list[LibraryEntry]) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps({"version": 1, "games": [_dump(e) for e in entries]}, indent=2) + "\n")
    tmp.replace(p)


def steam_games() -> list[LibraryEntry]:
    """The shortcuts in Steam's library; none when Steam isn't installed or can't be read."""
    try:
        users = steam.users()
        return steam.library(users[0]) if users else []
    except (OSError, SyntaxError, ValueError):  # FileNotFoundError is an OSError
        return []


def steam_ready() -> bool:
    """Steam is installed and has an account, so games can be synced to it."""
    try:
        return bool(steam.users())
    except (OSError, SyntaxError, ValueError):
        return False


def entries() -> list[LibraryEntry]:
    """Every game, by name. First start: the shortcuts already in Steam are copied into the list, and their
    prefixes, shader caches and art are left where they are. Shortcuts that exist only in Steam stay visible."""
    theirs = steam_games()
    if path().exists():
        mine = _read()
    else:
        mine = [replace(e, prefix=str(steam.prefix_dir(e.appid))) for e in theirs]
        if mine:
            _write(mine)
    have = {e.appid for e in mine}
    return sorted(mine + [e for e in theirs if e.appid not in have], key=lambda e: e.name.lower())


def save(entry: LibraryEntry) -> None:
    """Add or replace one game in the list."""
    mine = _read() if path().exists() else entries()  # first start: take Steam's shortcuts along
    _write([e for e in mine if e.appid != entry.appid] + [entry])


def update(entry: LibraryEntry, **changes) -> LibraryEntry:
    """Change fields of a game and write them to the list only; nothing in Steam is touched."""
    new = replace(entry, **changes)
    save(new)
    return new


def remove(appid: int) -> None:
    if path().exists():
        _write([e for e in _read() if e.appid != appid])


def pending(e: LibraryEntry) -> bool:
    """Steam doesn't match the list yet: wanted but not synced, or synced and no longer wanted."""
    return (e.in_steam and not e.synced) or (not e.in_steam and e.steam_appid is not None)


def played(appid: int) -> None:
    """Remember when the game was started."""
    mine = _read()
    if any(e.appid == appid for e in mine):
        _write([replace(e, last_played=time.time()) if e.appid == appid else e for e in mine])


def prefix_of(appid: int) -> str:
    """Where this game's prefix was put, or "" for Steam's own folder."""
    return next((e.prefix for e in _read() if e.appid == appid), "")


def steam_prefix(appid: int) -> bool:
    """The game's prefix is in Steam's folder (protontricks only finds those)."""
    try:
        return steam.prefix_dir(appid).is_relative_to(steam.steam_root())
    except FileNotFoundError:
        return False


def find(query: str) -> LibraryEntry:
    """A game by id or (part of) its name."""
    games = entries()
    if query.isdigit():
        for e in games:
            if e.appid == int(query):
                return e
    exact = [e for e in games if e.name.lower() == query.lower()]
    hits = exact or [e for e in games if query.lower() in e.name.lower()]
    if len(hits) != 1:
        names = ", ".join(e.name for e in (hits or games))
        raise LookupError(f"{'No game' if not hits else 'Several games'} match “{query}”. Have: {names}")
    return hits[0]
