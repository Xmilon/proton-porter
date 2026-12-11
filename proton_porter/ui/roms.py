"""Game files (ROMs, disc images): the Add form that starts one in a native emulator."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path

from gi.repository import Adw, Gtk

from .. import emulators
from .jobs import details, plain, run_job
from .widgets import esc


class RomTab:
    def load_rom(self, rom: Path) -> None:
        cands = emulators.for_rom(rom)
        wait = Adw.StatusPage(title="Looking for emulators…", description=esc(rom.name))
        self.replace(self.add_stack, "form", wait)
        self.tabs.set_visible_child_name("add")

        def done(found):
            if isinstance(found, Exception):
                self.error("Couldn't look for emulators", plain(found), details(found))
                self.add_stack.set_visible_child_name("welcome")
                return
            self.replace(self.add_stack, "form", self.rom_form(rom, found))
        run_job(lambda: [(e, emulators.find_native(e)) for e in cands], done, self.error)

    def rom_form(self, rom: Path, found: list[tuple[dict, list[str] | None]]) -> Gtk.Widget:
        s = self.settings
        page = Adw.PreferencesPage()
        g = Adw.PreferencesGroup(title="Game file", description=esc(rom))
        name_row = Adw.EntryRow(title="Name in Steam", text=emulators.clean_name(rom))
        g.add(name_row)
        emu_row = Adw.ComboRow(title="Emulator", subtitle="Starts the game file directly, without its own window")
        emu_row.set_model(Gtk.StringList.new([f"{e['name']}: {'installed' if n else 'not installed'}" for e, n in found]))
        g.add(emu_row)
        page.add(g)
        hint = Adw.PreferencesGroup(title="Controller")
        hint_row = Adw.ActionRow(title=esc(emulators.controller_hint(found[0][0])) if found else "", title_lines=0)
        hint.add(hint_row)
        page.add(hint)

        st = Adw.PreferencesGroup(title="Steam")
        coll_row = Adw.EntryRow(title="Collection", text=found[0][0]["collection"] if found else "")
        st.add(coll_row)
        has_key = bool(s.steamgriddb_key)
        art_row = Adw.SwitchRow(title="Artwork from SteamGridDB",
                                subtitle="Cover, banner and logo" if has_key else "Add an API key in Settings first",
                                active=has_key and s.fetch_artwork, sensitive=has_key)
        st.add(art_row)
        page.add(st)

        def current() -> tuple[dict, list[str] | None]:
            return found[emu_row.get_selected()]

        inst, update_install = self.install_group(current, lambda: self.load_rom(rom))
        page.add(inst)

        add = Gtk.Button(label="Add to Steam")
        add.add_css_class("suggested-action")

        def refresh(*_):
            e, native = current()
            coll_row.set_text(e["collection"])
            hint_row.set_title(esc(emulators.controller_hint(e)))
            update_install()
            add.set_sensitive(native is not None)

        def on_add(*_):
            e, native = current()
            if not self.user or native is None:
                self.error("Not ready", "Steam isn't set up, or the emulator isn't installed.")
                return
            try:
                job = emulators.rom_job(rom, e, native, self.user, name_row.get_text(), coll_row.get_text(),
                                        s.steamgriddb_key if art_row.get_active() else "", s.overlay)
            except (OSError, ValueError) as error:
                self.error("Couldn't add it", str(error))
                return
            self.run_jobs([job])

        emu_row.connect("notify::selected", refresh)
        add.connect("clicked", on_add)
        refresh()
        bar = Gtk.ActionBar()
        bar.pack_end(add)
        view = Adw.ToolbarView(content=page)
        view.add_bottom_bar(bar)
        return view

    def install_group(self, current, reload) -> tuple[Adw.PreferencesGroup, Callable[[], None]]:
        """The "X isn't installed: Install from Flathub" row for current() == (entry, native command or None).

        Returns the group and a function that refreshes it; reload() runs after a successful install."""
        inst = Adw.PreferencesGroup()
        msg = Adw.ActionRow(subtitle_lines=0)
        install = Gtk.Button(label="Install from Flathub", valign=Gtk.Align.CENTER)
        install.add_css_class("suggested-action")
        msg.add_suffix(install)
        inst.add(msg)

        def update():
            e, native = current()
            inst.set_visible(native is None)
            cmd = emulators.install_command(e)
            install.set_visible(cmd is not None)
            msg.set_title(esc(f"{e['name']} isn't installed"))
            msg.set_subtitle(esc("It is installed for you only, from Flathub, when you click." if cmd else
                                 "Install it from your distro or the project's site, then reopen this file."))

        def on_install(*_):
            e, _n = current()
            cmd = emulators.install_command(e)
            if cmd is None:
                return

            def run(progress):
                progress(f"Installing {e['name']} from Flathub", None)
                r = subprocess.run(cmd, capture_output=True, text=True)
                if r.returncode:
                    raise RuntimeError((r.stderr or r.stdout).strip()[-400:] or f"{cmd[0]} failed")

            def done(res):
                if isinstance(res, Exception):
                    self.error(f"Couldn't install {e['name']}", plain(res), details(res))
                else:
                    reload()  # look again
            self.confirm(f"Install {e['name']}?", "This runs: " + " ".join(cmd), "Install",
                         lambda: self.run_task(f"Installing {e['name']}", run, done))
        install.connect("clicked", on_install)
        update()
        return inst, update

    def rom_rows(self, found: list[tuple[Path, dict, list[str] | None]], folder: Path):
        """Scan results as one group per system; returns (groups, [(job args, switch row)])."""
        groups: dict[str, Adw.PreferencesGroup] = {}
        rows = []
        for rom, e, native in found:
            group = groups.get(e["system"])
            if group is None:
                group = groups[e["system"]] = Adw.PreferencesGroup(title=esc(e["system"] + " game files"))
            rel = rom.relative_to(folder)
            row = Adw.SwitchRow(title=esc(emulators.clean_name(rom)), subtitle_lines=2, active=native is not None,
                                sensitive=native is not None,
                                subtitle=esc(f"{e['name']}  ·  {rel}" if native else f"install {e['name']} first  ·  {rel}"))
            group.add(row)
            rows.append(((rom, e, native), row))
        return list(groups.values()), rows
