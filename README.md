# Proton Porter

Add a Windows game you already have on disk to Steam on Linux, with the Proton
fixes already applied. When it doesn't start, Proton Porter finds out why and
tries the fixes for you.

<p>
<img src="docs/screenshots/add.png" width="32%" alt="Add a game">
<img src="docs/screenshots/settings.png" width="32%" alt="Settings">
<img src="docs/screenshots/guide.png" width="32%" alt="Compatibility guide">
</p>

## What it does

Pick the game's `.exe` and Proton Porter:

- **Finds loader DLLs** next to the game (`winmm.dll`, `version.dll`, `dinput8.dll`, `dxgi.dll`...,
  as used by mod loaders, ASI loaders, ReShade and similar). Wine ignores these unless told
  otherwise, so it sets `WINEDLLOVERRIDES` for them.
- **Fixes `.bat` launchers** that end in `pause` + `taskkill` (they close the game at once under
  Proton) by writing a `-linux.bat` copy without those lines.
- **Warns about incomplete folders**: a DLL the `.exe` needs that is neither next to it nor part of
  Proton (say `UnityPlayer.dll`).
- **Adds it to Steam** as a non-Steam game: Proton version, icon from the `.exe`, a collection
  (default **Linux**), optional artwork from SteamGridDB. Adding the same game again updates the
  entry.
- **Can move the game folder** to your games folder (copies, checks the copy, then deletes the
  original; never a folder that is still being extracted).
- **Imports old saves** from folders you point it at (Documents, a Windows backup, Unity's
  `AppData/LocalLow`) into the game's Proton prefix, without starting the game.
- **Tells you what else to expect**: engine, 32/64-bit, anti-cheat, .NET/XNA, Visual C++
  redistributables, with the `protontricks` command to run if needed.

Also:

- **Install from an archive** (`.zip`, `.rar`, `.7z`, `.tar.*`): extracts, checks every file against
  the archive's listing (size and CRC), then opens the Add form. Links inside archives are refused.
- **Install a compressed repack**: checks the data files against the installer's MD5 list, runs the
  installer under Proton or the system's Wine with the install folder preset, then opens the Add form.
- **Scan folder**: lists every sub-folder that holds a game, picks the right `.exe`, and adds the
  ticked ones in one go.
