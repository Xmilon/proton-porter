"""Add game tab: pick a repack, archive or exe, review the form, install."""

from __future__ import annotations

from pathlib import Path

from gi.repository import Adw, Gio, GLib, Gtk

from .. import archive, compat, emulators, library, repack, runners, steam
from ..analyze import Analysis, DllChoice, SaveCandidate, analyze, overrides_string, verdict
from ..apply import Choices, Job, describe, parse_env
from .jobs import details, plain, run_job
from .widgets import APP_ID, SAVE_PLACES, esc, tool_installed, maker_button


class AddTab:
    # ------------------------------------------------------------- add tab

    def welcome_page(self) -> Gtk.Widget:
        page = Adw.StatusPage(css_classes=["compact"], icon_name=APP_ID, title="Add a Windows game",
                              description="Pick what you have, or drop it anywhere in this window. "
                                          "Proton Porter works out the fixes and adds it to your library.")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=24)
        choices = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        choices.add_css_class("boxed-list")
        for icon, title, subtitle, cb in (
            ("application-x-executable-symbolic", "A game ready to run", "Choose the game's .exe (or the .bat it starts from)",
             self.on_choose),
            ("package-x-generic-symbolic", "An archive", ".zip, .rar or .7z: extracted into your games folder",
             self.on_choose_archive),
            ("system-software-install-symbolic", "An installer", "A setup.exe, or a compressed game installer folder",
             self.on_choose_repack),
        ):
            r = Adw.ActionRow(title=title, subtitle=subtitle, activatable=True)
            r.add_prefix(Gtk.Image(icon_name=icon, pixel_size=24))
            r.add_suffix(Gtk.Image(icon_name="go-next-symbolic"))
            r.connect("activated", lambda *_a, cb=cb: cb())
            choices.append(r)
        box.append(choices)
        box.append(maker_button())
        page.set_child(Adw.Clamp(maximum_size=520, child=box))
        return page

    def on_choose_repack(self, *_):
        dialog = Gtk.FileDialog(title="Choose the installer (a compressed installer's setup.exe, or a game's installer .exe)")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        f = Gtk.FileFilter(name="Installers (.exe)")
        for pattern in ("*.exe", "*.EXE"):
            f.add_pattern(pattern)
        filters.append(f)
        dialog.set_filters(filters)
        start = Path.home() / "Downloads"
        if start.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(start)))

        def done(dlg, res):
            try:
                exe = Path(dlg.open_finish(res).get_path())
            except GLib.Error:
                return
            rp = repack.detect(exe)
            if rp is None and exe.suffix.lower() == ".exe":
                rp = repack.Repack("Installer", exe.parent, exe)  # chosen as an installer: trust that
            if rp:
                self.install_repack(rp)
            else:
                self.error("Not an installer", f"{exe.name} isn't a Windows program.")
        dialog.open(self, None, done)

    def on_choose_archive(self, *_):
        dialog = Gtk.FileDialog(title="Choose the game's archive")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        f = Gtk.FileFilter(name="Archives")
        for suffix in archive.ARCHIVE_SUFFIXES:
            f.add_suffix(suffix.lstrip("."))
        filters.append(f)
        dialog.set_filters(filters)
        dialog.open(self, None, self._archive_chosen)

    def _archive_chosen(self, dialog, result):
        try:
            path = Path(dialog.open_finish(result).get_path())
        except GLib.Error:
            return
        self.install_archive(path)

    def install_repack(self, rp: "repack.Repack") -> None:
        games = Path(self.settings.games_dir).expanduser()
        tool = (runners.pseudo(runners.WINE) if self.settings.repack_use_wine else None) \
            or next((t for t in self.protons if t.internal == self.settings.proton), None) \
            or steam.default_proton(self.protons)
        if tool is None:
            self.error("No Proton found", "Install Proton-GE, or Proton from Steam, first.")
            return

        def go():
            def done(res):
                if isinstance(res, Exception):
                    self.error(f"Couldn't install {rp.name}", plain(res), details(res))
                    return
                from ..analyze import best_exe
                exe = best_exe(res)
                if exe:
                    why = repack.needs_fix(res)
                    self.toast(f"Installed {rp.name}, but it needs a fix: {why.splitlines()[0]}" if why else f"Installed {rp.name}")
                    self.load(exe)
                else:
                    self.error("No game found", f"The installer put files in {res}, but no game .exe was found.")
            self.run_task(f"Installing {rp.name}",
                          lambda progress: repack.install(rp, games, tool, progress, self.settings.repack_check_md5), done)
        what = f"“{rp.name}”" if rp.kind == "Installer" else f"the compressed installer “{rp.name}”"
        self.confirm(f"Install {what}?",
                     ("Its files are checked against its MD5 list first. " if rp.md5_file else "")
                     + f"Then its installer opens: click through it. The install folder is preset to "
                     f"{games / rp.name}; keep it, so Proton Porter can find the game afterwards. "
                     "Extras it offers (DirectX, Visual C++) are fine to keep: the game will use "
                     "the same Windows folder the installer ran in.", "Install", go)

    def install_archive(self, path: Path) -> None:
        """Extract into <games folder>/<game>, verify, then open the Add form for it."""
        games = Path(self.settings.games_dir).expanduser()

        def done(res):
            if isinstance(res, Exception):
                self.error("Couldn't install the archive", plain(res), details(res))
                return
            from ..analyze import best_exe
            exe = best_exe(res)
            self.toast(f"Extracted and verified {res.name}")
            if exe:
                self.load(exe)
            else:
                self.error("No game found", f"{res} was extracted, but no game .exe was found in it.")
        self.run_task(f"Extracting {path.name}",
                      lambda progress: archive.install_game_archive(path, games, progress), done,
                      cancellable=True)

    def on_choose(self, *_):
        dialog = Gtk.FileDialog(title="Choose the game's .exe, archive or game file")
        filters = Gio.ListStore.new(Gtk.FileFilter)
        f = Gtk.FileFilter(name="Games (.exe, .bat, a compressed installer's setup.exe, an archive, or an emulator game file)")
        for pattern in ("*.exe", "*.EXE", "*.bat", "*.BAT", "*.cmd"):
            f.add_pattern(pattern)
        for suffix in archive.ARCHIVE_SUFFIXES:
            f.add_suffix(suffix.lstrip("."))
        for suffix in sorted({x for e in emulators.load() for x in e["rom_suffixes"]}):
            f.add_suffix(suffix.lstrip("."))
        filters.append(f)
        dialog.set_filters(filters)
        start = next((p for p in (Path("~/Old Windows").expanduser(), Path(self.settings.games_dir), Path.home())
                      if p.is_dir()), Path.home())
        dialog.set_initial_folder(Gio.File.new_for_path(str(start)))
        dialog.open(self, None, self._chosen)

    def _chosen(self, dialog, result):
        try:
            f = dialog.open_finish(result)
        except GLib.Error:
            return
        self.load(Path(f.get_path()))

    def on_drop(self, _target, value, *_):
        files = value.get_files()
        if not files:
            return False
        path = Path(files[0].get_path())
        if path.is_dir() and repack.detect(path):
            self.load(path)
        elif path.is_dir():
            self.tabs.set_visible_child_name("scan")
            self.start_scan(path)
        else:
            self.load(path)
        return True

    def load(self, exe: Path, analysis: Analysis | None = None) -> None:
        if analysis is None and (exe.is_dir() or exe.name.lower() == "setup.exe"):
            rp = repack.detect(exe)
            if rp:
                self.install_repack(rp)
                return
        if archive.is_archive(exe):
            self.install_archive(exe)
            return
        if analysis is None and exe.is_file() and emulators.for_rom(exe):
            self.load_rom(exe.resolve())
            return
        try:
            self.analysis = analysis or analyze(exe, self.search_roots())
        except Exception as error:  # noqa: BLE001
            self.error("Couldn't read that file", str(error))
            return
        self.replace(self.add_stack, "form", self.form_page(self.analysis))
        self.tabs.set_visible_child_name("add")

    def form_page(self, a: Analysis) -> Gtk.Widget:
        s = self.settings
        page = Adw.PreferencesPage()

        key, headline, why = verdict(a)
        found = Adw.PreferencesGroup(title="Here's what we found")
        card = Adw.ActionRow(title=esc(headline), subtitle=esc(why), subtitle_lines=0)
        card.add_prefix(Gtk.Image(icon_name={"works": "object-select-symbolic", "fix": "emblem-system-symbolic"}.get(
            key, "dialog-warning-symbolic"), pixel_size=32))
        found.add(card)
        page.add(found)

        g = Adw.PreferencesGroup(title="Game", description=esc(f"Engine: {a.engine}"))
        exe_row = Adw.ActionRow(title="Program", subtitle=esc(a.exe), subtitle_selectable=True)
        change = Gtk.Button(label="Change…", valign=Gtk.Align.CENTER)
        change.connect("clicked", self.on_choose)
        exe_row.add_suffix(change)
        g.add(exe_row)
        if a.other_exes:
            alt = Adw.ComboRow(title="Use another .exe", subtitle="Other programs in the folder")
            alt.set_model(Gtk.StringList.new(["(keep this one)"] + [str(p.relative_to(a.root)) for p in a.other_exes]))
            alt.connect("notify::selected",
                        lambda r, _p: r.get_selected() and self.load(a.other_exes[r.get_selected() - 1]))
            g.add(alt)
        self.name_row = Adw.EntryRow(title="Name", text=a.name)
        g.add(self.name_row)
        if any(e.exe == a.exe for e in library.entries()):
            g.add(Adw.ActionRow(title="Already in your library", subtitle="Adding it again updates the existing entry."))
        page.add(g)

        if a.warnings or a.notes:
            n = Adw.PreferencesGroup(title="What it found")
            for text in a.warnings:
                r = Adw.ActionRow(subtitle=esc(text), subtitle_lines=0)
                r.add_prefix(Gtk.Image(icon_name="dialog-warning-symbolic"))
                n.add(r)
            if a.notes:  # tips matter only when the game won't start, so they start folded
                tips = Adw.ExpanderRow(title=f"{len(a.notes)} tip{'s' if len(a.notes) > 1 else ''}",
                                       subtitle="Only needed if the game won't start")
                tips.add_prefix(Gtk.Image(icon_name="dialog-information-symbolic"))
                for text in a.notes:
                    tips.add_row(Adw.ActionRow(subtitle=esc(text), subtitle_lines=0))
                n.add(tips)
            page.add(n)

        # Everything below is optional: hidden behind "Advanced options" (the defaults come from Settings).
        adv_toggle = Adw.SwitchRow(title="Advanced options",
                                   subtitle="Folder, Proton, loader DLLs, saves, collection and artwork")
        adv_group = Adw.PreferencesGroup()
        adv_group.add(adv_toggle)
        page.add(adv_group)
        advanced: list[Gtk.Widget] = []
        adv_toggle.connect("notify::active", lambda r, _p: [w.set_visible(r.get_active()) for w in advanced])

        games_dir = Path(s.games_dir)
        loc = Adw.PreferencesGroup(title="Folder", description=esc(f"Now in {a.root.parent}"))
        self.move_row = Adw.SwitchRow(title="Move to my games folder", subtitle=esc(games_dir))
        inside = str(a.root.resolve()).startswith(str(games_dir.resolve()) + "/")
        self.move_row.set_active(s.move_by_default and not inside)
        self.move_row.set_sensitive(not inside)
        loc.add(self.move_row)
        page.add(loc)
        advanced.append(loc)

        p = Adw.PreferencesGroup(title="Running it")
        self.proton_row = Adw.ComboRow(title="Runs with", subtitle="A Proton version, the system's Wine, or none")
        self.proton_row.set_model(Gtk.StringList.new([t.display for t in self.runners] or ["(none installed)"]))
        self.proton_row.set_selected(self.default_proton_index())
        p.add(self.proton_row)
        self.args_row = Adw.EntryRow(title="Game arguments (optional)")
        p.add(self.args_row)
        emu = a.emulator
        self.emu_row = None
        if emu is not None and emu.ui_exe != a.exe:
            self.emu_row = Adw.SwitchRow(title="Also add the emulator itself",
                                         subtitle=esc(f"A second Steam entry, “{a.name} (emulator)”, opens "
                                                      f"{emu.ui_exe.name} for its settings and other games"),
                                         active=True)
            p.add(self.emu_row)
        self.env_row = Adw.EntryRow(title="Extra variables, e.g. DXVK_HUD=fps (optional)", text=s.extra_env)
        preset_gm = emu is not None and not a.native and emulators.proton_preset()
        p.add(self.env_row)
        self.overlay_row = Adw.SwitchRow(title="Steam overlay", active=s.overlay,
                                         subtitle="Turn off if the game crashes with it")
        p.add(self.overlay_row)
        has_mango, has_gm = tool_installed("mangohud"), tool_installed("gamemoderun")
        self.mango_row = Adw.SwitchRow(title="MangoHud", subtitle="FPS and temperatures on screen" if has_mango
                                       else "Not installed", active=s.mangohud and has_mango, sensitive=has_mango)
        p.add(self.mango_row)
        self.gamemode_row = Adw.SwitchRow(title="GameMode", subtitle="CPU performance mode while playing" if has_gm
                                          else "Not installed", active=(s.gamemode or preset_gm) and has_gm, sensitive=has_gm)
        p.add(self.gamemode_row)
        self.log_row = Adw.SwitchRow(title="Proton log", active=s.proton_log,
                                     subtitle=esc("Writes ~/steam-<appid>.log, for when it won't start"))
        p.add(self.log_row)
        page.add(p)
        advanced.append(p)
        self.native_offer = None
        self.native_row = self.keys_row = None
        if emu is not None and emu.roms:
            self.native_offer_rows(emu, a, p, page)

        d = Adw.PreferencesGroup(title="Loader DLLs",
                                 description="DLLs next to the game that replace Windows ones (game and mod loaders, "
                                             "ReShade, fixes). On means the game's copy is used instead of Wine's.")
        self.dll_group = d
        self.dll_rows: list[tuple[DllChoice, Adw.SwitchRow]] = []
        if not a.dlls:
            d.add(Adw.ActionRow(title="None found", subtitle="Nothing to override"))
        for dll in a.dlls:
            self.add_dll_row(dll)
        extra = Adw.EntryRow(title="Add another DLL by name", show_apply_button=True)
        extra.connect("apply", self.on_add_dll)
        d.add(extra)
        page.add(d)
        advanced.append(d)

        sv = Adw.PreferencesGroup(title="Saves",
                                  description="Copied into the game's own Proton folder. The originals stay where they are.")
        self.saves_group = sv
        self.save_rows: list[tuple[SaveCandidate, Adw.SwitchRow]] = []
        for cand in a.saves:
            self.add_save_row(cand, s.import_saves)
        if not a.saves:
            sv.add(Adw.ActionRow(title="No old saves found",
                                 subtitle="Add a folder below, or add search folders in Settings"))
        buttons = Gtk.Box(spacing=8, halign=Gtk.Align.START, margin_top=6)
        add_save = Gtk.Button(label="Add save folder…")
        add_save.connect("clicked", self.on_add_save)
        buttons.append(add_save)
        sv.add(buttons)
        page.add(sv)
        advanced.append(sv)

        st = Adw.PreferencesGroup(title="Library")
        steam_ok = library.steam_ready()
        self.in_steam_row = Adw.SwitchRow(title="In the Steam library", active=steam_ok, visible=steam_ok,
                                          subtitle="Steam starts it through Proton Porter. Steam closes for a moment")
        st.add(self.in_steam_row)
        self.collection_row = Adw.EntryRow(title="Steam collection", text=s.collection, visible=steam_ok)
        st.add(self.collection_row)
        has_key = bool(s.steamgriddb_key)
        self.art_row = Adw.SwitchRow(title="Artwork from SteamGridDB",
                                     subtitle="Cover, banner and logo" if has_key else "Add an API key in Settings first",
                                     active=has_key and s.fetch_artwork, sensitive=has_key)
        st.add(self.art_row)
        page.add(st)
        advanced.append(st)

        adv_toggle.set_active(a.emulator is not None)  # emulator bundles: the run-natively choice is in there
        for w in advanced:
            w.set_visible(adv_toggle.get_active())
        bar = Gtk.ActionBar()
        prev = Gtk.Button(label="Preview")
        prev.connect("clicked", self.on_preview)
        bar.pack_start(prev)
        add = Gtk.Button(label="Add game")
        add.add_css_class("suggested-action")
        add.connect("clicked", self.on_add)
        bar.pack_end(add)
        view = Adw.ToolbarView(content=page)
        view.add_bottom_bar(bar)
        return view

    def native_offer_rows(self, emu, a: Analysis, group: Adw.PreferencesGroup, page: Adw.PreferencesPage) -> None:
        """Hidden until a background look finds a native build (or a Flathub id to install one from)."""
        self.native_row = Adw.SwitchRow(title="Also add a native Linux entry", visible=False)
        self.keys_row = Adw.SwitchRow(title="Also copy keys and firmware", active=False, visible=False,
                                      subtitle="Your emulator data is copied either way; these files stay behind unless on")
        group.add(self.native_row)
        group.add(self.keys_row)

        def current():
            return self.native_offer[0], self.native_offer[1]
        inst = None

        def done(offer):
            nonlocal inst
            if isinstance(offer, Exception) or offer is None or self.analysis is not a:
                return
            self.native_offer = offer
            entry, native, rom = offer
            self.native_row.set_visible(native is not None)
            self.native_row.set_active(native is not None)
            self.native_row.set_subtitle(esc(f"Starts {rom.name} in the installed {entry['name']}. "
                                             "The Windows entry stays as a fallback."))
            self.keys_row.set_visible(native is not None and bool(entry.get("user_data")))
            if native is None:
                inst, _ = self.install_group(current, lambda: self.load(a.exe, a))
                page.add(inst)
        run_job(lambda: emulators.native_offer(emu), done)

    def add_dll_row(self, dll: DllChoice) -> None:
        r = Adw.SwitchRow(title=esc(f"{dll.name}.dll"), subtitle=esc(dll.reason), active=dll.enabled)
        self.dll_group.add(r)
        self.dll_rows.append((dll, r))

    def on_add_dll(self, row: Adw.EntryRow):
        name = row.get_text().strip().lower().removesuffix(".dll")
        if name and not any(d.name == name for d, _ in self.dll_rows):
            dll = DllChoice(name, "Added by you", True)
            self.analysis.dlls.append(dll)
            self.add_dll_row(dll)
        row.set_text("")

    def add_save_row(self, cand: SaveCandidate, active: bool = True) -> None:
        r = Adw.SwitchRow(title=esc(cand.source), subtitle_lines=0, active=active,
                          subtitle=esc("→ C:\\users\\steamuser\\" + cand.dest.replace("/", "\\")))
        self.saves_group.add(r)
        self.save_rows.append((cand, r))

    def on_add_save(self, *_):
        dialog = Gtk.FileDialog(title="Folder with the saves")

        def done(dlg, res):
            try:
                src = Path(dlg.select_folder_finish(res).get_path())
            except GLib.Error:
                return
            self.ask_save_dest(src)
        dialog.select_folder(self, None, done)

    def ask_save_dest(self, src: Path) -> None:
        box = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        box.add_css_class("boxed-list")
        place = Adw.ComboRow(title="Goes in")
        place.set_model(Gtk.StringList.new(SAVE_PLACES))
        sub = Adw.EntryRow(title="Folder name there", text=src.name)
        box.append(place)
        box.append(sub)
        alert = compat.AlertDialog(heading="Where did the game keep these?",
                                body="On Windows, under C:\\Users\\<you>\\. PCGamingWiki lists it for most games.")
        alert.set_extra_child(box)
        alert.add_response("cancel", "Cancel")
        alert.add_response("ok", "Add")
        alert.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)

        def respond(_a, resp):
            if resp == "ok" and sub.get_text().strip():
                cand = SaveCandidate(src, f"{SAVE_PLACES[place.get_selected()]}/{sub.get_text().strip()}", "Added by you")
                self.analysis.saves.append(cand)
                self.add_save_row(cand)
        alert.connect("response", respond)
        alert.present(self)

    def form_choices(self) -> tuple[str, Choices]:
        a = self.analysis
        for dll, row in self.dll_rows:
            dll.enabled = row.get_active()
        name = self.name_row.get_text().strip()
        if not name:
            raise ValueError("The game needs a name.")
        if not self.runners:
            raise ValueError("No Proton found.")
        s = self.settings
        c = Choices(
            name=name,
            proton=self.runners[self.proton_row.get_selected()],
            in_steam=self.in_steam_row.get_active(),
            move_to=Path(s.games_dir) if self.move_row.get_active() else None,
            args=self.args_row.get_text(),
            extra_env=parse_env(self.env_row.get_text()),
            collection=self.collection_row.get_text(),
            saves=[cand for cand, row in self.save_rows if row.get_active()],
            overlay=self.overlay_row.get_active(),
            restart_steam=s.reopen_steam,
            mangohud=self.mango_row.get_active(),
            gamemode=self.gamemode_row.get_active(),
            proton_log=self.log_row.get_active(),
            artwork_key=s.steamgriddb_key if self.art_row.get_active() else "",
        )
        return overrides_string(a.dlls), c

    def on_preview(self, *_):
        try:
            dlls, c = self.form_choices()
        except ValueError as error:
            self.error("Check the form", str(error))
            return
        label = Gtk.Label(label=describe(self.analysis, dlls, c), selectable=True, xalign=0, wrap=True)
        label.add_css_class("monospace")
        alert = compat.AlertDialog(heading="This is what will happen")
        alert.set_extra_child(label)
        alert.add_response("close", "Close")
        alert.present(self)

    def on_add(self, *_):
        try:
            dlls, c = self.form_choices()
        except ValueError as error:
            self.error("Check the form", str(error))
            return
        jobs = [Job(self.analysis, dlls, c)]
        emu = self.analysis.emulator
        if self.emu_row is not None and self.emu_row.get_active():
            from dataclasses import replace
            ea = analyze(emu.ui_exe, [])
            # same folder, so no second move; same Proton and options as the game
            jobs.append(Job(ea, overrides_string(ea.dlls), replace(c, name=f"{c.name} (emulator)", move_to=None,
                                                                    saves=[], args="")))
        offer = self.native_offer
        if self.native_row is not None and self.native_row.get_active() and offer and offer[1]:
            entry, native, rom = offer
            bundle, keys, move_to = emu.ui_exe.parent, self.keys_row.get_active(), c.move_to
            rom = emulators.moved_rom(rom, self.analysis.root, move_to)

            def prep():
                # before the game moves; a copy, never a move
                return emulators.copy_user_data(entry, native, bundle, keys)

            def copied(notes):
                if isinstance(notes, Exception):
                    self.error("Couldn't copy the emulator's data", plain(notes), details(notes))
                    return
                nj = emulators.rom_job(rom, entry, native, c.user, f"{c.name} (native)", c.collection,
                                       c.artwork_key, c.overlay)
                self.run_jobs([*jobs, nj], notes)
            run_job(prep, copied, self.error)
            return
        self.run_jobs(jobs)
