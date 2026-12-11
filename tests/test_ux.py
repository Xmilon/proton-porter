import os
import tempfile
import importlib.util
import unittest
from pathlib import Path
from unittest import mock

from proton_porter import runner, steam


class Status(unittest.TestCase):
    """Library badges need evidence: a recorded verdict. A log alone (a Steam launch) proves nothing."""

    def test_status_needs_a_verdict(self):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.dict(os.environ, {"HOME": d, "XDG_STATE_HOME": d}):
                e = steam.LibraryEntry(123, "G", Path(d) / "g.exe", Path(d), "", "proton_experimental")
                self.assertEqual(runner.status(e), "untested")
                (Path(d) / "steam-123.log").write_text("trace:loaddll:build_module Loaded L\"kernel32.dll\"\n")
                self.assertEqual(runner.status(e), "untested")  # clean Steam log: not proof it works
                runs = Path(d) / "proton-porter/logs"
                old = runs / "123-20260101-000000-play"
                old.mkdir(parents=True)
                (old / "diagnosis.txt").write_text("Crash\n")
                self.assertEqual(runner.status(e), "fix")  # crash kept by Play before verdicts existed
                new = runs / "123-20260102-000000-P1"
                new.mkdir()
                (new / "result").write_text("works")
                os.utime(old, (1, 1))
                self.assertEqual(runner.status(e), "works")
                (runs / "1234-20260103-000000-P1").mkdir()  # another game's run is ignored
                self.assertEqual(runner.status(e), "works")
                self.assertEqual(set(runner.STATUSES), {"works", "fix", "untested", "anticheat"})

    def test_record(self):
        from proton_porter.diagnose import Diagnosis, Finding
        with tempfile.TemporaryDirectory() as d:
            for survived, kinds, key in ((True, [], "works"), (False, ["crash"], "fix"), (False, ["anticheat"], "anticheat")):
                diag = Diagnosis(findings=[Finding(k, k) for k in kinds])
                runner._record(Path(d), runner.RunResult(survived, 60, None, None, diag))
                self.assertEqual((Path(d) / "result").read_text(), key)


class Verdict(unittest.TestCase):
    def test_verdicts(self):
        from proton_porter.analyze import Analysis, DllChoice, verdict
        a = Analysis(exe=Path("/g/x.exe"), root=Path("/g"), name="x")
        self.assertEqual(verdict(a)[0], "works")
        a.dlls.append(DllChoice("winmm", "ModLoader", True))
        self.assertEqual(verdict(a)[:2], ("fix", "Needs a fix, done for you"))
        a.warnings.append("Missing x.dll")
        self.assertEqual(verdict(a)[0], "fix")
        a.anticheat = True
        self.assertEqual(verdict(a)[0], "online")


class FirstRun(unittest.TestCase):
    def test_first_run_until_saved(self):
        from proton_porter import config
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            self.assertTrue(config.first_run())
            config.Settings().save()
            self.assertFalse(config.first_run())


class PlainErrors(unittest.TestCase):
    @unittest.skipUnless(importlib.util.find_spec("gi"), "PyGObject not installed")
    def test_plain(self):
        import errno
        from proton_porter.ui.jobs import plain
        self.assertIn("isn't allowed to change /x", plain(PermissionError(errno.EACCES, "denied", "/x")))
        self.assertIn("/y isn't there", plain(FileNotFoundError(errno.ENOENT, "gone", "/y")))
        self.assertIn("disk is full", plain(OSError(errno.ENOSPC, "no space")))
        self.assertEqual(plain(ValueError("bad value")), "bad value")


class Dx11(unittest.TestCase):
    def test_unreal_dx11(self):
        from proton_porter.analyze import unreal_dx11
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "Game/Binaries/Win64/Game-Win64-Shipping.exe"
            exe.parent.mkdir(parents=True)
            exe.write_bytes(b"MZ" + b"\0" * 100 + b"D3D11RHI")
            self.assertTrue(unreal_dx11(exe))
            exe.write_bytes(b"MZ" + b"\0" * 100 + b"D3D12RHI")
            self.assertFalse(unreal_dx11(exe))
            other = Path(d) / "game.exe"
            other.write_bytes(b"D3D11RHI")
            self.assertFalse(unreal_dx11(other))  # not an Unreal layout

    def test_with_game_arg(self):
        w = runner.with_game_arg
        self.assertEqual(w("", "-dx11", True), "-dx11")
        self.assertEqual(w("-windowed", "-dx11", True), "-windowed -dx11")
        self.assertEqual(w("-dx11 -windowed", "-dx11", True), "-windowed -dx11")  # never twice
        self.assertEqual(w("-windowed -dx11", "-dx11", False), "-windowed")
        self.assertEqual(w("-dx11x", "-dx11", False), "-dx11x")  # whole words only
        self.assertEqual(w("PROTON_LOG=1 %command% -dx11", "-dx11", False), "PROTON_LOG=1 %command%")
        with self.assertRaises(RuntimeError):
            w("PROTON_LOG=1 %command%", "-dx11", True)
