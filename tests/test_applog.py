import logging
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from proton_porter import applog


class AppLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get("XDG_STATE_HOME")
        os.environ["XDG_STATE_HOME"] = self.tmp.name
        self.hooks = sys.excepthook, threading.excepthook
        self.log = logging.getLogger(applog.LOGGER)
        self.handlers, self.level = list(self.log.handlers), self.log.level

    def tearDown(self):
        for h in list(self.log.handlers):
            if h not in self.handlers:
                h.close()
                self.log.removeHandler(h)
        self.log.setLevel(self.level)
        sys.excepthook, threading.excepthook = self.hooks
        if self.old_env is None:
            os.environ.pop("XDG_STATE_HOME")
        else:
            os.environ["XDG_STATE_HOME"] = self.old_env
        self.tmp.cleanup()

    def flush(self):
        for h in self.log.handlers:
            h.flush()
        return applog.log_path().read_text()

    def test_log_path(self):
        self.assertEqual(applog.log_path(), Path(self.tmp.name) / "proton-porter/app.log")

    def test_setup_writes_and_is_idempotent(self):
        applog.setup()
        applog.setup()
        self.assertEqual(len(self.log.handlers) - len(self.handlers), 1)
        self.log.info("hello log")
        self.assertEqual(self.flush().count("hello log"), 1)

    def test_thread_exception_logged(self):
        threading.excepthook = lambda args: None  # quiet previous hook; setup() chains to it
        applog.setup()

        def boom():
            raise ValueError("thread boom")
        t = threading.Thread(target=boom)
        t.start()
        t.join()
        text = self.flush()
        self.assertIn("Traceback", text)
        self.assertIn("ValueError: thread boom", text)


if __name__ == "__main__":
    unittest.main()
