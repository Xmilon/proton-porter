"""First run: three short steps (Steam, games folder, compatibility tool) with the detected answers filled in."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import steam
from .widgets import esc


class Welcome(Adw.Window):
    def __init__(self, win) -> None:
        super().__init__(title="Welcome to Proton Porter", modal=True, transient_for=win, default_width=560,
                         default_height=560)
        self.win = win
        s = win.settings
        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.SLIDE_LEFT_RIGHT, vexpand=True)

        found = bool(win.users)
        steam_page = Adw.StatusPage(
            icon_name="object-select-symbolic" if found else "dialog-warning-symbolic",
            title="Steam found" if found else "No Steam, no problem",
            description=(f"Using the Steam folder {esc(str(steam.steam_root()))} and the account that last logged in."
                         if found else "Steam isn't needed. Games are added, played, tested and fixed from "
                         "Proton Porter. Install Steam later if you want games in its library."))
        self.games_row = Adw.ActionRow(title="Games folder", subtitle=esc(s.games_dir), subtitle_selectable=True)
        pick = Gtk.Button(label="Choose…", valign=Gtk.Align.CENTER)
        pick.connect("clicked", self.pick_folder)
        self.games_row.add_suffix(pick)
        games = self.group("Where should games live?", "Archives are extracted here, and games you add can be "
                           "moved here. Nothing is moved without asking.", self.games_row)
        self.tools = list(win.protons)
        best = steam.default_proton(win.protons)
        self.tool_row = Adw.ComboRow(title="Run Windows games with",
                                     model=Gtk.StringList.new([t.display for t in self.tools] or ["No Proton found"]),
                                     sensitive=bool(self.tools))
        want = next((t for t in self.tools if t.internal == s.proton), best)
        if want in self.tools:
            self.tool_row.set_selected(self.tools.index(want))
        tool = self.group("Which Proton by default?", "The newest one is picked for you. You can change it for "
                          "each game later.", self.tool_row)
        self.pages = [steam_page, games, tool]
        for i, p in enumerate(self.pages):
            self.stack.add_named(p, str(i))

        self.back = Gtk.Button(label="Back", visible=False)
        self.back.connect("clicked", lambda *_: self.go(-1))
        self.next = Gtk.Button(label="Next")
        self.next.add_css_class("suggested-action")
        self.next.connect("clicked", lambda *_: self.go(1))
        self.dots = Gtk.Label()
        self.dots.add_css_class("dim-label")
        bar = Gtk.CenterBox(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        bar.set_start_widget(self.back)
        bar.set_center_widget(self.dots)
        bar.set_end_widget(self.next)
        header = Adw.HeaderBar(title_widget=Adw.WindowTitle(title="Welcome"))
        view = Adw.ToolbarView(content=self.stack)
        view.add_top_bar(header)
        view.add_bottom_bar(bar)
        self.set_content(view)
        self.step = 0
        self.go(0)
        # Closing it early keeps the detected answers, so it doesn't come back on every start.
        self.connect("close-request", lambda *_: self.win.settings.save() and False)

    @staticmethod
    def group(title: str, description: str, row: Gtk.Widget) -> Gtk.Widget:
        g = Adw.PreferencesGroup(title=title, description=description)
        g.add(row)
        page = Adw.PreferencesPage()
        page.add(g)
        return page

    def go(self, delta: int) -> None:
        if self.step + delta >= len(self.pages):
            self.finish()
            return
        self.step += delta
        self.stack.set_visible_child_name(str(self.step))
        self.back.set_visible(self.step > 0)
        self.next.set_label("Done" if self.step == len(self.pages) - 1 else "Next")
        self.dots.set_label(f"Step {self.step + 1} of {len(self.pages)}")

    def pick_folder(self, *_) -> None:
        dialog = Gtk.FileDialog(title="Games folder")
        start = Path(self.win.settings.games_dir).expanduser()
        if start.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(start)))

        def done(dlg, res):
            try:
                path = dlg.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            self.win.settings.games_dir = path
            self.games_row.set_subtitle(esc(path))
        dialog.select_folder(self, None, done)

    def finish(self) -> None:
        s = self.win.settings
        if self.tools:
            s.proton = self.tools[self.tool_row.get_selected()].internal
        self.close()  # close-request saves
        self.win.toast("All set. Add your first game with “Add game”.")


