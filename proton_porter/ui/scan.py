"""Scan folder tab: find games in a folder and add them in bulk."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import compat, emulators, runners, steam
from ..analyze import Analysis, overrides_string, scan_folder
from ..apply import Choices, Job
from .jobs import details, plain, run_job
from .widgets import esc, tool_installed


class ScanTab:
    # ------------------------------------------------------------ scan tab

    def scan_intro(self) -> Gtk.Widget:
        page = Adw.StatusPage(icon_name="folder-symbolic", title="Add a whole folder of games",
                              description="Pick a folder like your old Windows “Program Files” or a games folder. "
                                          "Each sub-folder with a game in it is listed; tick the ones to add.")
        btn = Gtk.Button(label="Choose folder…", halign=Gtk.Align.CENTER)
        btn.add_css_class("suggested-action")
        btn.add_css_class("pill")
        btn.connect("clicked", self.on_scan_choose)
        page.set_child(btn)
        return page

    def on_scan_choose(self, *_):
        dialog = Gtk.FileDialog(title="Folder with games")
        start = next((p for p in (Path("~/Old Windows/Programmi").expanduser(), Path("~/Old Windows").expanduser(),
                                  Path(self.settings.games_dir)) if p.is_dir()), Path.home())
        dialog.set_initial_folder(Gio.File.new_for_path(str(start)))

        def done(dlg, res):
            try:
                self.start_scan(Path(dlg.select_folder_finish(res).get_path()))
            except GLib.Error:
                pass
        dialog.select_folder(self, None, done)

    def start_scan(self, folder: Path) -> None:
        wait = Adw.StatusPage(title="Looking for games…", description=esc(folder))
        wait.set_child(compat.Spinner(width_request=32, height_request=32))
        self.replace(self.scan_stack, "results", wait)
        roots = self.search_roots()

        def done(res):
            if isinstance(res, Exception):
                self.error("Couldn't scan that folder", plain(res), details(res))
                res = [], []
            self.show_scan(folder, *res)
        run_job(lambda: (scan_folder(folder, roots), emulators.resolve(emulators.scan_roms(folder))), done, self.error)

    def show_scan(self, folder: Path, found: list[tuple[Analysis, bool]], roms=()) -> None:
        known = {e.exe for e in steam.library(self.user)} if self.user else set()
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(title=esc(folder.name or folder),
                                     description=f"{len(found)} program(s) found. Likely games are ticked; check the rest." if found else "")
        rows: list[tuple[Analysis, Adw.SwitchRow]] = []
        for a, likely in found:
            already = a.exe in known
            bits = [a.engine, str(a.exe.relative_to(folder))]
            on = [d.name for d in a.dlls if d.enabled]
            if on:
                bits.append("DLLs: " + ", ".join(on))
            if a.saves:
                bits.append(f"{len(a.saves)} save folder(s)")
            if already:
                bits.insert(0, "already in Steam")
            row = Adw.SwitchRow(title=esc(a.name), subtitle=esc("  ·  ".join(bits)),
                                subtitle_lines=2, active=likely and not already)
            details = Gtk.Button(icon_name="document-edit-symbolic", valign=Gtk.Align.CENTER,
                                 tooltip_text="Open in the Add tab to fine-tune")
            details.add_css_class("flat")
            details.connect("clicked", lambda _b, an=a: self.load(an.exe, an))
            row.add_suffix(details)
            group.add(row)
            rows.append((a, row))
        if not found and not roms:
            group.add(Adw.ActionRow(title="Nothing found", subtitle="No .exe files in the sub-folders"))
        page.add(group)
        rom_groups, rom_rows = self.rom_rows(list(roms), folder)
        for g in rom_groups:
            page.add(g)

        bar = Gtk.ActionBar()
        again = Gtk.Button(label="Other folder…")
        again.connect("clicked", self.on_scan_choose)
        bar.pack_start(again)
        add = Gtk.Button(label="Add selected")
        add.add_css_class("suggested-action")
        add.connect("clicked", lambda *_: self.add_scanned([a for a, r in rows if r.get_active()],
                                                      [x for x, r in rom_rows if r.get_active()]))
        bar.pack_end(add)
        view = Adw.ToolbarView(content=page)
        view.add_bottom_bar(bar)
        self.replace(self.scan_stack, "results", view)

    def add_scanned(self, games: list[Analysis], roms=()) -> None:
        if not games and not roms:
            self.toast("Nothing selected")
            return
        if not self.user or (games and not self.protons):
            self.error("Not ready", "Steam or Proton isn't set up.")
            return
        s = self.settings
        chosen = next((t for t in self.runners if t.internal == s.proton), None) or steam.default_proton(self.protons)
        jobs = []
        for a in games:
            inside = str(a.root.resolve()).startswith(str(Path(s.games_dir).resolve()) + "/")
            proton = runners.pseudo(runners.NATIVE) if a.native else chosen
            c = Choices(name=a.name, proton=proton, user=self.user,
                        move_to=Path(s.games_dir) if s.move_by_default and not inside else None,
                        extra_env=s.extra_env, collection=s.collection,
                        saves=a.saves if s.import_saves else [], overlay=s.overlay, restart_steam=s.reopen_steam,
                        mangohud=s.mangohud and tool_installed("mangohud"),
                        gamemode=s.gamemode and tool_installed("gamemoderun"), proton_log=s.proton_log,
                        artwork_key=s.steamgriddb_key if s.fetch_artwork else "")
            jobs.append(Job(a, overrides_string(a.dlls), c))
        jobs += [emulators.rom_job(rom, e, native, self.user,
                                   artwork_key=s.steamgriddb_key if s.fetch_artwork else "", overlay=s.overlay)
                 for rom, e, native in roms]
        self.run_jobs(jobs)
