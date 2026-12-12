"""Main window: tabs, header bar and the helpers the tabs share."""

from __future__ import annotations

import os
from importlib import resources
from pathlib import Path
from typing import Callable

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from .. import __version__, compat, config, runners, steam
from ..analyze import Analysis, default_search_roots
from ..config import MAKER, MAKER_URL, REPO_URL, Settings
from .widgets import APP_ID, apply_theme, esc, install_app_icon, open_uri
from .add import AddTab
from .library import LibraryTab
from . import report as report_dialog
from .roms import RomTab
from .scan import ScanTab
from .settings import SettingsDialog
from .tasks import TasksMixin
from .welcome import Welcome


class Window(AddTab, RomTab, ScanTab, LibraryTab, TasksMixin, Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app, title="Proton Porter", default_width=720, default_height=860,
                         icon_name=APP_ID)
        install_app_icon()
        self.set_size_request(360, 360)  # Steam Deck and small windows
        self.settings = Settings.load()
        apply_theme(os.environ.get("PROTON_PORTER_THEME") or self.settings.theme)  # the env var is for screenshots
        self.analysis: Analysis | None = None
        self.protons = steam.protons()
        self.runners = runners.all_runners()  # Protons + System Wine + Native Linux
        try:
            self.users = steam.users()
        except FileNotFoundError:
            self.users = []

        # Root: the tabbed UI, or a full-window progress / result page.
        self.root = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=200)
        self.toasts = Adw.ToastOverlay(child=self.root)
        self.set_content(self.toasts)

        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        # Home is the library; adding and scanning are pages you go to and come back from.
        self.tabs = Adw.ViewStack()
        self.back = Gtk.Button(icon_name="go-previous-symbolic", tooltip_text="Back to the library", visible=False)
        self.back.update_property([Gtk.AccessibleProperty.LABEL], ["Back to the library"])
        self.back.connect("clicked", lambda *_: self.go_back())
        header.pack_start(self.back)
        add_menu = Gio.Menu()
        add_menu.append("Add a game…", "win.add-game")
        add_menu.append("Scan a folder…", "win.scan")
        add = Adw.SplitButton(label="Add game", menu_model=add_menu, tooltip_text="Add a game",
                              dropdown_tooltip="More ways to add")
        add.add_css_class("suggested-action")
        add.connect("clicked", lambda *_: self.tabs.set_visible_child_name("add"))
        header.pack_start(add)
        self.add_button = add
        title = Adw.WindowTitle(title="Proton Porter")
        header.set_title_widget(title)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 560sp"))
        narrow.add_setter(title, "visible", False)  # room for Back, Add game and the menu at 390 px
        narrow.connect("apply", lambda *_: self.set_narrow(True))
        narrow.connect("unapply", lambda *_: self.set_narrow(False))
        self.add_breakpoint(narrow)
        menu = Gio.Menu()
        menu.append("Compatibility guide", "win.guide")
        menu.append("Check for updates", "win.update")
        menu.append("Report a problem…", "win.report")
        menu.append("Settings", "win.settings")
        menu.append(f"{MAKER} on GitHub", "win.github")
        menu.append("About Proton Porter", "win.about")
        header.pack_end(Gtk.MenuButton(icon_name="open-menu-symbolic", menu_model=menu, tooltip_text="Menu"))
        view.add_top_bar(header)
        view.set_content(self.tabs)
        for name, cb in (("settings", self.on_settings), ("about", self.on_about),
                         ("update", lambda *_: self.check_update(True)),
                         ("report", lambda *_: self.report_problem()),
                         ("guide", self.on_guide),
                         ("add-game", lambda *_: self.tabs.set_visible_child_name("add")),
                         ("scan", lambda *_: self.tabs.set_visible_child_name("scan")),
                         ("github", lambda *_: open_uri(MAKER_URL))):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", cb)
            self.add_action(action)
        app.set_accels_for_action("win.settings", ["<Control>comma"])
        app.set_accels_for_action("win.add-game", ["<Control>o", "<Control>n"])
        app.set_accels_for_action("win.scan", ["<Control><Shift>o"])

        self.add_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=160)
        self.add_stack.add_named(self.welcome_page(), "welcome")
        self.tabs.add_titled_with_icon(self.add_stack, "add", "Add game", "list-add-symbolic")
        self.scan_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=160)
        self.scan_stack.add_named(self.scan_intro(), "intro")
        self.tabs.add_titled_with_icon(self.scan_stack, "scan", "Scan folder", "system-search-symbolic")
        self.library_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE, transition_duration=180)
        self.tabs.add_titled_with_icon(self.library_stack, "library", "Library", "view-grid-symbolic")
        self.library_stack.connect("notify::visible-child-name", lambda *_: self.update_back())
        self.tabs.connect("notify::visible-child-name", lambda *_: self.on_page_changed())
        self.tabs.set_visible_child_name("library")
        self.on_page_changed()

        self.root.add_named(view, "main")
        self.root.add_named(self.working_page(), "working")
        self.done_page = Adw.StatusPage(icon_name="object-select-symbolic", title="Added to Steam")
        self.root.add_named(self.done_page, "done")

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self.on_key)
        self.add_controller(keys)
        drop = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        drop.connect("drop", self.on_drop)
        self.add_controller(drop)

        if self.settings.check_updates:
            GLib.timeout_add_seconds(3, lambda: self.check_update(False) or False)
        if config.first_run():  # its first step also says what is missing
            GLib.idle_add(lambda: Welcome(self).present() and False)
        elif not self.users and not self.protons:
            self.error("Steam isn't set up", "Install Steam, log in once, and install a Proton version "
                       "(Library > search “Proton”). Then start Proton Porter again.")
        elif not self.protons:
            self.error("No Proton found", "Install Proton from Steam first: Library > search “Proton” > Install.",
                       fix=("open Steam", steam.open_steam))
        elif not self.users:
            self.error("No Steam account found", "Open Steam and log in once, then start Proton Porter again.",
                       fix=("open Steam", steam.open_steam))

    # ------------------------------------------------------------- helpers

    def go_back(self) -> bool:
        """Game page -> library grid; Add or Scan -> library. False when already home."""
        if self.tabs.get_visible_child_name() != "library":
            self.tabs.set_visible_child_name("library")
        elif self.library_stack.get_visible_child_name() == "game":
            self.library_stack.set_visible_child_name("list")
        else:
            return False
        return True

    def on_key(self, _ctl, keyval, _code, state) -> bool:
        # Bubble phase: a focused entry (search, name) gets Escape first.
        if keyval == Gdk.KEY_Escape or (keyval == Gdk.KEY_Left and state & Gdk.ModifierType.ALT_MASK):
            return self.go_back()
        if keyval == Gdk.KEY_f and state & Gdk.ModifierType.CONTROL_MASK and getattr(self, "library_search", None):
            self.go_back()
            self.go_back()
            self.library_search.grab_focus()
            return True
        return False

    def on_page_changed(self) -> None:
        self.update_back()
        if self.tabs.get_visible_child_name() == "library":
            self.refresh_library()

    def update_back(self) -> None:
        """Back shows everywhere but the library grid; Add game only there (on a game page Play leads)."""
        home = self.tabs.get_visible_child_name() == "library" and self.library_stack.get_visible_child_name() != "game"
        self.add_button.set_visible(home)
        self.back.set_visible(not home)

    @property
    def user(self) -> steam.SteamUser | None:
        return self.users[0] if self.users else None

    def search_roots(self) -> list[Path]:
        return default_search_roots() + [Path(p) for p in self.settings.search_folders if Path(p).is_dir()]

    def default_proton_index(self) -> int:
        """Index into self.runners: Native for Linux programs, else the configured or best Proton."""
        want = runners.NATIVE if self.analysis is not None and self.analysis.native else self.settings.proton
        for i, t in enumerate(self.runners):
            if t.internal == want:
                return i
        best = steam.default_proton(self.protons)
        return self.runners.index(best) if best in self.runners else 0

    def error(self, heading: str, body: str, details: str = "", fix: tuple[str, Callable[[], object]] | None = None) -> None:
        """An error dialog; `fix` = (label, callback) adds a "Try this" button that does it."""
        alert = compat.AlertDialog(heading=heading, body=body)
        if details:
            alert.add_response("copy", "Copy details")
            alert.add_response("report", "Report…")
        alert.add_response("ok", "OK")
        alert.set_default_response("ok")
        if fix:
            alert.add_response("fix", f"Try this: {fix[0]}")
            alert.set_response_appearance("fix", Adw.ResponseAppearance.SUGGESTED)
            alert.set_default_response("fix")

        def respond(_a, r):
            if r == "copy":
                self.get_clipboard().set(f"{heading}\n\n{body}\n\n{details}")
            elif r == "report":  # the heading and message only, never the log or traceback
                self.report_problem(heading, body)
            elif r == "fix" and fix:
                fix[1]()
        alert.connect("response", respond)
        alert.present(self)

    def report_problem(self, title: str = "", what: str = "") -> None:
        """The report form; adds the Proton of the game page that is open, if any."""
        proton = ""
        if self.user and self.tabs.get_visible_child_name() == "library" \
                and self.library_stack.get_visible_child_name() == "game":
            names = {t.internal: t.display for t in self.runners}
            e = next((x for x in steam.library(self.user) if x.appid == getattr(self, "current_game", None)), None)
            proton = names.get(e.tool, e.tool) if e else ""
        report_dialog.present(self, title, what, proton)

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast(title=text))

    def confirm(self, heading: str, body: str, action: str, callback, destructive: bool = False) -> None:
        alert = compat.AlertDialog(heading=heading, body=body)
        alert.add_response("cancel", "Cancel")
        alert.add_response("go", action)
        alert.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE if destructive
                                      else Adw.ResponseAppearance.SUGGESTED)
        alert.connect("response", lambda _a, r: r == "go" and callback())
        alert.present(self)

    def replace(self, stack: Gtk.Stack, name: str, child: Gtk.Widget) -> None:
        old = stack.get_child_by_name(name)
        if old:
            stack.remove(old)
        stack.add_named(child, name)
        stack.set_visible_child_name(name)

    # ----------------------------------------------------------- settings

    def on_settings(self, *_):
        SettingsDialog(self).present(self)

    def on_guide(self, *_):
        """What works, what doesn't, and what to do when a game won't start (data/guide.md), as a
        normal window: one group per section, one row per point, readable width."""
        import re
        try:
            text = resources.files("proton_porter").joinpath("data/guide.md").read_text(encoding="utf-8")
        except (OSError, ModuleNotFoundError):
            text = "# Guide missing\n- Reinstall Proton Porter."
        page = Adw.PreferencesPage()
        group = None

        def markup(t: str) -> str:
            t = esc(t)
            return re.sub(r"`(.+?)`", r"<tt>\1</tt>", re.sub(r"\*\*(.+?)\*\*", r"\1", t))
        for line in text.splitlines():
            if line.startswith("# "):
                group = Adw.PreferencesGroup(title=esc(line[2:]))
                page.add(group)
            elif line.startswith("- ") and group is not None:
                m = re.match(r"- \*\*(.+?):?\*\*:?\s*(.*)", line)
                title, body = (m.group(1).rstrip(":"), m.group(2)) if m else ("", line[2:])
                body = body[:1].upper() + body[1:]
                row = Adw.ActionRow(title=markup(title) if title else markup(body),
                                    subtitle=markup(body) if title else "", subtitle_lines=0, title_lines=0)
                group.add(row)
        view = Adw.ToolbarView(content=page)
        view.add_top_bar(Adw.HeaderBar())
        win = Adw.Window(title="Compatibility guide", content=view, default_width=760, default_height=760,
                         modal=True, transient_for=self)
        win.present()
        self.guide_window = win  # debug snapshots (PROTON_PORTER_VIEW=guide) draw this one

    def on_about(self, *_):
        about = compat.AboutDialog(application_name="Proton Porter", version=__version__, application_icon=APP_ID,
                                developer_name=MAKER, developers=[f"{MAKER} {MAKER_URL}"],
                                website=REPO_URL, issue_url=f"{REPO_URL}/issues", copyright=f"© 2026 {MAKER}",
                                comments="Add Windows games to Steam with Proton: loader DLLs, saves, "
                                         "artwork and collections sorted out.",
                                license_type=Gtk.License.MIT_X11)
        about.add_link(f"{MAKER} on GitHub", MAKER_URL)
        about.present(self)
