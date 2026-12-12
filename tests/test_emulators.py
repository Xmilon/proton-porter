import os
import stat
import tempfile
import unittest
from pathlib import Path

from proton_porter import emulators, knowledge

OLD_SUFFIXES = (".nsp", ".xci", ".nca", ".nup", ".nro", ".iso", ".wbfs", ".rvz", ".gcm", ".chd", ".cue",
                ".pkg", ".3ds", ".cia", ".cci", ".wua", ".rpx", ".wud", ".xex", ".gba", ".nds", ".cso", ".pbp")
OLD_STEMS = ["lichii", "fritchii", "eden", "yuzu", "suyu", "sudachi", "citron", "ryujinx", "cemu", "rpcs3",
             "dolphin", "pcsx2-qt", "pcsx2", "duckstation-qt-x64-releaseltcg", "duckstation", "ppssppwindows64",
             "ppsspp", "xenia", "xenia_canary", "retroarch", "ares", "mgba", "melonds", "azahar", "citra",
             "citra-qt", "lime3ds", "shadps4", "vita3k"]
KEYS = {"id", "name", "system", "collection", "windows_exes", "flatpak", "linux_bins", "appimage",
        "rom_suffixes", "args", "user_data", "notes"}


def script(path: Path, body: str = "exit 0"):
    path.write_text("#!/bin/sh\n" + body + "\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class Catalogue(unittest.TestCase):
    def test_entries_complete(self):
        ids = [e["id"] for e in emulators.load()]
        self.assertEqual(len(ids), len(set(ids)))
        for e in emulators.load():
            self.assertTrue(KEYS <= e.keys(), e["id"])

    def test_old_data_kept(self):
        for stem in OLD_STEMS:
            self.assertIn(stem, knowledge.EMULATORS)
            self.assertEqual(emulators.by_exe_stem(stem)["name"], knowledge.EMULATORS[stem])
        self.assertEqual(knowledge.EMULATORS["dolphin"], "Dolphin (GameCube/Wii)")
        self.assertTrue(set(OLD_SUFFIXES) <= set(knowledge.ROM_SUFFIXES))

    def test_for_rom(self):
        self.assertEqual([e["id"] for e in emulators.for_rom("/x/Game.RVZ")], ["dolphin"])
        self.assertGreater(len(emulators.for_rom("a.iso")), 2)
        self.assertEqual(emulators.for_rom("a.txt"), [])

    def test_command(self):
        dolphin = emulators.by_exe_stem("dolphin")
        self.assertEqual(emulators.command(dolphin, ["dolphin-emu"], "/r/g.rvz"), ["dolphin-emu", "-b", "-e", "/r/g.rvz"])
        self.assertEqual(emulators.command(emulators.by_exe_stem("mgba"), ["m"], "g.gba"), ["m", "g.gba"])
        self.assertEqual(emulators.install_command(dolphin),
                         ["flatpak", "install", "--user", "-y", "flathub", "org.DolphinEmu.dolphin-emu"])
        self.assertIsNone(emulators.install_command(emulators.by_exe_stem("xenia")))


class FindNative(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.saved = {k: os.environ.get(k) for k in ("PATH", "HOME")}
        os.environ["PATH"] = str(self.bin)
        os.environ["HOME"] = str(self.tmp / "home")
        self.dolphin = emulators.by_exe_stem("dolphin")

    def tearDown(self):
        import shutil
        for k, v in self.saved.items():
            os.environ.pop(k, None) if v is None else os.environ.update({k: v})
        shutil.rmtree(self.tmp)

    def test_nothing(self):
        self.assertIsNone(emulators.find_native(self.dolphin))

    def test_path_binary(self):
        script(self.bin / "dolphin-emu")
        self.assertEqual(emulators.find_native(self.dolphin), [str(self.bin / "dolphin-emu")])

    def test_flatpak_first(self):
        script(self.bin / "dolphin-emu")
        script(self.bin / "flatpak", '[ "$1" = info ] && [ "$2" = org.DolphinEmu.dolphin-emu ]')
        self.assertEqual(emulators.find_native(self.dolphin), ["flatpak", "run", "org.DolphinEmu.dolphin-emu"])
        script(self.bin / "flatpak", "exit 1")  # not installed: falls back to PATH
        self.assertEqual(emulators.find_native(self.dolphin), [str(self.bin / "dolphin-emu")])

    def test_appimage(self):
        apps = self.tmp / "home/Applications"
        apps.mkdir(parents=True)
        (apps / "RPCS3-v0.0.30.AppImage").write_text("x")
        self.assertEqual(emulators.find_native(emulators.by_exe_stem("rpcs3")),
                         [str(apps / "RPCS3-v0.0.30.AppImage")])


try:
    import test_core
except ImportError:  # run from another directory
    from tests import test_core


class EmulatorSandbox(test_core.SandboxBase):
    def test_emulator_entry_follows_move(self):
        from proton_porter import steam
        from proton_porter.analyze import analyze
        from proton_porter.apply import Choices, Job, apply_many
        emu = self.exe.with_name("dolphin.exe")
        emu.write_bytes(self.exe.read_bytes())
        game = analyze(self.exe, [])
        ea = analyze(emu, [])
        fake = steam.Proton("proton_experimental", "Proton - Experimental", self.tmp)
        user = steam.users()[0]
        jobs = [Job(game, "", Choices(name="My Game", proton=fake, user=user, move_to=self.tmp / "Games")),
                Job(ea, "", Choices(name="My Game (emulator)", proton=fake, user=user, move_to=None))]
        results = apply_many(jobs, reopen_steam=False)
        self.assertFalse(any(isinstance(r, Exception) for r in results), results)
        self.assertTrue(results[1].exe.exists(), results[1].exe)
        self.assertEqual(results[1].exe, self.tmp / "Games/My Game/Binaries/Win64/dolphin.exe")

    def rom_setup(self):
        from proton_porter import steam
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        script(self.bin / "dolphin-emu")
        self.roms = self.tmp / "roms"
        self.roms.mkdir()
        for n in ("Some Game (USA).rvz", "Other [0100ABC][v0].rvz"):
            (self.roms / n).write_text("x")
        self.dolphin = emulators.by_exe_stem("dolphin")
        self.native = [str(self.bin / "dolphin-emu")]
        return steam.users()[0]

    def shortcuts(self):
        import vdf
        from proton_porter import steam
        data = vdf.binary_loads((steam.users()[0].config / "shortcuts.vdf").read_bytes())
        return list(data["shortcuts"].values())

    def games(self):
        from proton_porter import library
        return {e.name: e for e in library.entries()}

    def test_roms_share_an_exe_but_stay_separate(self):
        from proton_porter.apply import apply_many
        user = self.rom_setup()
        jobs = [emulators.rom_job(self.roms / n, self.dolphin, self.native, user)
                for n in ("Some Game (USA).rvz", "Other [0100ABC][v0].rvz")]
        res = apply_many(jobs, reopen_steam=False)
        self.assertFalse(any(isinstance(r, Exception) for r in res), res)
        sc = self.shortcuts()
        self.assertEqual(sorted(e["AppName"] for e in sc), ["Other", "Some Game"])
        self.assertEqual({e.exe for e in self.games().values()}, {self.bin / "dolphin-emu"})
        self.assertEqual(len({r.appid for r in res}), 2)
        game = self.games()["Some Game"]
        self.assertIn(f"'{self.roms}/Some Game (USA).rvz'", game.launch_options)
        self.assertTrue(game.launch_options.startswith("-b -e "))
        self.assertEqual(game.start_dir, self.roms)
        # same ROM again: updated, not duplicated; collection is the system's
        again = apply_many([emulators.rom_job(self.roms / "Some Game (USA).rvz", self.dolphin, self.native,
                                              user, collection="Mine")], reopen_steam=False)[0]
        self.assertTrue(again.updated)
        self.assertEqual(again.appid, res[0].appid)
        self.assertEqual(len(self.shortcuts()), 2)
        from proton_porter import steam
        self.assertEqual(sorted(steam.collections(user)), sorted({self.dolphin["collection"], "Mine"}))

    def test_rom_never_replaces_a_game_of_the_same_name(self):
        from proton_porter import steam
        from proton_porter.apply import apply_many
        user = self.rom_setup()
        steam.write_shortcut(user, steam.Shortcut("Some Game", self.exe, self.exe.parent))
        apply_many([emulators.rom_job(self.roms / "Some Game (USA).rvz", self.dolphin, self.native, user)],
                   reopen_steam=False)
        self.assertEqual(len(self.shortcuts()), 2)

    def test_normal_games_still_match_by_exe(self):
        from proton_porter import steam
        user = steam.users()[0]
        a = steam.write_shortcut(user, steam.Shortcut("A", self.exe, self.exe.parent))
        b = steam.write_shortcut(user, steam.Shortcut("Renamed", self.exe, self.exe.parent))
        self.assertEqual((b[0], b[1]), (a[0], True))
        self.assertEqual(len(self.shortcuts()), 1)

    def test_scan_and_cli(self):
        import contextlib
        import io
        from proton_porter import cli
        self.rom_setup()
        sub = self.roms / "sub"
        sub.mkdir()
        (sub / "disc.cue").write_text("x")
        (sub / "disc.bin").write_text("x")
        (self.roms / "notes.txt").write_text("x")
        found = emulators.scan_roms(self.roms)
        self.assertEqual([p.name for p, _ in found if p.parent == sub], ["disc.cue"])
        self.assertEqual(len(found), 3)
        saved = os.environ["PATH"]
        os.environ["PATH"] = str(self.bin)  # no real emulator or flatpak
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "cfg")  # never the real settings
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["scan-roms", str(self.roms)]), 0)
            self.assertIn("[x] dolphin", out.getvalue())
            self.assertIn("Some Game", out.getvalue())
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["add-rom", str(self.roms / "Some Game (USA).rvz"), "--name", "SG",
                                           "--no-artwork"]), 0)
            self.assertEqual([e["AppName"] for e in self.shortcuts()], ["SG"])
            err = io.StringIO()
            with contextlib.redirect_stderr(err):
                self.assertEqual(cli.main(["add-rom", str(sub / "disc.cue")]), 1)
            self.assertIn("flatpak install", err.getvalue())
        finally:
            os.environ["PATH"] = saved
            os.environ.pop("XDG_CONFIG_HOME", None)

    def bundle_setup(self):
        """A fake Windows Dolphin bundle, a fake native dolphin-emu on PATH, HOME in the sandbox."""
        self.rom_setup()
        self.saved_env = {k: os.environ.get(k) for k in ("PATH", "HOME", "XDG_CONFIG_HOME")}
        os.environ.update(PATH=str(self.bin), HOME=str(self.tmp / "home"), XDG_CONFIG_HOME=str(self.tmp / "cfg"))
        self.addCleanup(lambda: [os.environ.pop(k, None) if v is None else os.environ.update({k: v})
                                 for k, v in self.saved_env.items()])
        self.bundle = self.tmp / "Dolphin Bundle"
        user = self.bundle / "User"
        for rel in ("GC/card.raw", "Config/Dolphin.ini", "keys/prod.keys", "Wii/title.keys", "Wii/save.bin"):
            (user / rel).parent.mkdir(parents=True, exist_ok=True)
            (user / rel).write_text(rel)
        test_core.tiny_pe(self.bundle / "dolphin.exe")
        (self.bundle / "Game.rvz").write_text("x")
        (self.bundle / "Small.rvz").write_text("")
        self.home = self.tmp / "home"
        self.data = self.home / ".local/share/dolphin-emu"
        self.conf = self.home / ".config/dolphin-emu"

    def add_bundle(self, *flags):
        import contextlib
        import io
        from proton_porter import cli
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["add", str(self.bundle / "dolphin.exe"), "--name", "Zelda", "--proton",
                                       "native", "--no-restart", *flags]), 0, out.getvalue())
        return out.getvalue()

    def test_native_entry_and_data_without_keys(self):
        self.bundle_setup()
        out = self.add_bundle("--native-emulator")
        sc = {e["AppName"]: e for e in self.shortcuts()}
        self.assertEqual(sorted(sc), ["Zelda", "Zelda (native)"])  # the Proton entry stays
        nat = self.games()["Zelda (native)"]
        self.assertEqual(nat.exe, self.bin / "dolphin-emu")
        self.assertIn(f"{self.bundle}/Game.rvz", nat.launch_options)
        self.assertTrue(nat.launch_options.startswith("-b -e "))
        self.assertTrue((self.data / "GC/card.raw").exists())
        self.assertTrue((self.data / "Wii/save.bin").exists())
        self.assertTrue((self.conf / "Dolphin.ini").exists())  # Config/ goes to the config dir
        self.assertFalse((self.data / "Config").exists())
        self.assertFalse((self.data / "keys").exists())
        self.assertFalse((self.data / "Wii/title.keys").exists())
        self.assertTrue((self.bundle / "User/keys/prod.keys").exists())  # copied, never moved
        self.assertIn("Left out keys and firmware", out)

    def test_copy_keys_flag(self):
        self.bundle_setup()
        self.add_bundle("--native-emulator", "--copy-keys")
        self.assertTrue((self.data / "keys/prod.keys").exists())
        self.assertTrue((self.data / "Wii/title.keys").exists())

    def test_existing_data_untouched(self):
        self.bundle_setup()
        self.data.mkdir(parents=True)
        (self.data / "mine.txt").write_text("mine")
        out = self.add_bundle("--native-emulator")
        self.assertEqual([p.name for p in self.data.iterdir()], ["mine.txt"])
        self.assertIn(f"Kept your existing Dolphin data at {self.data}", out)
        self.assertTrue((self.conf / "Dolphin.ini").exists())  # the empty one still gets its copy

    def test_flatpak_location_and_unknown_location(self):
        self.bundle_setup()
        notes = emulators.copy_user_data(self.dolphin, ["flatpak", "run", "org.DolphinEmu.dolphin-emu"], self.bundle)
        base = self.home / ".var/app/org.DolphinEmu.dolphin-emu"
        self.assertTrue((base / "data/dolphin-emu/GC/card.raw").exists())
        self.assertTrue((base / "config/dolphin-emu/Dolphin.ini").exists())
        self.assertTrue(notes)
        mgba = dict(emulators.by_exe_stem("mgba"), user_data={"windows_portable": "User"})
        note = emulators.copy_user_data(mgba, ["x"], self.bundle)[0]
        self.assertIn("Open user folder", note)

    def test_no_flag_no_native_entry(self):
        self.bundle_setup()
        self.add_bundle()
        self.assertEqual([e["AppName"] for e in self.shortcuts()], ["Zelda"])
        self.assertFalse(self.data.exists())

    def test_offer_needs_a_game_file_and_a_build(self):
        from proton_porter.analyze import analyze
        self.bundle_setup()
        emu = analyze(self.bundle / "dolphin.exe", []).emulator
        entry, native, rom = emulators.native_offer(emu)
        self.assertEqual((entry["id"], rom.name), ("dolphin", "Game.rvz"))  # the biggest file
        os.remove(self.bin / "dolphin-emu")
        self.assertEqual(emulators.native_offer(emu)[1], None)  # Flathub id: can be installed
        emu.roms = []
        self.assertIsNone(emulators.native_offer(emu))


