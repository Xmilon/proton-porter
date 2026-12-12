"""Compile a game's recorded shaders before it starts, like Steam's "Processing Vulkan shaders".

Steam records the pipelines a non-Steam game uses (steamapps/shadercache/<appid>/fozpipelinesv6) but only replays
them for Steam games. This replays them with Steam's own fossilize_replay into the game's driver caches
(runner.shader_env), after a driver update or a new recording, so the game finds them compiled.
"""

from __future__ import annotations

import glob
import os
import re
import signal
import subprocess
import threading
from pathlib import Path
from typing import Callable

from . import runner, steam

_OVERALL = re.compile(r"Overall (\d+) / (\d+)")


def binary() -> Path | None:
    try:
        p = steam.steam_root() / "ubuntu12_64/fossilize_replay"
    except FileNotFoundError:  # no Steam: nothing to compile with, skipped silently
        return None
    return p if p.is_file() else None


def recordings(appid: int) -> list[Path]:
    folder = runner.shader_base(appid) / "fozpipelinesv6"
    return sorted(p for p in folder.rglob("*.foz") if "whitelist" not in p.name and p.stat().st_size > 1024) \
        if folder.is_dir() else []


def driver_key() -> str:
    """Changes when the GPU driver changes: the NVIDIA version, and the Vulkan driver files' dates."""
    parts = []
    try:
        parts.append(Path("/proc/driver/nvidia/version").read_text().splitlines()[0])
    except (OSError, IndexError):
        pass
    for f in sorted(glob.glob("/usr/share/vulkan/icd.d/*.json") + glob.glob("/usr/lib*/libvulkan_*.so*")
                    + glob.glob("/usr/lib/*-linux-gnu/libvulkan_*.so*")):
        try:
            parts.append(f"{f}:{int(os.stat(f).st_mtime)}")
        except OSError:
            continue
    return "\n".join(parts)


def _key(appid: int) -> str:
    recs = "\n".join(f"{p}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in recordings(appid))
    return f"{driver_key()}\n{recs}"


def _stamp(appid: int) -> Path:
    return runner.state_dir() / "shaders" / str(appid)


def remember(appid: int) -> None:
    """The game just ran with this driver, so what it recorded is compiled already: no window next Play."""
    if recordings(appid):
        _stamp(appid).parent.mkdir(parents=True, exist_ok=True)
        _stamp(appid).write_text(_key(appid))


def needed(appid: int) -> bool:
    """Recorded shaders exist and weren't compiled for this driver yet."""
    if not binary() or not recordings(appid):
        return False
    try:
        return _stamp(appid).read_text() != _key(appid)
    except OSError:
        return True


def discrete_gpu() -> int:
    """Vulkan device index of the discrete GPU, which DXVK and vkd3d-proton pick for the game.
    shortcut: ignores DRI_PRIME/DXVK_FILTER_DEVICE_NAME in launch options; read them if a game picks another GPU."""
    try:
        out = subprocess.run(["vulkaninfo", "--summary"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.TimeoutExpired):
        return 0
    for m in re.finditer(r"GPU(\d+):\s*\n(?:\s+.*\n)*?\s+deviceType\s*=\s*(\w+)", out):
        if m.group(2).endswith("DISCRETE_GPU"):
            return int(m.group(1))
    return 0


def replay(appid: int, launch_options: str, progress: Callable[[float], None], cancel: threading.Event) -> bool:
    """Compile every recording; progress(0..1). True when done (and remembered), False when cancelled."""
    tool, recs = binary(), recordings(appid)
    if not tool or not recs:
        return True
    env = {**os.environ, **runner.shader_env(appid), **runner.parse_launch_options(launch_options)[0]}
    total = sum(p.stat().st_size for p in recs)
    done = 0
    device = str(discrete_gpu())
    for rec in recs:
        size = rec.stat().st_size
        proc = subprocess.Popen([str(tool), "--master-process", "--progress", "--num-threads", str(os.cpu_count() or 4),
                                 "--device-index", device, str(rec)], env=env, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, text=True, errors="replace",
                                start_new_session=True)
        def watch(p: subprocess.Popen = proc) -> None:
            while p.poll() is None:
                if cancel.wait(0.5):
                    try:  # the whole group: fossilize starts worker processes
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    return
        threading.Thread(target=watch, daemon=True).start()
        assert proc.stdout is not None
        for line in proc.stdout:
            m = _OVERALL.search(line)
            if m and int(m.group(2)):
                progress((done + size * int(m.group(1)) / int(m.group(2))) / total)
        proc.wait()
        if cancel.is_set():
            return False
        done += size
        progress(done / total)
    remember(appid)
    return True