- **Library**: every non-Steam game in your Steam library. Per game:
  - **Play**, with a Proton log kept if the game crashes.
  - **Fix it**: tests the game, applies the fixes its log points to (protontricks components,
    WineD3D), then tries other Proton versions, a fresh prefix and the system's Wine. Keeps the
    first setup that works.
  - **Test & diagnose**, **Latest log** (names the crashed module, a missing DLL, an error box or
    the game's own crash log), and **Log Steam launches** for games that only crash from Steam.
  - Choose what it **runs with**: any Proton, the system's Wine, or none (native Linux games).
  - A **launcher entry** with its own icon, and **Uninstall** (runs the game's uninstaller or moves
    the folder to the Trash; never deletes for good).
- **Emulator bundles** (Switch, GameCube/Wii, PS2/PS3 and similar emulators shipped with a game)
  are recognised, and the emulator can be added as a second Steam entry. Under Proton they get GameMode by default.
- **Game files (ROMs, disc images)**: drop one in the Add tab, or scan a folder of them; each becomes a
  Steam entry that starts it in a native emulator (installed one found; Flathub install offered on click),
  named from the file, in a collection per system. CLI: `add-rom`, `scan-roms`. Nothing is downloaded for you.
  Adding a game file also shows a short hint for the controller layout in Steam.
- **Known mods and loaders**: games that ship a Steam emulator or a loader DLL, and mod frameworks
  (BepInEx, MelonLoader, script extenders, ASI loaders, ReShade), are recognised with the settings
  each needs ([`known_mods.json`](proton_porter/data/known_mods.json)).
- **Compatibility guide** (menu): what works under Proton and what doesn't
  ([`guide.md`](proton_porter/data/guide.md)).
- **Settings**: games folder, Proton version, collection, launch switches, extra save folders,
  SteamGridDB key, test workspace (Hyprland with hypruse only), backups with a Restore button.
- **Updates**: checks GitHub for a newer version and installs it.

Steam rewrites its settings from memory, so Proton Porter closes Steam for a moment and reopens it.
It backs up `shortcuts.vdf`, `config.vdf` and the collections file to
`~/.local/state/proton-porter/backups/<date>` first.

## Install

Download from the [latest release](https://github.com/Xmilon/proton-porter/releases/latest):

| Distro | File | Install |
|---|---|---|
| Ubuntu 24.04+, Debian 13+, Mint 22+, Pop!_OS 24.04+ | `proton-porter_<version>_amd64.deb` | `sudo apt install ./proton-porter_*_amd64.deb` |
| Fedora 39+, Nobara | `proton-porter-<version>-1.x86_64.rpm` | `sudo dnf install ./proton-porter-*.rpm` |
| openSUSE Tumbleweed | the same `.rpm` | `sudo zypper install ./proton-porter-*.rpm` |
| Arch, Manjaro, CachyOS | `PKGBUILD` in the tarball | `makepkg -si` |
| Anything else | `proton-porter-<version>.tar.gz` | see below |

Each package is installed and started on its distro in CI before a release goes out.

```sh
tar xf proton-porter-<version>.tar.gz
cd proton-porter-<version>
./install.sh            # asks before installing missing packages
```

`install.sh` works with `pacman` (Arch), `apt` (Debian, Ubuntu), `dnf` (Fedora) and `zypper`
(openSUSE). The window needs **libadwaita 1.4 or newer** (Ubuntu 24.04, Fedora 39, Debian 13 or
later); the command line works without it. Python 3.10 or newer.

The installer, tests, command line and window were checked on Ubuntu 24.04, Debian 13, Fedora 41 and
openSUSE Tumbleweed in containers without Steam. Day-to-day use is on Arch with real games.

It shows up as **Proton Porter** in the app launcher. `./install.sh --remove` uninstalls it. There is
also a `PKGBUILD` (`makepkg -si`) and a single-file `proton-porter.pyz`.

### Other ways to install

- `pip install .` from a checkout: puts `proton-porter` on your PATH. Needs system PyGObject, GTK4 and
  libadwaita for the window (pip cannot install those); the command line only needs `vdf`.
- Steam Deck / SteamOS: the root is read-only, so system packages cannot be added. The command line
  should work with `pip install --user .` if `vdf` installs; the window needs libadwaita, which desktop
  mode may lack. Not tested.
- Steam installed as Flatpak or Snap is found automatically and restarted with its own command.

Testing a game: on Hyprland with `hypruse` installed, tests open on a separate workspace; elsewhere
they open on the current screen.

## Use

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
proton-porter list                     # non-Steam games in the library
proton-porter update --check
```

`add` options: `--name`, `--proton <internal name>` (also `system-wine` or `native`), `--dll NAME` /
`--no-dll NAME`, `--search DIR` (another place to look for saves), `--no-saves`, `--no-restart`,
`--mangohud`, `--gamemode`, `--log`, `--artwork`, `--with-emulator`. Run `proton-porter --help` for the
rest (`mods`, `diagnose`, `retry`, `steam-log`, `install-proton`).

## Shader compiling and stutter

- **Why the first run stutters:** your graphics driver turns each of a game's shaders into GPU code the first time
  the game needs it. Until that is done once, the game hitches whenever it meets a new one.
- **Compiling before Play:** Steam records which shaders a non-Steam game uses when you start it from Steam
  (`steamapps/shadercache/<appid>/fozpipelinesv6`; the debug setting "Record shaders on Play" turns that recorder on for Play too), but it only compiles them ahead of time for games bought on
  Steam. Proton Porter does it after you press Play, when there is something new to compile: a small window shows the
  progress, with **Skip** (start now) and **In background** (close the window; the game starts when it's done).
- **A cache per game, never cleared:** Play, Test and Fix it give each game its own shader cache of up to 10 GB in
  `steamapps/shadercache/<appid>`, the folder Steam uses too. The shared driver caches are smaller and throw old
  shaders away, so a big game had to compile them again on every start.
- **Only new shaders:** shaders already in that cache take almost no time. After a driver update every shader has to
  be compiled again, and Proton Porter offers to do that on the next Play.
- **DX11 mode for Unreal Engine games:** many Unreal games run in DirectX 12 by default and compile shaders while you
  play. If the game also has DirectX 11 built in, its settings show **DX11 mode**, which starts it with `-dx11`; DXVK
  then prepares shaders as they load, with much less stutter. Turn it off if the game won't start.
- **Limits:** Valve's pre-built shaders exist only for games bought on Steam. How fast compiling goes depends on your
  driver's compiler and CPU. The very first run of a game still stutters: a recording only helps the runs after it.
  Each run adds a new recording file, which is why recording on Play is a debug setting, off by default.

## Notes

- Launch arguments: Steam can't combine `VAR=... %command%` with arguments after `%command%` for
  non-Steam games, so when both are needed the arguments go in a small `<game>-linux.bat` next to
  the `.exe`.
- Games with kernel anti-cheat that hasn't been enabled for Proton won't run online whatever you do.
- Results vary by game and machine; the compatibility guide lists known problems.

## Disclaimer

Proton Porter is a tool for running Windows games **you are entitled to play** on Linux. It doesn't
include, download or point to any game, crack or copyrighted file. It can recognise modified game
files, because people use mods and fan patches. That doesn't mean using such files is allowed where
you live.

**You are responsible for what you run with it and for following the law and each game's licence.**
The author doesn't support piracy and isn't responsible for how the software is used. As the
[MIT licence](LICENSE) says, it comes as is, without any warranty. That includes changes it makes to
Steam's files: it backs them up first, but keep your own backups too.

Not affiliated with Valve, Steam, GOG, or any game, repack or tool named here. Names are used only to
describe compatibility.

## Made by

[Xmilon](https://github.com/Xmilon).

## Development

```sh
python3 -m proton_porter              # run from the source tree
python3 -m unittest discover tests    # tests use a fake Steam folder
scripts/build-release.sh              # dist/*.tar.gz and dist/proton-porter.pyz
```

`PROTON_PORTER_STEAM_ROOT=/some/copy` points it at a copy of a Steam folder; Steam
is never closed or opened in that mode.

The window code lives in `proton_porter/ui/` (one file per tab). Background work goes through
`ui/jobs.py`; failures land in `~/.local/state/proton-porter/app.log` and in an error dialog with
**Copy details**. CI (`.github/workflows/ci.yml`) runs ruff, mypy and the tests on Arch and Ubuntu, checks the Rust scanner against the Python one, and
builds the release files for `v*` tags. Locally: `ruff check proton_porter tests` and `mypy proton_porter`.

Optional Rust log scanner (`native/`, about 20x faster on big Proton logs; `install.sh` builds it when `cargo` is
there): `cd native && cargo build --release && cp target/release/lib_logscan.so ../proton_porter/_logscan.abi3.so`.
Without it, `diagnose.scan_text` (pure Python) gives the same results.