class Names(unittest.TestCase):
    def test_clean_name(self):
        for raw, want in (("Some Game (USA).rvz", "Some Game"),
                          ("Zelda [0100ABC123][v0].nsp", "Zelda"),
                          ("Metroid_Prime (Rev 1) (En,Fr).iso", "Metroid Prime"),
                          ("Game - Title [x] (y).xci", "Game - Title"),
                          ("(only tags).iso", "(only tags)"),
                          ("plain.gba", "plain")):
            self.assertEqual(emulators.clean_name(raw), want, raw)


class ForShortcut(unittest.TestCase):
    """A Steam entry is recognised as an emulator entry with its system, game file and data folder."""

    def test_windows_bundle_and_bat(self):
        with tempfile.TemporaryDirectory() as d:
            b = Path(d)
            (b / "Eden.exe").write_bytes(b"x" * 100)
            (b / "small.nsp").write_bytes(b"x")
            (b / "games").mkdir()
            (b / "games/big.nsp").write_bytes(b"x" * 50)
            for exe in (b / "Eden.exe", b / "Eden-linux.bat"):
                emu = emulators.for_shortcut(exe, "gamemoderun %command%")
                self.assertIsNotNone(emu)
                assert emu is not None
                self.assertTrue(emu.windows)
                self.assertEqual(emu.entry["id"], "eden")
                self.assertEqual(emu.program, b / "Eden.exe")
                self.assertEqual(emu.game_file(), b / "games/big.nsp")
                self.assertIn("Switch · Eden, Windows build", emu.label())
            self.assertIsNone(emulators.for_shortcut(b / "game.exe", ""))

    def test_native_flatpak_and_path(self):
        dolphin = next(e for e in emulators.load() if e["id"] == "dolphin")
        emu = emulators.for_shortcut(Path("/usr/bin/flatpak"), f"run {dolphin['flatpak']} -b -e '/g/M P.iso'")
        assert emu is not None
        self.assertFalse(emu.windows)
        self.assertEqual(emu.native, ["/usr/bin/flatpak", "run", dolphin["flatpak"]])
        self.assertEqual(emu.rom, Path("/g/M P.iso"))
        emu = emulators.for_shortcut(Path("/usr/bin/dolphin-emu"), "/g/x.iso")
        assert emu is not None
        self.assertEqual((emu.entry["id"], emu.rom), ("dolphin", Path("/g/x.iso")))
        self.assertIsNone(emulators.for_shortcut(Path("/usr/bin/flatpak"), "run org.example.Other"))
        self.assertIsNone(emulators.for_shortcut(Path("/usr/bin/bash"), ""))


class ControllerHint(unittest.TestCase):
    def test_hint_per_system(self):
        self.assertIn("Switch Pro", emulators.controller_hint(emulators.by_exe_stem("eden")))
        self.assertTrue(all(emulators.controller_hint(e) for e in emulators.load()))

    def test_rom_job_note(self):
        with tempfile.TemporaryDirectory() as d:
            rom = Path(d) / "Game.rvz"
            rom.write_text("x")
            binary = Path(d) / "dolphin-emu"
            binary.write_text("#!/bin/sh\n")
            job = emulators.rom_job(rom, emulators.by_exe_stem("dolphin"), [str(binary)], None)
            self.assertTrue(any("controller" in n.lower() for n in job.analysis.notes))

    def test_emulator_preset(self):
        self.assertIsInstance(emulators.proton_preset(), bool)
