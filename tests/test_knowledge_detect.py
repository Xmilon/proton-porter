import tempfile
import unittest
from pathlib import Path

from proton_porter import knowledge

ENTRIES = [
    {"id": "exact", "name": "Exact", "detect": ["ModLoader64.dll"], "overrides": ["modloader64", "winmm"]},
    {"id": "dir", "name": "Dir", "detect": ["BepInEx"]},
    {"id": "wild", "name": "Wild", "detect": ["*.asi"]},
    {"id": "sub", "name": "Sub", "detect": ["scripts/*.asi"]},
    {"id": "deep", "name": "Deep", "detect": ["steam_settings/*"]},
    {"id": "deepwild", "name": "DeepWild", "detect": ["mods/*/plugin.dll"]},
    {"id": "req", "name": "Req", "detect": ["a.ini"], "require": ["x.dll|y.dll", "*.cfg"]},
    {"id": "none", "name": "None", "detect": ["nothere.dll", "nope/*.x"]},
]


def touch(base: Path, *rels: str) -> None:
    for r in rels:
        p = base / r
        p.parent.mkdir(parents=True, exist_ok=True)
        p.touch()


class DetectTree(unittest.TestCase):
    def ids(self, root: Path, exe_dir: Path | None = None) -> dict:
        return {m.id: m.overrides for m in knowledge.detect(exe_dir or root, root, ENTRIES)}

    def test_matches(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            touch(root, "modloader64.DLL", "WINMM.dll", "BepInEx/core/a.txt", "Game/data/Scripts/Mod.ASI",
                  "steam_settings/x.ini", "Mods/Foo/Plugin.dll", "a.ini", "Y.dll", "z.cfg")
            got = self.ids(root, root / "Game")
            # "*.asi" has no "/": only the top of Game/ and root count, so Game/data/Scripts/Mod.ASI is not it
            self.assertEqual(set(got), {"exact", "dir", "deep", "deepwild", "req"})
            self.assertEqual(self.ids(root), got)

    def test_exe_dir_variants(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            touch(root, "Game/Scripts/a.asi", "Game/b.asi", "plain.txt")
            got = self.ids(root, root / "Game")
            self.assertEqual(set(got), {"wild", "sub"})
            self.assertEqual(set(self.ids(root)), set())  # asi files are below, not at the top
            touch(root, "scripts/c.asi")
            self.assertEqual(set(self.ids(root)), {"sub"})

    def test_overrides_and_case(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            touch(root, "MODLOADER64.dll", "Winmm.DLL", "other.dll")
            self.assertEqual(self.ids(root), {"exact": ["modloader64", "winmm"]})

    def test_empty_and_missing(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(self.ids(Path(t)), {})
            self.assertEqual(self.ids(Path(t) / "gone"), {})

    def test_bundled_entries_deep(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t)
            touch(root, "x/steam_settings/a.ini", "Plugins/z.ASI")
            ids = {m.id for m in knowledge.detect(root, root)}
            self.assertEqual(ids, {"asi-loader"})  # nested steam_settings/ is not at the top
            touch(root, "steam_settings/a.ini")
            self.assertIn("goldberg", {m.id for m in knowledge.detect(root, root)})


if __name__ == "__main__":
    unittest.main()
