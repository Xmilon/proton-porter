"""Start a game through Proton outside Steam's UI, with a Proton log, and watch it.

Games are only ever started on a workspace the caller names (`hypruse launch
--workspace N`), so a test never lands on the screen the user is working on.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import signal
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import config, steam
from .diagnose import Diagnosis, find_log, parse_file, parse_game_logs

Progress = Callable[[str, float | None], None]
TOKEN_VAR = "PROTON_PORTER_TEST"
WRAPPERS = ("gamemoderun", "mangohud")


@dataclass
class RunSpec:
    appid: int
    exe: Path
    start_dir: Path
    proton: steam.Proton
    launch_options: str = ""
    prefix: Path | None = None  # STEAM_COMPAT_DATA_PATH; None = the game's usual compatdata folder
    extra_env: dict[str, str] = field(default_factory=dict)


@dataclass
class RunResult:
    survived: bool
    seconds: float
    exit_code: int | None  # None = still running when the test ended
    log: Path | None
    diagnosis: Diagnosis
    proton: str = ""
    prefix: Path | None = None

    def line(self) -> str:
        if self.survived:
            return f"{self.proton}: still running after {self.seconds:.0f}s"
        how = f"exit code {self.exit_code}" if self.exit_code is not None else "hung or crashed"
        return f"{self.proton}: stopped after {self.seconds:.0f}s ({how})"


def parse_launch_options(options: str) -> tuple[dict[str, str], list[str], list[str]]:
    """'A=1 gamemoderun %command% -x' -> ({'A': '1'}, ['gamemoderun'], ['-x'])."""
    try:
        parts = shlex.split(options or "")
    except ValueError:
        parts = (options or "").split()
    if "%command%" in parts:
        i = parts.index("%command%")
        before, after = parts[:i], parts[i + 1:]
    else:
        before, after = [], parts
    env: dict[str, str] = {}
    wrappers: list[str] = []
    for p in before:
        if "=" in p and p.split("=", 1)[0].replace("_", "").isalnum():
            k, v = p.split("=", 1)
            env[k] = v
        elif Path(p).name in WRAPPERS:
            wrappers.append(p)
    return env, wrappers, after


def shader_base(appid: int) -> Path:
    """The game's shader cache folder: Steam's steamapps/shadercache/<appid> for games whose prefix is Steam's
    (kept where it is), else Proton Porter's own folder."""
    from . import library
    own = library.prefix_of(appid)
    try:
        root = steam.steam_root()
        if not own or Path(own).is_relative_to(root):
            return root / "steamapps/shadercache" / str(appid)
    except FileNotFoundError:
        pass
    return steam.own_dir() / "shadercache" / str(appid)


RECORDINGS_KEPT = 3


def record_env(appid: int) -> dict[str, str]:
    """Turn on Steam's shader recorder (its Vulkan layer, installed with Steam), as Steam does for its own launches,
    so the next Play after a driver update can compile them first (precompile)."""
    dump = shader_base(appid) / "fozpipelinesv6"
    dump.mkdir(parents=True, exist_ok=True)
    # Each run writes a whole new file per pipeline set (<name>.<hash>.N.foz); keep the newest few of each.
    # shortcut: older files may hold shaders the newest runs didn't reach; merge them if Steam's merge tool ships.
    sets: dict[str, list[Path]] = {}
    for f in dump.glob("steamapprun_pipeline_cache.*.foz"):
        sets.setdefault(f.name.rsplit(".", 2)[0], []).append(f)
    for files in sets.values():
        for old in sorted(files, key=lambda f: f.stat().st_mtime)[:-RECORDINGS_KEPT]:
            old.unlink(missing_ok=True)
    return {"ENABLE_VK_LAYER_VALVE_steam_fossilize_1": "1",
            "STEAM_FOSSILIZE_DUMP_PATH": str(dump / "steamapprun_pipeline_cache")}


