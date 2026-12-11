"""Run work off the UI thread and hand the result back to it."""

from __future__ import annotations

import logging
import threading
import traceback

from gi.repository import GLib

log = logging.getLogger("proton_porter")


class Cancelled(Exception):
    """Raised from a progress callback when the user pressed Cancel."""


def plain(err: BaseException) -> str:
    """An error in plain words: what happened to which file, without Python's wording."""
    name = getattr(err, "filename", None)
    if isinstance(err, PermissionError):
        return f"Proton Porter isn't allowed to change {name or 'a file it needs'}. Check who owns that folder, " \
               "or choose another one."
    if isinstance(err, FileNotFoundError):
        return f"{name or 'A file it needs'} isn't there. It may have been moved, renamed or deleted."
    if isinstance(err, OSError) and err.errno == 28:  # ENOSPC
        return "The disk is full. Free some space and try again."
    if isinstance(err, OSError) and err.errno == 18:  # EXDEV
        return "The game can't be moved across these two drives in one step. Copy it by hand, then add it again."
    return str(err) or type(err).__name__


def details(err: BaseException) -> str:
    return "".join(traceback.format_exception(err))


def run_job(work, done, on_error=None) -> None:
    """Run work() in a daemon thread, then done(result) on the UI thread.

    If work raises Exception, it is logged and the exception object is the result. If done raises,
    it is logged and, when given, on_error(heading, body, details) shows it (pass the window's error).
    """
    def thread():
        try:
            result = work()
        except Exception as err:  # noqa: BLE001
            log.exception("Background job failed")
            result = err

        def ui():
            try:
                done(result)
            except Exception as err:  # noqa: BLE001
                log.exception("Handling a background result failed")
                if on_error:
                    on_error("Something went wrong", str(err), details(err))
            return False
        GLib.idle_add(ui)
    threading.Thread(target=thread, daemon=True).start()
