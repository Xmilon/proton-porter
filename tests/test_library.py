"""Proton Porter's own game list: import from Steam, no-Steam start, saving."""

import json
import os
import unittest

import test_core as core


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
        e = steam.LibraryEntry(77, "Solo", self.exe, self.exe.parent, "", "Proton-GE", prefix=str(self.tmp / "p"))
        library.save(e)
        self.assertEqual([g.name for g in library.entries()], ["Solo"])
        self.assertEqual(steam.client_root(), self.tmp / "data/proton-porter/client")


if __name__ == "__main__":
    unittest.main()
