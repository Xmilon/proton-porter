"""File log for crashes and background-job failures. No GUI imports."""

from __future__ import annotations

import logging
import logging.handlers
import os
import sys
import threading
from pathlib import Path

LOGGER = "proton_porter"


def log_path() -> Path:
    return Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "proton-porter/app.log"


def setup() -> None:
    """Log to app.log (1 MB x 3 backups) and route uncaught exceptions there. Safe to call twice."""
    log = logging.getLogger(LOGGER)
    if any(getattr(h, "_proton_porter", False) for h in log.handlers):
        return
    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
    handler._proton_porter = True  # type: ignore[attr-defined]
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)

    old_sys, old_thread = sys.excepthook, threading.excepthook

    def on_uncaught(kind, err, tb):
        log.error("Uncaught exception", exc_info=(kind, err, tb))
        old_sys(kind, err, tb)

    def on_thread(args):
        log.error("Uncaught exception in thread %s", args.thread and args.thread.name,
                  exc_info=(args.exc_type, args.exc_value, args.exc_traceback))
        old_thread(args)

    sys.excepthook, threading.excepthook = on_uncaught, on_thread
