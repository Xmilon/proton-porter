# Proton Porter: Windows games, repacks and emulator ROMs in Steam on Linux

Add Windows games, FitGirl / DODI repacks, SteamRIP-style archives and emulator ROMs to Steam as
non-Steam shortcuts, with Proton already set up.

Proton Porter is a GTK4 / libadwaita app (Python, with an optional small Rust log scanner). Point it
at a game, an installer, an archive or a ROM. It applies the usual Proton fixes, adds the entry to
Steam, and when a game won't start it reads the Proton log and tells you why.

<p>
<img src="docs/screenshots/library.png" width="32%" alt="Library">
<img src="docs/screenshots/game.png" width="32%" alt="Game page">
<img src="docs/screenshots/add.png" width="32%" alt="Add a game">
</p>

## Features

**Add games**
- Pick a game's `.exe`, scan a folder of games, or install from an archive (`.zip`, `.rar`, `.7z`,
  `.tar.*`) or a compressed installer / repack. Files are checked against the archive's listing or
  the installer's MD5 list, and the installer runs under Proton or the system's Wine.
- Adds a Steam entry: Proton version, icon from the `.exe`, a collection (default **Linux**),
  optional artwork from SteamGridDB. Adding the same game again updates the entry.
- Optionally moves the game folder to your games folder (copy, check, then delete the original).
- Emulator games: drop a ROM or disc image, or scan a folder. Each becomes a Steam entry that
  starts it in a native emulator, in a collection per system. Emulator bundles shipped with a game
  are recognised too.

**Proton fixes**
- Finds loader DLLs next to the game (`winmm.dll`, `version.dll`, `dinput8.dll`, `dxgi.dll`...;
  mod loaders, ASI loaders, ReShade) and sets `WINEDLLOVERRIDES` for them.
- Writes a `-linux.bat` copy of launchers that end in `pause` + `taskkill`.
- Warns about incomplete folders (a needed DLL that is missing) and says what else to expect:
  engine, 32/64-bit, anti-cheat, .NET/XNA, Visual C++ redistributables, with the `protontricks`
  command to run.
