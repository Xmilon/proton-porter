"""Settings dialog."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib, Gtk

from .. import compat, library, protontools, runner, runners, steam
from ..apply import parse_env
from .jobs import details, plain
from .widgets import THEMES, apply_theme, esc, open_uri, tool_installed

if TYPE_CHECKING:
    from .window import Window


class SettingsDialog(compat.PreferencesDialog):
    def __init__(self, win: Window):
        super().__init__(title="Settings", search_enabled=True)
        self.win = win
        s = win.settings
        self.connect("closed", lambda *_: self.save())

        general = Adw.PreferencesPage(title="General", icon_name="preferences-system-symbolic")
        look = Adw.PreferencesGroup(title="Appearance")
        self.theme = Adw.ComboRow(title="Theme", subtitle="Midnight is pure black, easy on OLED screens",
                                  model=Gtk.StringList.new([label for _k, label in THEMES]))
        self.theme.set_selected(next((i for i, (k, _l) in enumerate(THEMES) if k == s.theme), 0))
        self.theme.connect("notify::selected", self.on_theme)  # applies at once; saved with the rest on close
        look.add(self.theme)
        general.add(look)
        g = Adw.PreferencesGroup(title="New games")
        self.games_row = Adw.ActionRow(title="Games folder", subtitle=esc(s.games_dir))
        pick = Gtk.Button(icon_name="folder-open-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Choose folder")
        pick.add_css_class("flat")
        pick.connect("clicked", self.pick_games_dir)
        self.games_row.add_suffix(pick)
        g.add(self.games_row)
        self.move = Adw.SwitchRow(title="Move games into it", subtitle="Copies, checks, then deletes the original",
                                  active=s.move_by_default)
        g.add(self.move)
        self.proton = Adw.ComboRow(title="Runs with", subtitle="For new games; Linux programs always run natively")
        picks = [t for t in win.runners if t.internal != runners.NATIVE]
        self.internals = [""] + [t.internal for t in picks]
        self.proton.set_model(Gtk.StringList.new(["Best available (GE if installed)"] + [t.display for t in picks]))
        self.proton.set_selected(self.internals.index(s.proton) if s.proton in self.internals else 0)
        g.add(self.proton)
        steam_ok = library.steam_ready()  # without Steam its settings have nothing to do
        self.collection = Adw.EntryRow(title="Steam collection", text=s.collection, visible=steam_ok)
        g.add(self.collection)
        self.saves = Adw.SwitchRow(title="Import saves it finds", active=s.import_saves)
        g.add(self.saves)
        general.add(g)
        st = Adw.PreferencesGroup(title="Steam" if steam_ok else "Updates",
                                  description="" if steam_ok else "Steam isn't installed. Everything works without it.")
        self.reopen = Adw.SwitchRow(title="Reopen Steam afterwards", subtitle="After a sync restarted it",
                                    active=s.reopen_steam, visible=steam_ok)
        st.add(self.reopen)
        self.upd = Adw.SwitchRow(title="Check for updates at start", subtitle="Looks at GitHub's main branch",
                                 active=s.check_updates)
        st.add(self.upd)
        general.add(st)
        tg = Adw.PreferencesGroup(title="Testing and Proton",
                                  description="Games are only started on this workspace when testing."
                                  if runner.workspace_support() else
                                  "Tests open games on the current screen (picking a workspace needs Hyprland "
                                  "with hypruse).")
        self.test_ws = Adw.SpinRow.new_with_range(1, 10, 1)
        self.test_ws.set_title("Test workspace")
        self.test_ws.set_value(s.test_workspace)
        if runner.workspace_support():
            tg.add(self.test_ws)
        self.test_secs = Adw.SpinRow.new_with_range(10, 300, 5)
        self.test_secs.set_title("Seconds a game must stay up")
        self.test_secs.set_value(s.test_seconds)
        tg.add(self.test_secs)
        inst = Adw.ActionRow(title="Install a custom Proton", subtitle="From a .tar.gz / .tar.xz / .tar.zst / .7z / .zip")
        ib = Gtk.Button(label="Choose archive…", valign=Gtk.Align.CENTER)
        ib.connect("clicked", self.pick_proton_archive)
        inst.add_suffix(ib)
        tg.add(inst)
        general.add(tg)
        rg2 = Adw.PreferencesGroup(title="Compressed installers",
                                   description="Their installer runs under Proton with the install folder set to the games folder.")
        self.repack_md5 = Adw.SwitchRow(title="Check files before installing",
                                        subtitle="Compares the .bin files with the installer's MD5 list",
                                        active=s.repack_check_md5)
        rg2.add(self.repack_md5)
        self.repack_wine = Adw.SwitchRow(title="Run installers with the system's Wine",
                                         subtitle="Try this if an installer fails under Proton" if runners.wine_binary()
                                         else "Wine isn't installed", active=s.repack_use_wine,
                                         sensitive=bool(runners.wine_binary()))
        rg2.add(self.repack_wine)
        rrow = Adw.ActionRow(title="Install from a compressed installer", subtitle="Choose the folder with setup.exe")
        rbtn = Gtk.Button(label="Choose folder…", valign=Gtk.Align.CENTER)
        rbtn.connect("clicked", lambda *_: (self.close(), win.on_choose_repack()))
        rrow.add_suffix(rbtn)
        rg2.add(rrow)
        general.add(rg2)
        self.add(general)

        launch = Adw.PreferencesPage(title="Launch", icon_name="media-playback-start-symbolic")
        lg = Adw.PreferencesGroup(title="Defaults for new games", description="Each game can still change these.")
        self.overlay = Adw.SwitchRow(title="Steam overlay", active=s.overlay)
        lg.add(self.overlay)
        has_mango, has_gm = tool_installed("mangohud"), tool_installed("gamemoderun")
        self.mango = Adw.SwitchRow(title="MangoHud", subtitle="FPS overlay" if has_mango else "Not installed",
                                   active=s.mangohud, sensitive=has_mango)
        lg.add(self.mango)
        self.gamemode = Adw.SwitchRow(title="GameMode", subtitle="CPU performance mode" if has_gm else "Not installed",
                                      active=s.gamemode, sensitive=has_gm)
        lg.add(self.gamemode)
        has_owe = bool(shutil.which("owe"))
        self.wallpaper = Adw.SwitchRow(
            title="Stop the live wallpaper while playing",
            subtitle="Gives the game about 1 GB more video memory; the wallpaper comes back when you quit"
            if has_owe else "No live wallpaper found", active=s.stop_wallpaper and has_owe, sensitive=has_owe)
        lg.add(self.wallpaper)
        self.log = Adw.SwitchRow(title="Proton log", subtitle=esc("~/steam-<appid>.log"), active=s.proton_log)
        lg.add(self.log)
        self.env = Adw.EntryRow(title="Extra variables for every game", text=s.extra_env)
        lg.add(self.env)
        launch.add(lg)
        dg = Adw.PreferencesGroup(title="Debug")
        self.record = Adw.SwitchRow(title="Record shaders on Play",
                                    subtitle="Lets the next Play after a driver update compile them first. "
                                    "Adds a recording file every run", active=s.record_shaders)
        dg.add(self.record)
        launch.add(dg)
        self.add(launch)

        saves = Adw.PreferencesPage(title="Saves", icon_name="document-save-symbolic")
        self.search_group = Adw.PreferencesGroup(
            title="Where to look for old saves",
            description="Always searched: your home folder and ~/Old Windows. Add Windows backups or user folders "
                        "(the folder with Documents and AppData in it).")
        add = Gtk.Button(icon_name="list-add-symbolic", tooltip_text="Add folder", valign=Gtk.Align.CENTER)
        add.add_css_class("flat")
        add.connect("clicked", self.add_search)
        self.search_group.set_header_suffix(add)
        self.search_rows: list[tuple[str, Adw.ActionRow]] = []
        for folder in s.search_folders:
            self.add_search_row(folder)
        saves.add(self.search_group)
        self.add(saves)

        art = Adw.PreferencesPage(title="Artwork", icon_name="image-x-generic-symbolic")
        ag = Adw.PreferencesGroup(title="SteamGridDB",
                                  description="Covers, banners and logos for the Steam library. Needs a free API key.")
        self.key = Adw.PasswordEntryRow(title="API key", text=s.steamgriddb_key)
        ag.add(self.key)
        get = Adw.ActionRow(title="Get a key", subtitle="steamgriddb.com › Preferences › API", activatable=True)
        get.add_suffix(Gtk.Image(icon_name="adw-external-link-symbolic"))
        get.connect("activated", lambda *_: open_uri("https://www.steamgriddb.com/profile/preferences/api"))
        ag.add(get)
        self.fetch = Adw.SwitchRow(title="Fetch artwork for new games", active=s.fetch_artwork)
        ag.add(self.fetch)
        art.add(ag)
        self.add(art)

        bk = Adw.PreferencesPage(title="Backups", icon_name="document-revert-symbolic")
        bg = Adw.PreferencesGroup(title="Steam settings backups",
                                  description="Made before every change: shortcuts, Proton choices and collections.")
        self.keep = Adw.SpinRow.new_with_range(1, 200, 1)
        self.keep.set_title("Backups to keep")
        self.keep.set_value(s.keep_backups)
        bg.add(self.keep)
        bk.add(bg)
        rg = Adw.PreferencesGroup(title="Restore")
        found = steam.backups()
        for folder in found[:15]:
            row = Adw.ActionRow(title=esc(folder.name), subtitle=esc(", ".join(p.name for p in folder.iterdir())))
            btn = Gtk.Button(label="Restore", valign=Gtk.Align.CENTER)
            btn.connect("clicked", lambda _b, f=folder: self.restore(f))
            row.add_suffix(btn)
            rg.add(row)
        if not found:
            rg.add(Adw.ActionRow(title="No backups yet"))
        bk.add(rg)
        if steam_ok:
            self.add(bk)

    def on_theme(self, *_) -> None:
        self.win.settings.theme = THEMES[self.theme.get_selected()][0]
        apply_theme(self.win.settings.theme)

    def add_search_row(self, folder: str) -> None:
        row = Adw.ActionRow(title=esc(folder))
        rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER, tooltip_text="Remove")
        rm.add_css_class("flat")

        def remove(*_):
            self.search_group.remove(row)
            self.search_rows.remove((folder, row))
        rm.connect("clicked", remove)
        row.add_suffix(rm)
        self.search_group.add(row)
        self.search_rows.append((folder, row))

    def add_search(self, *_):
        dialog = Gtk.FileDialog(title="Folder to search for saves")

        def done(dlg, res):
            try:
                path = dlg.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            if path not in [f for f, _ in self.search_rows]:
                self.add_search_row(path)
        dialog.select_folder(self.win, None, done)

    def pick_proton_archive(self, *_):
        dialog = Gtk.FileDialog(title="Choose a Proton archive")

        def done(dlg, res):
            try:
                path = Path(dlg.open_finish(res).get_path())
            except GLib.Error:
                return
            self.close()

            def finished(result):
                if isinstance(result, Exception):
                    self.win.error("Couldn't install Proton", plain(result), details(result))
                    return
                self.win.protons = steam.protons()
                self.win.runners = runners.all_runners()
                self.win.error(f"Installed {result.display}", "Pick it for a game on its page, or let “Fix it” try it."
                               + (" Restart Steam to list it there too." if library.steam_ready() else ""))
            self.win.run_task(f"Installing {path.name}",
                              lambda progress: protontools.install_proton(path, progress), finished)
        dialog.open(self.win, None, done)

    def pick_games_dir(self, *_):
        dialog = Gtk.FileDialog(title="Games folder")
        dialog.set_initial_folder(Gio.File.new_for_path(self.win.settings.games_dir))

        def done(dlg, res):
            try:
                path = dlg.select_folder_finish(res).get_path()
            except GLib.Error:
                return
            self.win.settings.games_dir = path
            self.games_row.set_subtitle(esc(path))
        dialog.select_folder(self.win, None, done)

    def restore(self, folder: Path) -> None:
        win = self.win
        self.close()
        win.confirm("Restore this backup?",
                    f"Steam's shortcuts, Proton choices and collections go back to how they were at {folder.name}. "
                    "Steam restarts for a moment.", "Restore",
                    lambda: win.run_steam_task("Restoring Steam's settings",
                                               lambda: steam.restore_backup(win.user, folder),
                                               f"Restored the backup from {folder.name}"))

    def save(self) -> None:
        s = self.win.settings
        s.move_by_default = self.move.get_active()
        s.proton = self.internals[self.proton.get_selected()]
        s.collection = self.collection.get_text().strip()
        s.import_saves = self.saves.get_active()
        s.reopen_steam = self.reopen.get_active()
        s.check_updates = self.upd.get_active()
        s.repack_check_md5 = self.repack_md5.get_active()
        s.repack_use_wine = self.repack_wine.get_active()
        s.overlay = self.overlay.get_active()
        s.mangohud = self.mango.get_active()
        s.gamemode = self.gamemode.get_active()
        s.stop_wallpaper = self.wallpaper.get_active()
        s.proton_log = self.log.get_active()
        s.record_shaders = self.record.get_active()
        try:
            s.extra_env = parse_env(self.env.get_text())
        except ValueError:
            pass
        s.search_folders = [f for f, _ in self.search_rows]
        s.steamgriddb_key = self.key.get_text().strip()
        s.fetch_artwork = self.fetch.get_active()
        s.keep_backups = int(self.keep.get_value())
        s.test_workspace = int(self.test_ws.get_value())
        s.test_seconds = int(self.test_secs.get_value())
        s.save()
        self.win.refresh_library()
