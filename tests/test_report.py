import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlparse

from proton_porter import config, report


class Theme(unittest.TestCase):
    def test_old_settings_file_gets_the_default_theme(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": d}):
            p = Path(d) / "proton-porter/settings.json"
            p.parent.mkdir(parents=True)
            p.write_text(json.dumps({"collection": "Old"}))
            s = config.Settings.load()
            self.assertEqual((s.theme, s.collection), ("system", "Old"))
            s.theme = "midnight"
            s.save()
            self.assertEqual(config.Settings.load().theme, "midnight")


class IssueUrl(unittest.TestCase):
    def test_encodes_title_and_body(self):
        url = report.issue_url("Won't start & crashes", "Line one\nline two #3", [("Distro", "Arch Linux")])
        self.assertTrue(url.startswith(config.REPO_URL + "/issues/new?title="))
        q = parse_qs(urlparse(url).query)
        self.assertEqual(q["title"], ["Won't start & crashes"])
        self.assertIn("Line one\nline two #3", q["body"][0])
        self.assertIn("- Distro: Arch Linux", q["body"][0])
        self.assertNotIn(" ", url)
        self.assertNotIn("\n", url)

    def test_long_text_is_cut_under_the_limit_and_says_so(self):
        url = report.issue_url("T", "word " * 5000, [("Kernel", "6.1")])
        self.assertLessEqual(len(url), report.URL_LIMIT)
        body = parse_qs(urlparse(url).query)["body"][0]
        self.assertIn("shortened", body)
        self.assertIn("- Kernel: 6.1", body)  # the details survive the cut

    def test_no_home_path_or_user_name(self):
        home = str(Path.home())
        with mock.patch("getpass.getuser", return_value="alice"):
            url = report.issue_url(f"Crash in {home}/Games", f"log at {home}/x.log by alice",
                                   [("Proton", f"{home}/.steam/GE alice")])
        self.assertNotIn(home.replace("/", "%2F"), url)
        self.assertNotIn("alice", url)
        self.assertIn("~", parse_qs(urlparse(url).query)["body"][0])


if __name__ == "__main__":
    unittest.main()