- Recognises known mods and loaders ([`known_mods.json`](proton_porter/data/known_mods.json)).
- Imports old saves (Documents, a Windows backup, Unity's `AppData/LocalLow`) into the game's
  Proton prefix.

**Fix and play**
- **Library** of your non-Steam games as a cover grid, with **Play** (the Proton log is kept if the
  game crashes).
- **Fix it**: tests the game, applies what its log points to, then tries other Proton versions, a
  fresh prefix and the system's Wine. Keeps the first setup that works.
- **Test & diagnose** and **Latest log** name the crashed module, a missing DLL or an error box.
- Per game: runner (any Proton, system Wine, native), launcher entry, **Uninstall** (moves the
  folder to the Trash).
- Per-game shader cache and shader compiling before Play, DX11 mode for Unreal games
  (see [below](#shader-compiling-and-stutter)).
- A [compatibility guide](proton_porter/data/guide.md) in the menu, and update checks.

**Steam is optional.** Proton Porter keeps its own game list and starts games itself, so adding, playing,
testing and changing settings never change anything in Steam. With Steam installed, each game can also appear in the
Steam library ("In the Steam library", then **Sync now**). Steam rewrites its settings from memory, so only
a sync closes Steam for a moment and reopens it, once for all pending games. Games that ship Steam's library
(`steam_api.dll`) can hang while Steam is closed, so Play and Test open Steam first if it is installed.
It first backs up `shortcuts.vdf`, `config.vdf` and the collections file to
`~/.local/state/proton-porter/backups/<date>`; Settings has a Restore button.

## Install

Download from the [latest release](https://github.com/Xmilon/proton-porter/releases/latest):

| Distro | File | Install |
|---|---|---|
| Ubuntu 24.04+, Debian 13+, Mint 22+, Pop!_OS 24.04+ | `proton-porter_<version>_amd64.deb` | `sudo apt install ./proton-porter_*_amd64.deb` |
| Fedora 39+, Nobara | `proton-porter-<version>-1.x86_64.rpm` | `sudo dnf install ./proton-porter-*.rpm` |
| openSUSE Tumbleweed | the same `.rpm` | `sudo zypper install ./proton-porter-*.rpm` |
| Arch, Manjaro, CachyOS | `PKGBUILD` in the tarball | `makepkg -si` |
| Anything else | `proton-porter-<version>.tar.gz` | see below |

Each package is installed and started on its distro in CI before a release goes out. There is also
a single-file `proton-porter.pyz`.

```sh
tar xf proton-porter-<version>.tar.gz
cd proton-porter-<version>
./install.sh            # asks before installing missing packages
```

`install.sh` works with `pacman`, `apt`, `dnf` and `zypper`. The window needs **libadwaita 1.4 or
newer** (Ubuntu 24.04, Fedora 39, Debian 13 or later); the command line works without it. Python
3.10 or newer. `./install.sh --remove` uninstalls it. It shows up as **Proton Porter** in the app
launcher.

Tested in containers without Steam on Ubuntu 24.04, Debian 13, Fedora 41 and openSUSE Tumbleweed.
Day-to-day use is on Arch with real games.

**Other ways**
- `pip install .` from a checkout puts `proton-porter` on your PATH. The window needs system
  PyGObject, GTK4 and libadwaita (pip can't install those); the command line only needs `vdf`.
- Steam Deck / SteamOS: the root is read-only. The command line should work with
  `pip install --user .`; the window needs libadwaita, which desktop mode may lack. Not tested.
- Steam installed as Flatpak or Snap is found automatically and restarted with its own command.

## Usage

Open it, then **Choose .exe...** (or drag the `.exe` onto the window). Check what it found, change
anything you want, and press **Add to Steam**. **Preview** shows exactly what will be written.

Command line:

```sh
proton-porter analyze "~/Games/Some Game/Game.exe"
proton-porter add GAME.exe --move-to ~/Games --collection Linux
proton-porter add GAME.exe --args=-windowed --env "DXVK_HUD=fps" --dry-run
proton-porter install-archive Game.zip --add
proton-porter install-repack ~/Downloads/Game --add
proton-porter fix "Some Game"          # test, apply fixes, try other Protons
proton-porter test "Some Game"         # one logged run, then a diagnosis
proton-porter logs "Some Game"         # newest log and what it says
proton-porter play "Some Game"         # run it; the log is kept if it crashes
proton-porter set-runner "Some Game" system-wine
proton-porter launcher "Some Game" on  # entry in the app launcher
proton-porter uninstall "Some Game"    # shows the plan; --yes to do it
proton-porter protons                  # Proton versions (and other runners)
proton-porter scan ~/Games
proton-porter add-rom / scan-roms      # emulator games
proton-porter list                     # non-Steam games in the library
proton-porter update --check
```

`add` options: `--name`, `--proton <internal name>` (also `system-wine` or `native`), `--dll NAME` /
`--no-dll NAME`, `--search DIR` (another place to look for saves), `--no-saves`, `--no-restart`,
`--mangohud`, `--gamemode`, `--log`, `--artwork`, `--with-emulator`. Run `proton-porter --help` for
the rest (`mods`, `diagnose`, `retry`, `steam-log`, `install-proton`).

Launch arguments: Steam can't combine `VAR=... %command%` with arguments after `%command%` for
non-Steam games, so when both are needed the arguments go in a small `<game>-linux.bat` next to the
`.exe`.

Testing a game: on Hyprland with `hypruse` installed, tests open on a separate workspace;
elsewhere they open on the current screen.

## Shader compiling and stutter

- **Why the first run stutters:** your graphics driver turns each shader into GPU code the first
  time the game needs it. Until that is done once, the game hitches on every new one.
- **Compiling before Play:** Steam records the shaders a non-Steam game uses when you start it from
  Steam (`steamapps/shadercache/<appid>/fozpipelinesv6`), but only compiles them ahead of time for
  games bought on Steam. Proton Porter does it after you press Play, when something is new. A small
  window shows progress, with **Skip** (start now) and **In background** (the game starts when it's
  done).
- **A cache per game, never cleared:** Play, Test and Fix it give each game its own shader cache of
  up to 10 GB in `steamapps/shadercache/<appid>`. The shared driver caches are smaller and drop old
  shaders, so big games had to recompile on every start.
- **Only new shaders:** shaders already cached take almost no time. After a driver update every
  shader has to be compiled again, and Proton Porter offers to do that on the next Play.
- **DX11 mode for Unreal Engine games:** many Unreal games default to DirectX 12 and compile shaders
  while you play. If the game also has DirectX 11, its settings show **DX11 mode**, which starts it
  with `-dx11`. Turn it off if the game won't start.
- **Limits:** Valve's pre-built shaders exist only for games bought on Steam. Speed depends on your
  driver and CPU. The very first run of a game still stutters. Recording shaders on Play is a debug
  setting, off by default, because each run adds a recording file.

## Troubleshooting and reporting problems

- Use **Fix it** or **Test & diagnose** on the game first, and check the compatibility guide.
- Games with kernel anti-cheat that isn't enabled for Proton won't run online whatever you do.
- Results vary by game and machine.
- Something wrong in the app itself: use **Report a problem** in the app. It opens a new GitHub
  issue in your browser. You can also
  [open one by hand](https://github.com/Xmilon/proton-porter/issues/new). Errors are logged in
  `~/.local/state/proton-porter/app.log`.

## Development

```sh
python3 -m proton_porter              # run from the source tree
python3 -m unittest discover tests    # tests use a fake Steam folder
scripts/build-release.sh              # dist/*.tar.gz and dist/proton-porter.pyz
ruff check proton_porter tests && mypy proton_porter
```

`PROTON_PORTER_STEAM_ROOT=/some/copy` points it at a copy of a Steam folder; Steam is never closed
or opened in that mode.

The window code is in `proton_porter/ui/` (one file per tab). Background work goes through
`ui/jobs.py`; failures land in `app.log` and in an error dialog with **Copy details**. CI
(`.github/workflows/ci.yml`) runs ruff, mypy and the tests on Arch and Ubuntu, checks the Rust
scanner against the Python one, and builds the release files for `v*` tags.

Optional Rust log scanner (`native/`, about 20x faster on big Proton logs; `install.sh` builds it
when `cargo` is there):

```sh
cd native && cargo build --release && cp target/release/lib_logscan.so ../proton_porter/_logscan.abi3.so
```

Without it, `diagnose.scan_text` (pure Python) gives the same results.

## Disclaimer

Proton Porter is a tool. It doesn't include, download or point to any game, ROM or copyrighted
file. What you add to it, and how you use it, is your decision, and you are responsible for
following the law where you live and each game's licence. It can recognise modified game files
because people use mods and fan patches; that doesn't mean using such files is allowed everywhere.

The software comes as is, without warranty, as the [MIT licence](LICENSE) says. That includes its
changes to Steam's files: it backs them up first, but keep your own backups too.

Not affiliated with Valve, Steam, GOG, or any game, installer or tool named here. Names are used
only to describe compatibility.

## License and credits

[MIT](LICENSE). Made by [Xmilon](https://github.com/Xmilon).
