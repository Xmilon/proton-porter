"""Application object and entry point."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from gi.repository import Adw, Gio, GLib

from .. import applog, compat, emulators, steam
from .widgets import APP_ID, load_css, render_png
from .window import Window


class App(Adw.Application):
    def __init__(self):
        flags = Gio.ApplicationFlags.HANDLES_OPEN
        if os.environ.get("PROTON_PORTER_SNAPSHOT"):  # debug snapshots run beside an open window
            flags |= Gio.ApplicationFlags.NON_UNIQUE
        super().__init__(application_id=APP_ID, flags=flags)
        self.connect("startup", lambda *_: load_css())
        self.connect("activate", lambda *_: self.window())
        self.connect("open", self.on_open)

    def window(self) -> Window:
        win = self.get_active_window() or Window(self)
        win.present()
        shot = os.environ.get("PROTON_PORTER_SNAPSHOT")
        if shot:  # debug: PROTON_PORTER_VIEW=add | scan | scan:<folder> | library[:<filter label>] | game:<name> | welcome | add:<exe> | settings
            view = os.environ.get("PROTON_PORTER_VIEW", "")
            size = os.environ.get("PROTON_PORTER_SNAPSHOT_SIZE", "")  # e.g. 360x720
            if size:
                win.set_default_size(*(int(n) for n in size.split("x")))
            if view in ("add", "scan"):  # the start pages
                win.tabs.set_visible_child_name(view)
            elif view.startswith("scan:"):
                win.tabs.set_visible_child_name("scan")
                win.start_scan(Path(view[5:]))
            elif view.startswith("library"):
                if view[8:]:
                    win.library_filter = view[8:]
                    win.refresh_library()
                win.tabs.set_visible_child_name("library")
            elif view.startswith("game:") and win.user:
                win.tabs.set_visible_child_name("library")
                e = next(x for x in steam.library(win.user) if x.name == view[5:])
                win.show_game(e, emulators.for_shortcut(e.exe, e.launch_options))
            elif view == "settings":
                GLib.timeout_add(400, lambda: win.on_settings() or False)  # a dialog needs the window mapped
            elif view == "report":
                GLib.timeout_add(400, lambda: win.report_problem("Crash on start", "It closes right after Play.") or False)
            elif view.startswith("add:"):
                win.load(Path(view[4:]))
            elif view == "welcome":
                from .welcome import Welcome
                win.guide_window = Welcome(win)
                win.guide_window.present()
            elif view == "guide":
                win.on_guide()
            def snap() -> bool:
                render_png(getattr(win, "guide_window", None) or win, shot)
                self.quit()  # one shot per run, so a script does not wait for the timeout
                return False
            GLib.timeout_add(int(os.environ.get("PROTON_PORTER_SNAPSHOT_DELAY", "3000")), snap)
        return win

    def on_open(self, _app, files, *_):
        win = self.window()
        if files:
            path = Path(files[0].get_path())
            if path.is_dir():
                win.tabs.set_visible_child_name("scan")
                win.start_scan(path)
            else:
                win.load(path)


def run(argv: list[str] | None = None) -> int:
    problem = compat.too_old()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    applog.setup()
    return App().run(argv if argv is not None else sys.argv[:1])