def shader_env(appid: int) -> dict[str, str]:
    """Each game's own driver shader caches, where Steam keeps them (steamapps/shadercache/<appid>), big and never
    pruned: shared caches are capped (NVIDIA's at about 1 GB) and evict a big game's shaders, so it compiles them
    again on every start and stutters. Steam launches use the same folders, so both warm one cache."""
    base = shader_base(appid)
    (base / "nvidiav1").mkdir(parents=True, exist_ok=True)
    return {"__GL_SHADER_DISK_CACHE": "1", "__GL_SHADER_DISK_CACHE_PATH": str(base / "nvidiav1"),
            "__GL_SHADER_DISK_CACHE_SIZE": str(10 * 1024 ** 3), "__GL_SHADER_DISK_CACHE_SKIP_CLEANUP": "1",
            "MESA_SHADER_CACHE_DIR": str(base), "MESA_SHADER_CACHE_MAX_SIZE": "10G"}


def build_command(spec: RunSpec, log_dir: Path, token: str) -> tuple[list[str], dict[str, str]]:
    """The command and the extra environment (a dict, so it can go through `env`)."""
    opt_env, wrappers, args = parse_launch_options(spec.launch_options)
    prefix = spec.prefix or steam.prefix_dir(spec.appid)
    record = record_env(spec.appid) if config.Settings.load().record_shaders else {}
    env = {**shader_env(spec.appid), **record, **opt_env}  # the game's own launch options win
    env.update({
        "STEAM_COMPAT_DATA_PATH": str(prefix),
        "STEAM_COMPAT_CLIENT_INSTALL_PATH": str(steam.client_root()),
        "SteamGameId": str(spec.appid),
        "SteamAppId": str(spec.appid),
        "PROTON_LOG": "1",
        "PROTON_LOG_DIR": str(log_dir),
        TOKEN_VAR: token,
    })
    env.update(spec.extra_env)
    cmd = [w for w in wrappers if shutil.which(w)]
    from . import runners
    if runners.is_pseudo(spec.proton):
        # No Proton: plain Wine (own prefix) or the Linux program itself. Its stderr is the log.
        for k in ("STEAM_COMPAT_DATA_PATH", "PROTON_LOG", "PROTON_LOG_DIR"):
            env.pop(k, None)
        game = [str(spec.exe), *args]
        if spec.proton.internal == runners.WINE:
            env["WINEPREFIX"] = str(spec.prefix or runners.wine_prefix(spec.exe))
            env.setdefault("WINEDEBUG", "+loaddll,+seh")
            game = ["wine", *game]
        log = log_dir / f"steam-{spec.appid}.log"
        return ["sh", "-c", f'exec "$@" 2>>"{log}"', "sh", *cmd, *game], env
    umu = shutil.which("umu-run")
    if umu and steam.is_valve(spec.proton):  # Valve's builds need the Steam Runtime; umu brings it without Steam
        env.update(PROTONPATH=str(spec.proton.path), WINEPREFIX=str(prefix / "pfx"), GAMEID=f"umu-{spec.appid}",
                   STORE="none")
        return [*cmd, umu, str(spec.exe), *args], env
    cmd += [str(spec.proton.path / "proton"), "run", str(spec.exe), *args]
    return cmd, env


# Wine/Proton helper processes: they carry the token too but aren't the game.
INFRA = {"wineserver", "services.exe", "winedevice.exe", "plugplay.exe", "svchost.exe", "explorer.exe",
         "rpcss.exe", "tabtip.exe", "xalia.exe", "conhost.exe", "steam.exe", "start.exe", "cmd.exe",
         "rundll32.exe", "wineboot.exe", "winemenubuilder.exe", "mscorsvw.exe", "lsass.exe"}


def _game_pids(token: str) -> list[int]:
    """Windows programs of this run that are still alive, other than Wine's own helpers.
    Loaders (nvse_loader, launchers) exit after starting the game; the game shows up here."""
    needle = f"{TOKEN_VAR}={token}".encode()
    out = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if needle not in (proc / "environ").read_bytes().split(b"\0"):
                continue
            argv0 = (proc / "cmdline").read_bytes().split(b"\0")[0].decode(errors="replace")
        except OSError:
            continue
        name = argv0.replace("\\", "/").rsplit("/", 1)[-1].lower()
        if name.endswith(".exe") and name not in INFRA:
            out.append(int(proc.name))
    return out


