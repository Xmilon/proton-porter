"""Steam root detection and launch command for native, Flatpak and Snap installs (fake HOME)."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from proton_porter import steam

VARIANTS = {
    "native": (".local/share/Steam", ["steam", "-silent"]),
    "dot-steam": (".steam/steam", ["steam", "-silent"]),
    "flatpak": (".var/app/com.valvesoftware.Steam/.local/share/Steam",
                ["flatpak", "run", "com.valvesoftware.Steam", "-silent"]),
    "snap": ("snap/steam/common/.local/share/Steam", ["snap", "run", "steam", "-silent"]),
}


class SteamVariants(unittest.TestCase):
    def home(self, rel):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        (home / rel / "config").mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k != "PROTON_PORTER_STEAM_ROOT"}
        env["HOME"] = str(home)
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        return home

    def test_each_variant(self):
        for name, (rel, cmd) in VARIANTS.items():
            with self.subTest(name):
                home = self.home(rel)
                self.assertEqual(steam.steam_root(), (home / rel).resolve())
                self.assertEqual(steam.steam_command("-silent"), cmd)

    def test_none_found(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = {"HOME": tmp.name}
        with mock.patch.dict(os.environ, env, clear=True):
            with self.assertRaises(FileNotFoundError):
                steam.steam_root()
            self.assertEqual(steam.steam_command("-shutdown"), ["steam", "-shutdown"])


if __name__ == "__main__":
    unittest.main()
