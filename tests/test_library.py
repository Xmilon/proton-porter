"""Proton Porter's own game list: import from Steam, no-Steam start, saving."""

import json
import os
import unittest
from pathlib import Path

import test_core as core


ID = 0x80000000 + 77  # Steam gives shortcuts ids with the top bit set


class OwnLibrary(core.Sandbox):
    def shortcut(self, name="My Game"):
        from proton_porter import steam
        user = steam.users()[0]
        appid, _ = steam.write_shortcut(user, steam.Shortcut(name, self.exe, self.exe.parent, "-windowed"))
        steam.set_compat_tool(appid, "proton_experimental")
        return user, appid

    def test_first_start_imports_shortcuts_without_touching_steam(self):
        from proton_porter import library, steam
        user, appid = self.shortcut()
        grid = steam.grid_dir(user)
        grid.mkdir(parents=True)
        (grid / f"{appid}p.png").write_bytes(b"png")
        before = (user.config / "shortcuts.vdf").read_bytes(), (self.steam / "config/config.vdf").read_bytes()
        games = library.entries()
        self.assertEqual([g.name for g in games], ["My Game"])
        g = games[0]
        self.assertEqual((g.appid, g.tool, g.launch_options), (appid, "proton_experimental", "-windowed"))
        self.assertEqual(g.prefix, str(self.steam / "steamapps/compatdata" / str(appid)))
        self.assertEqual(g.cover, str(grid / f"{appid}p.png"))
        self.assertTrue(g.in_steam and not g.synced and g.steam_appid == appid)
        saved = json.loads(library.path().read_text())["games"][0]
        self.assertEqual((saved["id"], saved["proton"], saved["exe"]), (str(appid), "proton_experimental", str(self.exe)))
        self.assertEqual(before, ((user.config / "shortcuts.vdf").read_bytes(), (self.steam / "config/config.vdf").read_bytes()))

    def test_steam_only_shortcut_stays_visible_and_list_wins(self):
        from proton_porter import library, steam
        user, appid = self.shortcut()
        library.entries()
        steam.write_shortcut(user, steam.Shortcut("Other", self.exe.parent / "o.exe", self.exe.parent))
        library.update(library.find("My Game"), tool="Proton-GE")
        names = {g.name: g.tool for g in library.entries()}
        self.assertEqual(names["My Game"], "Proton-GE")  # the list, not Steam's mapping
        self.assertIn("Other", names)
        self.assertEqual(len(json.loads(library.path().read_text())["games"]), 1)  # Steam-only ones aren't copied

    def test_own_prefix_is_used(self):
        from proton_porter import library, steam
        _user, appid = self.shortcut()
        library.update(library.find("My Game"), prefix=str(self.tmp / "pfx-elsewhere"))
        self.assertEqual(steam.prefix_dir(appid), self.tmp / "pfx-elsewhere")

    def test_no_steam_installed(self):
        from proton_porter import library, steam
        os.environ.pop("PROTON_PORTER_STEAM_ROOT")
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.tmp / "home")  # no ~/.local/share/Steam here
        self.assertEqual(library.entries(), [])
        self.assertFalse(library.path().exists())  # nothing to import, nothing written
        e = steam.LibraryEntry(ID, "Solo", self.exe, self.exe.parent, "", "Proton-GE", prefix=str(self.tmp / "p"))
        library.save(e)
        self.assertEqual([g.name for g in library.entries()], ["Solo"])
        self.assertEqual(steam.client_root(), self.tmp / "data/proton-porter/client")

    def entry(self, **kw):
        from proton_porter import steam
        base = dict(appid=ID, name="Solo", exe=self.exe, start_dir=self.exe.parent, launch_options="A=1 %command% -x",
                    tool="P1", prefix=str(self.tmp / f"data/proton-porter/prefixes/{ID}"), extra_env={"B": "2"})
        return steam.LibraryEntry(**{**base, **kw})

    def test_run_from_the_list(self):
        from proton_porter import runner
        from test_new import fake_proton
        p = fake_proton(self.tmp, "P1")
        spec = runner.spec_for(self.entry(), [p])
        cmd, env = runner.build_command(spec, self.tmp / "logs", "tok")
        self.assertEqual(cmd, [str(p.path / "proton"), "run", str(self.exe), "-x"])
        self.assertEqual(env["STEAM_COMPAT_DATA_PATH"], str(self.tmp / f"data/proton-porter/prefixes/{ID}"))
        self.assertEqual((env["A"], env["B"]), ("1", "2"))  # launch options and saved variables
        self.assertEqual(env["STEAM_COMPAT_CLIENT_INSTALL_PATH"], str(self.steam))
        # a game of Proton Porter's own keeps its shader cache there too; an unknown one uses Steam's folder
        from proton_porter import library
        library.save(self.entry())
        self.assertEqual(runner.shader_base(ID), self.tmp / f"data/proton-porter/shadercache/{ID}")
        self.assertEqual(runner.shader_base(ID + 5), self.steam / f"steamapps/shadercache/{ID + 5}")

    def test_umu_for_valve_builds_only(self):
        from unittest import mock
        from proton_porter import runner, steam
        valve = self.tmp / "steamapps/common/Proton - Experimental"
        valve.mkdir(parents=True)
        (valve / "proton").write_text("#!/bin/sh\n")
        tool = steam.Proton("proton_experimental", "Proton - Experimental", valve)
        spec = runner.RunSpec(5, self.exe, self.exe.parent, tool, "", self.tmp / "pfx")
        with mock.patch("shutil.which", return_value="/usr/bin/umu-run"):
            cmd, env = runner.build_command(spec, self.tmp, "t")
            self.assertEqual(cmd, ["/usr/bin/umu-run", str(self.exe)])
            self.assertEqual((env["PROTONPATH"], env["GAMEID"]), (str(valve), "umu-5"))
            ge = steam.Proton("GE-Proton9", "GE", self.tmp / "ge")
            cmd, _env = runner.build_command(runner.RunSpec(5, self.exe, self.exe.parent, ge), self.tmp, "t")
            self.assertEqual(cmd[1:3], ["run", str(self.exe)])  # not a Valve build: Proton directly
        with mock.patch("shutil.which", return_value=None):
            cmd, _env = runner.build_command(spec, self.tmp, "t")
            self.assertEqual(cmd[:2], [str(valve / "proton"), "run"])  # no umu-run: as before

    def test_sync_batches_and_removes(self):
        import vdf
        from proton_porter import library, steam
        from proton_porter.apply import sync_to_steam
        user = steam.users()[0]
        a, b = self.entry(collection="Linux", in_steam=True), self.entry(appid=ID + 1, name="Duo", in_steam=True)
        for e in (a, b):
            library.save(e)
        (self.tmp / "data/proton-porter/covers").mkdir(parents=True)
        (self.tmp / f"data/proton-porter/covers/{ID}p.png").write_bytes(b"png")
        before = (user.config / "shortcuts.vdf").exists()
        done, _backup = sync_to_steam([a, b], reopen_steam=False)
        self.assertFalse(before)
        self.assertEqual([d for d in done if isinstance(d, Exception)], [])
        self.assertTrue(all(d.synced for d in done))
        sc = vdf.binary_loads((user.config / "shortcuts.vdf").read_bytes())["shortcuts"]
        self.assertEqual({e["AppName"] for e in sc.values()}, {"Solo", "Duo"})
        solo = next(e for e in sc.values() if e["AppName"] == "Solo")
        self.assertEqual(solo["LaunchOptions"].split()[-2:], ["run", str(ID)])
        self.assertEqual(solo["appid"] & 0xFFFFFFFF, ID)
        self.assertTrue((steam.grid_dir(user) / f"{ID}p.png").is_file())  # art copied, not moved
        self.assertEqual(steam.collections(user), ["Linux"])
        self.assertNotIn(str(ID), steam.compat_mapping())
        # switched off: the next sync takes the shortcut out and forgets the Steam id
        off = library.update(done[0], in_steam=False)
        self.assertTrue(library.pending(off))
        sync_to_steam([off], reopen_steam=False)
        self.assertEqual([e.name for e in steam.library(user)], ["Duo"])
        self.assertIsNone(next(e for e in library.entries() if e.appid == ID).steam_appid)

    def test_add_play_without_steam(self):
        import contextlib
        import io
        from proton_porter import cli, library, protontools, runner, steam
        os.environ.pop("PROTON_PORTER_STEAM_ROOT")
        self.addCleanup(os.environ.__setitem__, "HOME", os.environ["HOME"])
        os.environ["HOME"] = str(self.tmp / "home")
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp / "cfg")
        self.addCleanup(os.environ.pop, "XDG_CONFIG_HOME")
        ge = steam.own_dir() / "compatibilitytools.d/GE-Test"
        ge.mkdir(parents=True)
        (ge / "proton").write_text("#!/bin/sh\nexec sleep 0\n")
        (ge / "proton").chmod(0o755)
        (ge / "compatibilitytool.vdf").write_text(protontools.MANIFEST.format(name="GE-Test"))
        self.assertIn("GE-Test", [t.internal for t in steam.protons()])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["add", str(self.exe), "--proton", "GE-Test", "--no-saves"]), 0)
        self.assertIn("added", out.getvalue())
        e = library.find("My Game")
        self.assertEqual(e.tool, "GE-Test")
        self.assertFalse(e.in_steam or e.synced)
        self.assertEqual(Path(e.prefix), steam.own_dir() / "prefixes" / str(e.appid))
        self.assertFalse((self.tmp / "home/.local/share/Steam").exists())  # nothing made for Steam
        self.assertEqual(runner.spec_for(e, steam.protons()).proton.internal, "GE-Test")
        r = runner.play(runner.spec_for(e, steam.protons()), poll=0.1)
        self.assertTrue(r.survived)
        self.assertGreater(library.find("My Game").last_played, 0)


if __name__ == "__main__":
    unittest.main()