def _kill_token(token: str, grace: float = 3.0) -> None:
    """End every process that carries this test's token (the game, wine, wineserver)."""
    needle = f"{TOKEN_VAR}={token}".encode()

    def mine() -> list[int]:
        out = []
        for proc in Path("/proc").iterdir():
            if proc.name.isdigit() and int(proc.name) != os.getpid():
                try:
                    if needle in (proc / "environ").read_bytes().split(b"\0"):
                        out.append(int(proc.name))
                except OSError:
                    continue
        return out

    for sig in (signal.SIGTERM, signal.SIGKILL):
        pids = mine()
        for pid in pids:
            try:
                os.kill(pid, sig)
            except OSError:
                pass
        end = time.time() + grace
        while time.time() < end and mine():
            time.sleep(0.2)
        if not mine():
            return


def _launch(cmd: list[str], env: dict[str, str], cwd: Path, workspace: int | None,
            pidfile: Path, rcfile: Path) -> None:
    # Wrapper records the exit code, since `hypruse launch` doesn't hand the process back.
    script = f'echo $$ > "{pidfile}"; "$@"; echo $? > "{rcfile}"'
    inner = ["env", *[f"{k}={v}" for k, v in env.items()], "sh", "-c", script, "sh", *cmd]
    if workspace is not None and workspace_support():
        res = subprocess.run(["hypruse", "launch", "--workspace", str(workspace), "--", *inner],
                             cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        # 4 = started, but no window within 8 s (first start, prefix being built): fine,
        # herd_windows() moves late windows to the workspace while the run lasts.
        if res.returncode not in (0, 4):
            raise RuntimeError(f"hypruse couldn't start the game: {res.stderr.strip() or res.returncode}")
    else:
        subprocess.Popen(inner, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, start_new_session=True)


def herd_windows(appid: int, workspace: int, exe_name: str = "") -> None:
    """Move this game's windows onto the workspace: class steam_app_<appid> under Proton,
    the .exe's name (e.g. "game.exe") under plain Wine."""
    try:
        import json
        out = subprocess.run(["hyprctl", "clients", "-j"], capture_output=True, text=True, timeout=5).stdout
        for c in json.loads(out or "[]"):
            mine = c.get("class") == f"steam_app_{appid}" or (exe_name and c.get("class", "").lower() == exe_name)
            if mine and c.get("workspace", {}).get("id") != workspace:
                subprocess.run(["hypruse", "hypr", "move_window", c["address"], str(workspace)],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass


def workspace_support() -> bool:
    """Games can be started on a chosen workspace (Hyprland with hypruse). Elsewhere they open
    on the current screen."""
    return bool(shutil.which("hypruse")) and bool(os.environ.get("HYPRLAND_INSTANCE_SIGNATURE"))


def where(workspace: int | None) -> str:
    """Where a test run will show up, for messages."""
    if workspace is not None and workspace_support():
        return f"on workspace {workspace}"
    return "on this screen"


def state_dir() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "proton-porter"


def run_test(spec: RunSpec, workspace: int | None, seconds: float = 60, progress: Progress = lambda *_: None,
             poll: float = 0.5) -> RunResult:
    """Start the game, wait up to `seconds`, then stop it and read the log.

    survived = still running at the end and the log shows no crash.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S")
    token = uuid.uuid4().hex
    log_dir = state_dir() / "logs" / f"{spec.appid}-{stamp}-{spec.proton.internal}"
    log_dir.mkdir(parents=True, exist_ok=True)
    from . import runners
    if spec.proton.internal == runners.WINE:
        spec_prefix = spec.prefix or runners.wine_prefix(spec.exe)
    elif spec.proton.internal == runners.NATIVE:
        spec_prefix = None
    else:
        spec_prefix = spec.prefix or steam.prefix_dir(spec.appid)
    if spec_prefix:
        spec_prefix.mkdir(parents=True, exist_ok=True)
    cmd, env = build_command(spec, log_dir, token)
    pidfile, rcfile = log_dir / "pid", log_dir / "exit-code"
    cwd = spec.start_dir if spec.start_dir.is_dir() else spec.exe.parent
    if not runners.is_pseudo(spec.proton) and steam.uses_steam(cwd):
        # progress raises when the user cancels
        steam.ensure_steam(lambda: progress("Opening Steam, which this game uses", 0.0))
    progress(f"Starting with {spec.proton.display} {where(workspace)}", None)
    _launch(cmd, env, cwd, workspace, pidfile, rcfile)
    t0 = time.time()
    code: int | None = None
    exited_at: float | None = None  # when the launched program itself ended
    try:
        while time.time() - t0 < seconds:
            if exited_at is None and rcfile.exists():
                try:
                    code = int(rcfile.read_text().strip() or 0)
                except ValueError:
                    code = -1
                exited_at = time.time()
            if exited_at is not None and not _game_pids(token) and time.time() - exited_at > 3:
                break  # nothing of the game left (3 s grace for a loader's child to appear)
            progress(f"Running with {spec.proton.display}", min((time.time() - t0) / seconds, 1.0))
            if workspace is not None and workspace_support():
                herd_windows(spec.appid, workspace, spec.exe.name.lower())
            time.sleep(poll)
    finally:
        _kill_token(token)
    took = time.time() - t0
    log = find_log(log_dir, spec.appid)
    diagnosis = parse_file(log, spec.appid) if log else Diagnosis()
    diagnosis.findings += parse_game_logs(cwd, t0)
    alive_at_end = took >= seconds  # the loop only runs out of time while something of the game lives
    if alive_at_end and code is not None:
        code = None  # a loader exited, but the game it started was still running
    survived = alive_at_end and not diagnosis.crashed and not diagnosis.game_log_errors
    result = RunResult(survived, took, code, log, diagnosis, spec.proton.display, spec_prefix)
    _record(log_dir, result)
    return result


def spec_for(entry: steam.LibraryEntry, tools: list[steam.Proton]) -> RunSpec:
    from . import runners
    tool = next((t for t in tools if t.internal == entry.tool), None) or runners.pseudo(entry.tool)
    if tool is None:  # a real Proton; never "native" for a Windows game
        tool = steam.default_proton([t for t in tools if not runners.is_pseudo(t)])
    if tool is None:
        raise RuntimeError("No Proton found")
    return RunSpec(entry.appid, entry.exe, entry.start_dir, tool, entry.launch_options,
                   Path(entry.prefix) if entry.prefix else None, dict(entry.extra_env))



def _candidate_logs(appid: int, game_dir: Path | None = None) -> list[Path]:
    """Proton logs that may belong to this game: test/play runs, and logs Steam wrote to ~
    (Steam names them after the id it passes, which can be the game's steam_appid.txt)."""
    out = [log for run in (state_dir() / "logs").glob(f"{appid}-*") if (log := find_log(run, appid))]
    ids = {str(appid)}
    if game_dir:
        try:
            ids.add((game_dir / "steam_appid.txt").read_text().strip())
        except OSError:
            pass
    out += [p for i in ids if i and (p := Path.home() / f"steam-{i}.log").is_file()]
    return out


def latest_log(appid: int, game_dir: Path | None = None) -> Path | None:
    """The newest Proton log for this game, from any source."""
    logs = _candidate_logs(appid, game_dir)
    return max(logs, key=lambda p: p.stat().st_mtime) if logs else None


def latest_report(entry: steam.LibraryEntry) -> tuple[str, Path | None]:
    """Readable summary of the newest Proton log and the game's own crash logs, plus a folder to open."""
    from .diagnose import parse_game_logs
    stamp = lambda p: time.strftime("%Y-%m-%d %H:%M", time.localtime(p.stat().st_mtime))  # noqa: E731
    lines: list[str] = []
    log = latest_log(entry.appid, entry.start_dir)
    if log:
        lines.append(f"Proton log ({stamp(log)}):\n{log}")
        lines += [f"  • {x}" for x in parse_file(log, entry.appid).summary()]
    else:
        lines.append("No Proton log yet. Use “Test & diagnose”, or Play (it keeps the log if the game crashes).")
    own = parse_game_logs(entry.start_dir)
    if own:
        lines.append("\nThe game's own crash log:")
        for f in own:
            lines.append(f"  • {f.message}" + (f"\n    -> {f.fix}" if f.fix else ""))
    return "\n".join(lines), (log.parent if log else entry.start_dir)


def find_entry(query: str) -> steam.LibraryEntry:
    """A library game by id or (part of) its name."""
    from . import library
    return library.find(query)


def _alive(pid: int) -> bool:
    """Running, not a zombie: a killed wrapper we started stays a zombie until reaped, and would look alive."""
    try:
        os.kill(pid, 0)
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def prune_logs(keep: int = 20) -> None:
    runs = sorted((p for p in (state_dir() / "logs").glob("*") if not p.name.endswith("-steam")),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    for old in runs[keep:]:
        shutil.rmtree(old, ignore_errors=True)


_STOPPED: set[str] = set()  # tokens of games the user stopped


def stop(token: str) -> None:
    """End a game started by play(); play() then returns without calling it a crash."""
    _STOPPED.add(token)
    _kill_token(token)


WALLPAPER = "owed.service"  # Omarchy's live wallpaper: its renderer keeps about 1 GB of video memory, even paused
# shortcut: counts games in this process only; a second Proton Porter process playing at once may restart it early.
_wallpaper = {"games": 0, "stopped": False}
_wallpaper_lock = threading.Lock()


def _hold_wallpaper(start_game: bool) -> None:
    """Stop the live wallpaper while any game plays (setting stop_wallpaper); start it again after the last one."""
    if not config.Settings.load().stop_wallpaper or not shutil.which("systemctl"):
        return
    with _wallpaper_lock:
        _wallpaper["games"] += 1 if start_game else -1
        try:
            if start_game and _wallpaper["games"] == 1:
                active = subprocess.run(["systemctl", "--user", "is-active", "--quiet", WALLPAPER], timeout=10)
                if active.returncode == 0:
                    subprocess.run(["systemctl", "--user", "stop", WALLPAPER], timeout=30)
                    _wallpaper["stopped"] = True
            elif not start_game and _wallpaper["games"] <= 0:
                _wallpaper["games"] = 0
                if _wallpaper["stopped"]:
                    subprocess.run(["systemctl", "--user", "start", WALLPAPER], timeout=30)
                    _wallpaper["stopped"] = False
        except (OSError, subprocess.SubprocessError):
            pass  # the wallpaper is a nicety; never block a game on it


def play(spec: RunSpec, poll: float = 1.0, keep_logs: int = 20, token: str = "") -> RunResult:
    """Run the game until it ends; see _play. The live wallpaper is stopped meanwhile when the setting is on."""
    _hold_wallpaper(True)
    try:
        return _play(spec, poll, keep_logs, token)
    finally:
        _hold_wallpaper(False)


def _play(spec: RunSpec, poll: float = 1.0, keep_logs: int = 20, token: str = "") -> RunResult:
    """Run the game until it ends, with a Proton log. The log is kept only if it crashed
    (non-zero exit, or a crash in the log); a clean exit deletes it. Blocks. Pass `token` to stop() it."""
    from . import library
    library.played(spec.appid)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    log_dir = state_dir() / "logs" / f"{spec.appid}-{stamp}-play"
    log_dir.mkdir(parents=True, exist_ok=True)
    from . import runners
    prefix = None if runners.is_pseudo(spec.proton) else (spec.prefix or steam.prefix_dir(spec.appid))
    if prefix:
        prefix.mkdir(parents=True, exist_ok=True)
    token = token or uuid.uuid4().hex
    cmd, env = build_command(spec, log_dir, token)
    pidfile, rcfile = log_dir / "pid", log_dir / "exit-code"
    cwd = spec.start_dir if spec.start_dir.is_dir() else spec.exe.parent
    if prefix and steam.uses_steam(cwd):
        steam.ensure_steam(lambda: token in _STOPPED)
        if token in _STOPPED:  # stopped while Steam was opening
            _STOPPED.discard(token)
            shutil.rmtree(log_dir, ignore_errors=True)
            return RunResult(True, 0, None, None, Diagnosis(), spec.proton.display, prefix)
    _launch(cmd, env, cwd, None, pidfile, rcfile)
    t0 = time.time()
    code: int | None = None
    exited_at: float | None = None
    game_seen = False
    while True:
        if exited_at is None:
            if rcfile.exists():
                try:
                    code = int(rcfile.read_text().strip() or 0)
                except ValueError:
                    code = -1
                exited_at = time.time()
            elif pidfile.exists() and not _alive(int(pidfile.read_text().strip() or 0)):
                code, exited_at = -1, time.time()  # killed before it could record an exit code
        if exited_at is not None:
            if _game_pids(token):
                game_seen = True  # a loader ended, the game it started is running
            elif time.time() - exited_at > 3:
                break
        time.sleep(poll)
    if token in _STOPPED:  # the user pressed Stop: no crash, no verdict
        _STOPPED.discard(token)
        shutil.rmtree(log_dir, ignore_errors=True)
        return RunResult(True, time.time() - t0, None, None, Diagnosis(), spec.proton.display, prefix)
    if game_seen:
        code = None  # the loader's exit code says nothing about the game: judge by the logs
    log = find_log(log_dir, spec.appid)
    diagnosis = parse_file(log, spec.appid) if log else Diagnosis()
    diagnosis.findings += parse_game_logs(cwd, t0)
    crashed = (code is not None and code != 0) or diagnosis.crashed or diagnosis.game_log_errors
    result = RunResult(not crashed, time.time() - t0, code, log if crashed else None, diagnosis,
                       spec.proton.display, prefix)
    if crashed:
        (log_dir / "diagnosis.txt").write_text("\n".join(diagnosis.summary()) + f"\nexit code: {code}\n")
        _record(log_dir, result)
        prune_logs(keep_logs)
    elif result.seconds >= PLAY_PROOF:  # a long clean run is evidence it works: keep only the verdict
        for f in log_dir.iterdir():
            f.unlink()
        _record(log_dir, result)
        prune_logs(keep_logs)
    else:
        shutil.rmtree(log_dir, ignore_errors=True)
    return result


def steam_log_dir(appid: int) -> Path:
    return state_dir() / "logs" / f"{appid}-steam"


VRAM_FLAG = "no_upload_hvv"  # vkd3d-proton: keep upload buffers out of video memory


def vram_saving(options: str) -> bool:
    return any(w.startswith("VKD3D_CONFIG=") and VRAM_FLAG in w[13:].strip("\"'").split(",")
               for w in shlex.split(options or ""))


def with_vram_saving(options: str, on: bool) -> str:
    """Launch options with VKD3D_CONFIG=no_upload_hvv on or off; other VKD3D_CONFIG flags stay."""
    words = shlex.split(options or "")
    if "%command%" not in words:
        if words:
            raise RuntimeError("This game passes arguments without %command%, so a variable can't be added.")
        words = ["%command%"]
    flags: list[str] = []
    rest = []
    for w in words:
        if w.startswith("VKD3D_CONFIG=") and words.index(w) < words.index("%command%"):
            flags += [f for f in w[13:].split(",") if f and f != VRAM_FLAG]
        else:
            rest.append(w)
    if on:
        flags.append(VRAM_FLAG)
    if flags:
        rest.insert(0, f"VKD3D_CONFIG={','.join(flags)}")
    def q(w: str) -> str:  # quote only the value of VAR=value, or the shell stops seeing an assignment
        k, eq, v = w.partition("=")
        if eq and k.replace("_", "").isalnum() and w != "%command%":
            return f"{k}={shlex.quote(v)}" if shlex.quote(v) == v else f'{k}="{v}"'
        return w if w == "%command%" else shlex.quote(w)
    return "" if rest == ["%command%"] else " ".join(q(w) for w in rest)


CAP_ARG = re.compile(r"^-ini:Engine:.*r\.Streaming\.PoolSize=(\d+)")


def texture_cap(options: str) -> int | None:
    """The Unreal texture memory limit (MB) set in the launch options, or None."""
    for w in shlex.split(options or ""):
        m = CAP_ARG.match(w)
        if m:
            return int(m.group(1))
    return None


def with_texture_cap(options: str, mb: int | None) -> str:
    """Launch options with Unreal's texture streaming pool limited to mb (None removes it). A command-line
    -ini: override, because games delete a user Engine.ini that only holds it."""
    words = [w for w in shlex.split(options or "") if not CAP_ARG.match(w)]
    if mb:
        words.append(f"-ini:Engine:[SystemSettings]:r.Streaming.PoolSize={mb},"
                     "[SystemSettings]:r.Streaming.LimitPoolSizeToVRAM=1")
    before = words.index("%command%") if "%command%" in words else 0

    def q(i: int, w: str) -> str:  # quote only the value of VAR=value, or the shell stops seeing an assignment
        k, eq, v = w.partition("=")
        if i < before and eq and k.replace("_", "").isalnum():
            return f"{k}={shlex.quote(v)}" if shlex.quote(v) == v else f'{k}="{v}"'
        return w if w == "%command%" else shlex.quote(w)
    return "" if words == ["%command%"] else " ".join(q(i, w) for i, w in enumerate(words))


def steam_logging(options: str) -> bool:
    return "PROTON_LOG=1" in (options or "").split()


def with_steam_logging(options: str, appid: int, on: bool) -> str:
    """Launch options with PROTON_LOG on or off, so launches from Steam leave a log Proton Porter reads."""
    words = [w for w in shlex.split(options or "") if not w.startswith(("PROTON_LOG=", "PROTON_LOG_DIR="))]
    if "%command%" not in words:
        if words:  # plain arguments: Steam can't combine them with variables for non-Steam games
            raise RuntimeError("This game passes arguments without %command%, so a log variable can't be added. "
                               "Use “Test & diagnose” instead.")
        words = ["%command%"]
    if on:
        words = ["PROTON_LOG=1", f"PROTON_LOG_DIR={steam_log_dir(appid)}"] + words
    if on:
        steam_log_dir(appid).mkdir(parents=True, exist_ok=True)

    def q(w: str) -> str:  # quote only the value of VAR=value, or the shell stops seeing an assignment
        if w == "%command%":
            return w
        k, eq, v = w.partition("=")
        if eq and k.replace("_", "").isalnum() and words.index(w) < words.index("%command%"):
            return f"{k}={shlex.quote(v)}" if shlex.quote(v) == v else f'{k}="{v}"'
        return shlex.quote(w)
    out = " ".join(q(w) for w in words)
    return "" if out == "%command%" else out


# Library badges: (key, label). The label is always shown, so meaning never rests on colour alone.
STATUSES = {"works": "Works", "fix": "Needs a fix", "untested": "Not tested", "anticheat": "Anti-cheat"}


# shortcut: a clean Play counts as "Works" after this long; a real check would need to see the game's menu.
PLAY_PROOF = 60


def _record(log_dir: Path, res: RunResult) -> None:
    """Write the run's verdict, the only thing the Library badge reads."""
    kinds = {f.kind for f in res.diagnosis.findings}
    key = "works" if res.survived else "anticheat" if "anticheat" in kinds else "fix"
    (log_dir / "result").write_text(key)


def status(entry: steam.LibraryEntry) -> str:
    """Badge key from the newest run with a verdict (Test, Fix it, a long clean Play, or a crash).
    Logs without one (Steam launches, older runs) prove nothing: "untested". Reads no logs, so it is cheap.
    shortcut: prune_logs can drop the run that held the verdict; the badge then falls back to "untested"."""
    runs = [p for p in (state_dir() / "logs").glob(f"{entry.appid}-*")
            if (p / "result").is_file() or (p / "diagnosis.txt").is_file()]
    if not runs:
        from .repack import needs_fix
        return "fix" if needs_fix(entry.exe.parent) else "untested"
    newest = max(runs, key=lambda p: p.stat().st_mtime)
    try:
        key = (newest / "result").read_text().strip()
    except OSError:
        return "fix"  # a crash kept by Play before verdicts were recorded
    return key if key in STATUSES else "untested"


def with_game_arg(options: str, arg: str, on: bool) -> str:
    """Launch options with a game argument (like -dx11) added or removed."""
    out = re.sub(rf"(?<!\S){re.escape(arg)}(?!\S)", "", options or "")
    out = re.sub(r"\s+", " ", out).strip()
    if not on:
        return out
    words = shlex.split(out)
    if "%command%" in words and words.index("%command%") > 0:
        raise RuntimeError("This game's launch options set variables (like the Steam log), and Steam can't add "
                           "arguments to those for non-Steam games. Turn off “Log Steam launches” first.")
    return f"{out} {arg}".strip()
