"""Library tab: the games already added and what you can do with them."""

from __future__ import annotations

import dataclasses
import subprocess
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

from .. import analyze, apply, compat, desktop, doctor, emulators, library, precompile, runner, runners, steam, uninstall
from ..apply import data_dir
from .jobs import details, plain, run_job
from .widgets import esc, open_path, tool_installed


# Covers are decoded off the UI thread at the size shown, once per file version.
_COVERS: dict[tuple[str, int, int], Gdk.Texture] = {}
_DECODE = ThreadPoolExecutor(max_workers=4)


def _load_cover(pic: Gtk.Picture, art: Path, width: int) -> None:
    try:
        key = (str(art), art.stat().st_mtime_ns, width)
    except OSError:
        return
    if key in _COVERS:
        pic.set_paintable(_COVERS[key])
        pic.add_css_class("loaded")  # before it is shown: no fade
        return

    def work() -> None:
        try:  # 2x for HiDPI screens
            pb = GdkPixbuf.Pixbuf.new_from_file_at_scale(str(art), width * 2, -1, True)
        except GLib.Error:
            return

        def ui() -> bool:
            _COVERS[key] = Gdk.Texture.new_for_pixbuf(pb)
            pic.set_paintable(_COVERS[key])
            pic.add_css_class("loaded")  # CSS fades it in
            return False
        GLib.idle_add(ui)
    _DECODE.submit(work)


class _Compiling:
    """Shaders being compiled before a game starts: what the window and the Play button show."""

    def __init__(self) -> None:
        self.cancel = threading.Event()
        self.frac = 0.0
        self.bars: list[Gtk.ProgressBar] = []
        self.labels: list[Adw.ButtonContent] = []
        self.dialog: Gtk.Widget | None = None


class LibraryTab:
    running: dict[int, str] = {}  # appid -> token of games started with Play
    compiling: dict[int, _Compiling] = {}
    # ---------------------------------------------------------- library tab

    def refresh_library(self) -> None:
        """Home: every non-Steam game as a cover card with a status badge, with search and filters.
        A card opens the game's page; when that page was open it is rebuilt for the same game."""
        entries = [(e, emulators.for_shortcut(e.exe, e.launch_options)) for e in library.entries()]
        names = {t.internal: t.display for t in self.runners}
        runs_with = lambda e: names.get(e.tool, e.tool) or "No Proton set"  # noqa: E731
        # Filter choices: (label, test); the label is what is remembered.
        filters = [("Everything", lambda e, emu: True), ("Windows games", lambda e, emu: emu is None),
                   ("Emulators", lambda e, emu: emu is not None)]
        labels = [f[0] for f in filters]
        chosen = labels.index(self.library_filter) if getattr(self, "library_filter", "") in labels else 0

        search = Gtk.SearchEntry(placeholder_text="Search games", hexpand=True)
        search.update_property([Gtk.AccessibleProperty.LABEL], ["Search games"])
        show = Gtk.DropDown(model=Gtk.StringList.new(labels), selected=chosen, tooltip_text="Show")
        show.update_property([Gtk.AccessibleProperty.LABEL], ["Show"])
        show.connect("notify::selected", lambda d, _p: (setattr(self, "library_filter", labels[d.get_selected()]),
                                                         grid.invalidate_filter(), update_empty()))
        refresh = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text="Refresh")
        refresh.update_property([Gtk.AccessibleProperty.LABEL], ["Refresh"])
        refresh.connect("clicked", lambda *_: self.refresh_library())
        show.add_css_class("flat")
        refresh.add_css_class("flat")
        bar = Gtk.Box(spacing=6, css_classes=["library-bar"])
        for w in (search, show, refresh):
            bar.append(w)

        grid = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True, column_spacing=4,
                           row_spacing=6, min_children_per_line=2, max_children_per_line=8, valign=Gtk.Align.START)
        badges: list[tuple[steam.LibraryEntry, Gtk.Label]] = []
        test = {}  # card -> (entry, emulator), for the filter
        for e, emu in entries:
            card, badge = self.game_card(e, emu, runs_with(e))
            badges.append((e, badge))
            grid.append(card)
            test[card] = (e, emu)

        def visible(child: Gtk.FlowBoxChild) -> bool:
            e, emu = test[child.get_child()]
            return filters[show.get_selected()][1](e, emu) and search.get_text().lower() in e.name.lower()
        grid.set_filter_func(visible)
        search.connect("search-changed", lambda *_: grid.invalidate_filter())
        self.library_search = search  # Ctrl+F

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        box.append(grid)
        empty = Adw.StatusPage(css_classes=["compact"], icon_name="applications-games-symbolic",
                               title="No games yet" if not entries else "Nothing matches this filter",
                               description="Add a Windows game, a game file for an emulator, or scan a folder."
                               if not entries else "Choose “Everything” to see all your games.")
        if not entries:
            add = Gtk.Button(label="Add a game", halign=Gtk.Align.CENTER)
            add.add_css_class("suggested-action")
            add.add_css_class("pill")
            add.connect("clicked", lambda *_: self.tabs.set_visible_child_name("add"))
            empty.set_child(add)
        box.append(empty)

        def update_empty() -> None:
            empty.set_visible(not any(filters[show.get_selected()][1](e, emu) for e, emu in entries))
        update_empty()
        # the search bar stays put while the covers scroll under it
        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True, child=Adw.Clamp(
            maximum_size=1200, margin_top=6, margin_bottom=24, margin_start=12, margin_end=12, child=box))
        page = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        page.append(Adw.Clamp(maximum_size=1200, margin_top=12, margin_bottom=6, margin_start=18, margin_end=18, child=bar))
        page.append(scroller)
        current = getattr(self, "current_game", None) if self.library_stack.get_visible_child_name() == "game" else None
        self.replace(self.library_stack, "list", page)
        again = next(((e, emu) for e, emu in entries if e.appid == current), None)
        if again:
            self.show_game(*again)

        def fill(statuses):  # badges read logs, so they fill in after the grid is shown
            if isinstance(statuses, Exception):
                return
            for (_e, label), key in zip(badges, statuses):
                if key != "untested":  # on the grid only states worth a look get a pill; the game page shows all
                    self.set_badge(label, key)
        run_job(lambda: [runner.status(e) for e, _b in badges], fill)

    @staticmethod
    def set_badge(label: Gtk.Label, key: str) -> None:
        """A pill with the status word; its color says the same (see assets/style.css)."""
        label.set_label(runner.STATUSES[key])
        for k in runner.STATUSES:
            label.remove_css_class(f"status-{k}")
        label.add_css_class(f"status-{key}")
        label.set_visible(True)

    def cover_art(self, e: steam.LibraryEntry) -> Path | None:
        """The game's cover (from Steam's grid folder for games that came from Steam), if there is one."""
        return Path(e.cover) if e.cover and Path(e.cover).is_file() else None

    def icon_file(self, e: steam.LibraryEntry) -> Path | None:
        icon = Path(e.icon) if e.icon else data_dir() / "icons" / f"{e.appid}.png"
        return icon if icon.suffix.lower() in (".png", ".jpg", ".jpeg", ".ico", ".svg") and icon.is_file() else None

    def cover(self, e: steam.LibraryEntry, width: int) -> Gtk.Widget:
        """The Steam library cover, else the game's icon on a soft gradient tile, always 2:3."""
        height = width * 3 // 2
        art = self.cover_art(e)
        if art:
            pic = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True, css_classes=["cover-art"])
            _load_cover(pic, art, width)
            # the clamp keeps the 2x-decoded texture from widening the card; its tile shows until the cover fades in
            tile = Adw.Clamp(orientation=Gtk.Orientation.HORIZONTAL, maximum_size=width, tightening_threshold=width,
                             width_request=width, height_request=height, halign=Gtk.Align.START,
                             valign=Gtk.Align.START, child=pic, css_classes=["cover", "cover-blank"])
            tile.set_overflow(Gtk.Overflow.HIDDEN)
            return tile
        icon = self.icon_file(e)
        image = Gtk.Image(file=str(icon), pixel_size=width // 2) if icon \
            else Gtk.Image(icon_name="applications-games-symbolic", pixel_size=width // 3)
        image.set_vexpand(True)
        frame = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=width, height_request=height,
                        halign=Gtk.Align.START, valign=Gtk.Align.START, css_classes=["cover", "cover-blank"])
        frame.set_overflow(Gtk.Overflow.HIDDEN)
        frame.append(image)
        return frame

    def game_card(self, e: steam.LibraryEntry, emu: emulators.ShortcutEmulator | None,
                  runs_with: str) -> tuple[Gtk.Widget, Gtk.Label]:
        """A clickable cover with the status pill on it (filled in later); the name goes under real cover art."""
        width = 150
        art = Gtk.Overlay(child=self.cover(e, width))
        badge = Gtk.Label(visible=False, halign=Gtk.Align.START, valign=Gtk.Align.START, margin_start=6,
                          margin_top=6, css_classes=["badge"])
        art.add_overlay(badge)
        inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=width)
        inner.append(art)
        sub = f"{emu.entry['system']} · {emulators.short_name(emu.entry)}" if emu else runs_with
        inner.append(Gtk.Label(label=e.name, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1,
                               css_classes=["card-title"]))
        inner.append(Gtk.Label(label=sub, xalign=0, ellipsize=Pango.EllipsizeMode.END, max_width_chars=1,
                               css_classes=["card-sub"]))
        button = Gtk.Button(child=inner, tooltip_text=e.name, halign=Gtk.Align.CENTER, css_classes=["game-card"])  # the search matches the tooltip
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"{e.name}, {sub}"])
        button.connect("clicked", lambda *_: self.show_game(e, emu))
        return button, badge

    def show_game(self, e: steam.LibraryEntry, emu: emulators.ShortcutEmulator | None = None) -> None:
        """The game page: a hero (blurred cover behind cover, title, status and Play), Fix it, Test and Logs
        beside Play, the settings folded away, and the rest in the ⋮ menu."""
        self.current_game = e.appid
        runs = e.exe.is_file()
        names = {t.internal: t.display for t in self.runners}
        runs_with = names.get(e.tool, e.tool) or "No Proton set (runs natively)"

        backdrop_file = self.cover_art(e) or self.icon_file(e)
        if backdrop_file:
            backdrop: Gtk.Widget = Gtk.Picture(can_shrink=True, content_fit=Gtk.ContentFit.COVER,
                                               css_classes=["hero-bg"])
            _load_cover(backdrop, backdrop_file, 150)  # blurred, so a small decode is enough
        else:
            backdrop = Gtk.Box(css_classes=["hero-blank"])
        # The backdrop is an overlay so the picture's own size never sets the hero's height; the details do.
        hero = Gtk.Overlay(child=Gtk.Box(), css_classes=["hero"])
        hero.set_overflow(Gtk.Overflow.HIDDEN)
        hero.add_overlay(backdrop)
        hero.add_overlay(Gtk.Box(css_classes=["hero-fade"]))

        # Cover beside the details; on a narrow window (Steam Deck, 390 px) the details go under the cover.
        top = Gtk.Box(spacing=24, margin_top=24, margin_bottom=18, margin_start=18, margin_end=18)
        self.hero_top = top
        icon = self.icon_file(e)
        if self.cover_art(e) or not icon:
            hero_cover = self.cover(e, 150)
            hero_cover.add_css_class("hero-cover")
            top.append(hero_cover)
        else:  # no cover art: the icon alone, not a mostly empty tile
            top.append(Gtk.Image(file=str(icon), pixel_size=112, halign=Gtk.Align.START, valign=Gtk.Align.END))
        info = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10, valign=Gtk.Align.END, hexpand=True)
        title = Gtk.Label(label=e.name, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                          css_classes=["hero-title"])
        info.append(title)
        meta = Gtk.Box(spacing=8)
        badge = Gtk.Label(visible=False, valign=Gtk.Align.CENTER, css_classes=["badge"])
        meta.append(badge)
        sub = Gtk.Label(label=f"{emu.label()} · {runs_with}" if emu and emu.windows else emu.label() if emu
                        else runs_with, xalign=0, wrap=True, hexpand=True, css_classes=["dim-label"])
        meta.append(sub)
        info.append(meta)
        run_job(lambda: runner.status(e), lambda key: isinstance(key, str) and self.set_badge(badge, key))

        actions = Gtk.Box(spacing=6, margin_top=6)
        running = self.running.get(e.appid)
        compiling = self.compiling.get(e.appid)
        content = Adw.ButtonContent(icon_name="media-playback-stop-symbolic" if running
                                    else "media-playback-start-symbolic", label="Stop" if running else "Play")
        if compiling:  # click opens the progress window again
            content.set_label(f"Shaders {int(compiling.frac * 100)}%")
            compiling.labels.append(content)
        play = Gtk.Button(sensitive=runs, child=content,
                          css_classes=["destructive-action" if running else "suggested-action", "pill", "play"])
        play.connect("clicked", lambda *_: runner.stop(running) if running else self.play_game(e))
        actions.append(play)
        more = Gtk.Box(spacing=6)
        actions.append(more)
        for label, cb, ok in (("Fix it…", lambda: self.fix_game(e), runs),
                              ("Test", lambda: self.test_game(e), runs),
                              ("Logs", lambda: self.show_latest_log(e), True)):
            b = Gtk.Button(label=label, sensitive=ok, valign=Gtk.Align.CENTER, css_classes=["pill", "secondary"])
            b.connect("clicked", lambda _b, cb=cb: cb())
            more.append(b)
        more.append(self.game_menu(e, emu))
        info.append(actions)
        self.hero_actions = actions
        top.append(info)
        self.set_narrow(getattr(self, "narrow", False))
        fit = Adw.Clamp(maximum_size=900, child=top, valign=Gtk.Align.END)
        hero.add_overlay(fit)
        hero.set_measure_overlay(fit, True)  # the hero grows with the title, so nothing is cut off

        settings = Adw.ExpanderRow(title="Settings", subtitle="Program, Proton, app launcher, logging")
        settings.add_prefix(Gtk.Image(icon_name="emblem-system-symbolic"))
        settings.add_row(Adw.ActionRow(title="Program", subtitle=esc(e.exe), subtitle_selectable=True))
        if emu:
            settings.add_row(Adw.ActionRow(title="Emulator", subtitle=esc(f"{emu.entry['name']}: " + (
                "Windows build through Proton" if emu.windows else "native Linux build"))))
            if emu.rom:
                settings.add_row(Adw.ActionRow(title="Game file", subtitle=esc(emu.rom), subtitle_selectable=True))
        choices = [t for t in self.runners if t.internal != runners.NATIVE or e.tool == runners.NATIVE
                   or runners.is_native(e.exe)]
        runs_row = Adw.ComboRow(title="Runs with", model=Gtk.StringList.new([t.display for t in choices]))
        current = next((i for i, t in enumerate(choices) if t.internal == e.tool), None)
        if current is not None:
            runs_row.set_selected(current)
        runs_row.connect("notify::selected", lambda r, _p: r.get_selected() != current
                         and self.change_runner(e, choices[r.get_selected()]))
        settings.add_row(runs_row)
        launcher = Adw.SwitchRow(title="Show in the app launcher", subtitle="With the game's icon; starts it with Proton Porter",
                                 active=desktop.exists(e.appid))
        launcher.connect("notify::active", lambda r, _p: self.toggle_launcher(e, r.get_active()))
        settings.add_row(launcher)
        if library.steam_ready():
            in_steam = Adw.SwitchRow(title="In the Steam library", active=e.in_steam,
                                     subtitle="Steam starts it through Proton Porter (Proton, variables and the "
                                              "prefix stay here)")
            in_steam.connect("notify::active", lambda r, _p: r.get_active() != e.in_steam
                             and self.toggle_in_steam(e, r.get_active()))
            settings.add_row(in_steam)
            waiting = [g for g in library.entries() if library.pending(g)]
            sync = Adw.ActionRow(title="Sync to Steam", subtitle=(
                f"{len(waiting)} game{'s' if len(waiting) != 1 else ''} not up to date in Steam. Steam closes for a "
                "moment and reopens" if waiting else "Steam is up to date"))
            now = Gtk.Button(label="Sync now", valign=Gtk.Align.CENTER, sensitive=bool(waiting))
            now.connect("clicked", lambda *_: self.sync_now(waiting))
            sync.add_suffix(now)
            settings.add_row(sync)
        logging_on = runner.steam_logging(e.launch_options)
        if e.steam_appid is not None and not e.synced:  # Steam still starts it itself, so its launches need a log
            slog = Adw.SwitchRow(title="Log Steam launches",
                                 subtitle="Keeps a Proton log when you start it from Steam; see Logs",
                                 active=logging_on, sensitive=not runners.is_pseudo(e.tool))
            slog.connect("notify::active", lambda r, _p: r.get_active() != logging_on
                         and self.toggle_steam_log(e, r.get_active()))
            settings.add_row(slog)
        vram_on = runner.vram_saving(e.launch_options)
        tip_row = Adw.ActionRow(title="Recommended for this game", visible=False, title_lines=0, subtitle_lines=0)
        tip_row.add_prefix(Gtk.Image(icon_name="starred-symbolic"))
        settings.add_row(tip_row)  # first in the list; the scan below fills it in
        tip_slot = Gtk.Box()
        vram_row = Adw.SwitchRow(title="Save video memory", visible=False, active=vram_on, subtitle=(
            "Keeps game data out of video memory when it runs short. Helps with freezes on 8 GB cards; "
            "turn off if the game runs slower"))
        vram_row.connect("notify::active", lambda r, _p: r.get_active() != vram_on
                         and self.toggle_vram(e, r.get_active()))
        dx11_on = "-dx11" in e.launch_options.split()

        def dx11_row(supported) -> None:  # the exe is scanned in the background
            if supported is True or dx11_on:
                row = Adw.SwitchRow(title="DX11 mode", subtitle="Unreal game: much less shader stutter. "
                                    "Turn off if it won't start", active=dx11_on)
                row.connect("notify::active", lambda r, _p: r.get_active() != dx11_on
                            and self.toggle_dx11(e, r.get_active()))
                settings.add_row(row)

        cap_slot = Adw.ExpanderRow(title="Limit texture memory", show_enable_switch=True, visible=False,
                                   subtitle="Unreal game: caps how much video memory textures may take")
        settings.add_row(cap_slot)  # filled in once the exe and the card are known

        def tips_scan():  # reads the exe, so it runs in the background
            vram = analyze.gpu_vram_mb()
            return analyze.vram_tip(e.exe, vram), analyze.unreal_dx12(e.exe), analyze.is_unreal(e.exe), vram

        def tips_ready(res) -> None:
            if isinstance(res, Exception) or self.current_game != e.appid:
                return
            tip, dx12, unreal, vram = res
            if unreal:
                self.texture_cap_rows(e, cap_slot, vram)
            vram_row.set_visible(dx12 or vram_on)
            if tip is None:
                return
            title, text = tip
            tip_row.set_title(esc(f"Recommended: {title}"))  # not the switch's own title, so it isn't mistaken for one
            tip_row.set_subtitle(esc(text + (" It's on for this game." if vram_on else "")))
            tip_row.set_visible(True)
            if not vram_on and not library.tips_dismissed(e.appid):
                tip_slot.append(self.tip_card(e, title, text))
        if not runners.is_pseudo(e.tool):
            run_job(lambda: analyze.unreal_dx11(e.exe), dx11_row)
            run_job(tips_scan, tips_ready)
            settings.add_row(vram_row)
        if e.launch_options:
            settings.add_row(Adw.ActionRow(title="Launch options", subtitle=esc(e.launch_options),
                                           subtitle_selectable=True))
        group = Adw.PreferencesGroup()
        group.add(settings)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(hero)
        box.append(Adw.Clamp(maximum_size=900, margin_start=12, margin_end=12, child=tip_slot))
        box.append(Adw.Clamp(maximum_size=900, margin_bottom=24, margin_start=12, margin_end=12, child=group))
        page = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER, child=box)
        self.replace(self.library_stack, "game", page)
        play.grab_focus()

    def set_narrow(self, narrow: bool) -> None:
        """From the window's breakpoint: on a narrow window the game page's details go under the cover."""
        self.narrow = narrow
        top = getattr(self, "hero_top", None)
        if top is not None:
            top.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)
            top.set_spacing(14 if narrow else 24)
        actions = getattr(self, "hero_actions", None)
        if actions is not None:  # Play gets a row of its own, the rest go under it
            actions.set_orientation(Gtk.Orientation.VERTICAL if narrow else Gtk.Orientation.HORIZONTAL)

    def game_menu(self, e: steam.LibraryEntry, emu: emulators.ShortcutEmulator | None = None) -> Gtk.MenuButton:
        """What the page buttons don't cover, grouped: protontricks, folders, removing;
        for an emulator entry also the emulator itself, its game file and its data folder."""
        prefix = steam.prefix_dir(e.appid)
        sections: tuple = (
            (("tricks", "Protontricks", lambda: self.protontricks(e),
              tool_installed("protontricks") and library.steam_prefix(e.appid)),),
            (("folder", "Open game folder", lambda: open_path(e.start_dir), e.start_dir.is_dir()),
             ("pfx", "Open Proton folder", lambda: open_path(prefix / "pfx/drive_c"), (prefix / "pfx/drive_c").is_dir())),
            (("reset", "Reset Proton folder…", lambda: self.reset_prefix(e), prefix.is_dir()),
             ("remove", "Remove from library…", lambda: self.remove_game(e), True),
             ("uninstall", "Uninstall…", lambda: self.uninstall_game(e), True)),
        )
        if emu:
            data = emu.data_folder()
            sections = ((("emu", f"Open {emulators.short_name(emu.entry)}", lambda: self.open_emulator(e, emu),
                          emu.program.is_file()),
                         ("rom", "Show game file", lambda: self.show_game_file(emu), emu.windows or emu.rom is not None),
                         ("emudata", "Open emulator data folder", lambda: open_path(data), data is not None)),) + sections
        group, menu = Gio.SimpleActionGroup(), Gio.Menu()
        for section in sections:
            part = Gio.Menu()
            for name, label, cb, ok in section:
                action = Gio.SimpleAction.new(name, None)
                action.set_enabled(ok)
                action.connect("activate", lambda *_a, cb=cb: cb())
                group.add_action(action)
                part.append(label, f"game.{name}")
            menu.append_section(None, part)
        button = Gtk.MenuButton(icon_name="view-more-symbolic", menu_model=menu, valign=Gtk.Align.CENTER,
                                tooltip_text="More")
        button.update_property([Gtk.AccessibleProperty.LABEL], [f"More for {e.name}"])
        button.add_css_class("flat")
        button.insert_action_group("game", group)
        return button

    def open_emulator(self, e: steam.LibraryEntry, emu: emulators.ShortcutEmulator) -> None:
        """The emulator's own window, without the game: a bundle through the entry's Proton, a native build directly."""
        if emu.windows:
            # keep variables and wrappers, drop game arguments (plain options without %command% are arguments)
            opts = e.launch_options.split("%command%")[0].strip() if "%command%" in e.launch_options else ""
            self.play_game(dataclasses.replace(e, exe=emu.program, start_dir=emu.program.parent,
                                               launch_options=f"{opts} %command%" if opts else ""))
            return
        try:
            subprocess.Popen(emu.native, start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as err:
            self.error(f"Couldn't open {emulators.short_name(emu.entry)}", str(err))

    def show_game_file(self, emu: emulators.ShortcutEmulator) -> None:
        rom = emu.game_file()
        if rom is None:
            self.toast("No game file found next to the emulator")
        else:
            open_path(rom.parent)

    def play_game(self, e: steam.LibraryEntry) -> None:
        """Compile its recorded shaders first when needed, then run the game with a Proton log;
        if it crashes the log is kept and shown."""
        try:
            spec = runner.spec_for(e, self.runners)
        except RuntimeError as err:
            self.error("Can't start", str(err))
            return
        if e.appid in self.compiling:
            self.compile_dialog(e)
        elif precompile.needed(e.appid):
            self.compile_then_play(e, spec)
        else:
            self.start_game(e, spec)

    def compile_then_play(self, e: steam.LibraryEntry, spec: runner.RunSpec) -> None:
        job = self.compiling[e.appid] = _Compiling()

        def progress(frac: float) -> None:
            def ui() -> bool:
                job.frac = frac
                for bar in job.bars:
                    bar.set_fraction(frac)
                for content in job.labels:
                    content.set_label(f"Shaders {int(frac * 100)}%")
                return False
            GLib.idle_add(ui)

        def done(res) -> None:
            self.compiling.pop(e.appid, None)
            if job.dialog is not None:
                getattr(job.dialog, "force_close", job.dialog.close)()
            if isinstance(res, Exception):
                self.toast("Couldn't compile the shaders; starting anyway")
            self.start_game(e, spec)
        run_job(lambda: precompile.replay(e.appid, e.launch_options, progress, job.cancel), done)
        self.redraw_game(e)
        self.compile_dialog(e)

    def compile_dialog(self, e: steam.LibraryEntry) -> None:
        """Progress with Skip (start the game now) and In background (close this; the game starts when done)."""
        job = self.compiling[e.appid]
        bar = Gtk.ProgressBar(fraction=job.frac, show_text=True)
        job.bars.append(bar)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(Gtk.Label(label="Once after a driver update, so the game doesn't stutter while it builds them.",
                             wrap=True, xalign=0, css_classes=["dim-label"]))
        box.append(bar)
        alert = compat.AlertDialog(heading=f"Compiling shaders for {e.name}", extra_child=box)
        alert.add_response("skip", "Skip")
        alert.add_response("background", "In background")
        alert.set_default_response("background")

        def respond(_a, r: str) -> None:
            if bar in job.bars:
                job.bars.remove(bar)
            job.dialog = None
            if r == "skip":
                job.cancel.set()
        alert.connect("response", respond)
        job.dialog = alert
        alert.present(self)

    def start_game(self, e: steam.LibraryEntry, spec: runner.RunSpec) -> None:
        self.toast(f"Starting {e.name}")
        token = self.running[e.appid] = uuid.uuid4().hex
        self.redraw_game(e)

        def done(res):
            self.running.pop(e.appid, None)
            self.redraw_game(e)
            precompile.remember(e.appid)
            if isinstance(res, Exception):
                self.error(f"Couldn't start {e.name}", plain(res), details(res))
            elif not res.survived:
                self.error(f"{e.name} crashed", "\n".join(res.diagnosis.summary())
                           + f"\n\nExit code {res.exit_code}. Log saved:\n{res.log}",
                           fix=("Fix it", lambda: self.fix_game(e)))
        run_job(lambda: runner.play(spec, token=token), done, self.error)

    def redraw_game(self, e: steam.LibraryEntry) -> None:
        """Rebuild the game page if it shows this game (Play and Stop swap)."""
        if getattr(self, "current_game", None) == e.appid and self.library_stack.get_visible_child_name() == "game":
            self.show_game(e, emulators.for_shortcut(e.exe, e.launch_options))

    def show_latest_log(self, e: steam.LibraryEntry) -> None:
        """The diagnosis on top, the newest log's last lines below (raw, selectable). Parsed in the background."""
        def work():
            log = runner.latest_log(e.appid, e.start_dir)
            raw = ""
            if log:
                try:
                    with open(log, "rb") as fh:  # only the end: logs can be 80 MB
                        fh.seek(max(fh.seek(0, 2) - 200_000, 0))
                        raw = "\n".join(fh.read().decode(errors="replace").splitlines()[-400:])
                except OSError as err:
                    raw = str(err)
            return (*runner.latest_report(e), raw)

        def done(res):
            if isinstance(res, Exception):
                self.error("Couldn't read the log", plain(res), details(res))
            else:
                self.log_window(e, *res)
        self.toast("Reading the log…")
        run_job(work, done, self.error)

    def log_window(self, e: steam.LibraryEntry, text: str, folder: Path | None, raw: str) -> None:
        summary = Gtk.Label(label=text, wrap=True, xalign=0, selectable=True)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12, margin_top=12, margin_bottom=12,
                      margin_start=12, margin_end=12)
        box.append(summary)
        if raw:
            view = Gtk.TextView(editable=False, monospace=True, wrap_mode=Gtk.WrapMode.WORD_CHAR, vexpand=True)
            view.get_buffer().set_text(raw)
            view.update_property([Gtk.AccessibleProperty.LABEL], ["Log lines"])
            box.append(Gtk.Label(label="Last lines of the log", xalign=0, css_classes=["heading"]))
            box.append(Gtk.ScrolledWindow(child=view, vexpand=True, min_content_height=200, css_classes=["card"]))
        header = Adw.HeaderBar()
        copy = Gtk.Button(label="Copy")
        copy.connect("clicked", lambda *_: (self.get_clipboard().set(text + ("\n\n" + raw if raw else "")),
                                            self.toast("Copied")))
        header.pack_start(copy)
        if folder:
            opener = Gtk.Button(label="Open folder")
            opener.connect("clicked", lambda *_: open_path(folder))
            header.pack_start(opener)
        view_ = Adw.ToolbarView(content=Gtk.ScrolledWindow(child=box, hscrollbar_policy=Gtk.PolicyType.NEVER))
        view_.add_top_bar(header)
        Adw.Window(title=f"{e.name}: latest log", content=view_, default_width=760, default_height=640,
                   modal=True, transient_for=self).present()

    def test_game(self, e: steam.LibraryEntry) -> None:
        ws, secs = self.settings.test_workspace, self.settings.test_seconds

        def go():
            def done(res):
                if isinstance(res, Exception):
                    self.error("Test didn't run", plain(res), details(res))
                    return
                body = "\n".join(res.diagnosis.summary()) + (f"\n\nLog: {res.log}" if res.log else "")
                self.error(("Still running: " if res.survived else "Stopped: ") + res.line(), body)
            self.run_task(f"Testing {e.name}",
                          lambda progress: runner.run_test(runner.spec_for(e, self.runners), ws, secs, progress), done, cancellable=True)
        self.confirm(f"Test {e.name}?", f"Starts the game {runner.where(ws)} with a log, waits {secs} seconds, "
                     "stops it and reads the log.", "Start", go)

    def protontricks(self, e: steam.LibraryEntry) -> None:
        if not steam.prefix_dir(e.appid).is_dir():
            self.error("Start the game once first", "Proton creates the game's Windows folder on the first start.")
            return
        subprocess.Popen(["protontricks", "--gui", str(e.appid)], start_new_session=True,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def reset_prefix(self, e: steam.LibraryEntry) -> None:
        def go():
            steam.reset_prefix(e.appid)
            self.toast(f"Reset {e.name}'s Proton folder")
            self.refresh_library()
        self.confirm(f"Reset {e.name}'s Proton folder?",
                     "Deletes its Windows folder (settings, protontricks installs, and any saves kept there). "
                     "Proton makes a fresh one on the next start. The game itself isn't touched.",
                     "Reset", go, destructive=True)

    def toggle_launcher(self, e: steam.LibraryEntry, on: bool) -> None:
        try:
            if on:
                desktop.add(e)
                self.toast(f"{e.name} is in the app launcher")
            else:
                desktop.remove(e.appid)
                self.toast(f"Removed {e.name} from the app launcher")
        except OSError as err:
            self.error("Couldn't change the launcher entry", str(err))

    def toggle_steam_log(self, e: steam.LibraryEntry, on: bool) -> None:
        try:
            opts = runner.with_steam_logging(e.launch_options, e.appid, on)
        except RuntimeError as err:
            self.error("Can't log Steam launches", str(err))
            self.refresh_library()
            return
        library.update(e, launch_options=opts)
        self.toast(f"Steam launches of {e.name} are logged now. Play it, then open “Latest log”."
                   if on else f"Stopped logging {e.name}")
        self.refresh_library()

    def tip_card(self, e: steam.LibraryEntry, title: str, text: str) -> Gtk.Widget:
        """A closable recommendation on the game page. Closing it is for good; the text stays in Settings."""
        card = Gtk.Box(spacing=14, css_classes=["tip-card"])
        card.append(Gtk.Image(icon_name="starred-symbolic", pixel_size=24, valign=Gtk.Align.START,
                              css_classes=["tip-icon"]))
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6, hexpand=True)
        body.append(Gtk.Label(label=title, xalign=0, css_classes=["tip-title"]))
        body.append(Gtk.Label(label=text, xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR,
                              css_classes=["tip-text"]))
        turn_on = Gtk.Button(label="Turn it on", halign=Gtk.Align.START, margin_top=4,
                             css_classes=["suggested-action", "pill"])
        body.append(turn_on)
        card.append(body)
        close = Gtk.Button(icon_name="window-close-symbolic", valign=Gtk.Align.START, tooltip_text="Don't show again",
                           css_classes=["flat", "circular"])
        close.update_property([Gtk.AccessibleProperty.LABEL], ["Close this tip for good"])
        card.append(close)

        def dismiss(*_):
            library.dismiss_tips(e.appid)
            card.set_visible(False)
        close.connect("clicked", dismiss)
        turn_on.connect("clicked", lambda *_: (dismiss(), self.toggle_vram(e, True)))
        return card

    def texture_cap_rows(self, e: steam.LibraryEntry, row: Adw.ExpanderRow, vram_mb: int | None) -> None:
        """The texture memory limit: a switch with a slider under it, marked at the value suggested for this card.
        Saved a moment after the slider stops, so dragging doesn't rebuild the page."""
        suggested = analyze.suggested_texture_cap(vram_mb)
        current = runner.texture_cap(e.launch_options)
        card = f"your {vram_mb / 1024:.0f} GB card" if vram_mb else "an 8 GB card"
        top = max(suggested + 1000, ((vram_mb or 8192) - 1500) // 250 * 250)
        scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 1000, top, 250)
        scale.set_value(current or suggested)
        scale.set_hexpand(True)
        scale.set_draw_value(False)
        scale.add_mark(suggested, Gtk.PositionType.BOTTOM, "Suggested")
        scale.update_property([Gtk.AccessibleProperty.LABEL], ["Texture memory limit in megabytes"])
        value = Gtk.Label(width_chars=8, xalign=1, css_classes=["numeric", "heading"])
        slider = Adw.ActionRow(title=f"Suggested for {card}: {suggested} MB",
                               subtitle="Lower uses less video memory; textures far away may look a bit softer")
        body = Gtk.Box(spacing=12, margin_top=6, margin_bottom=6, margin_start=12, margin_end=12)
        body.append(scale)
        body.append(value)
        row.add_row(slider)
        row.add_row(Gtk.ListBoxRow(child=body, activatable=False))
        row.set_enable_expansion(current is not None)
        row.set_expanded(current is not None)
        row.set_visible(True)
        state = {"entry": e, "timer": 0}

        def save() -> bool:
            state["timer"] = 0
            mb = int(scale.get_value()) if row.get_enable_expansion() else None
            new = runner.with_texture_cap(state["entry"].launch_options, mb)
            if new != state["entry"].launch_options:
                state["entry"] = library.update(state["entry"], launch_options=new)
                self.toast(f"Textures limited to {mb} MB from the next start" if mb
                           else "Texture memory isn't limited any more")
            return False

        def later(*_a) -> None:
            value.set_label(f"{int(scale.get_value())} MB")
            if state["timer"]:
                GLib.source_remove(state["timer"])
            state["timer"] = GLib.timeout_add(700, save)
        scale.connect("value-changed", lambda s: s.set_value(round(s.get_value() / 250) * 250) or later())
        row.connect("notify::enable-expansion", later)
        value.set_label(f"{int(scale.get_value())} MB")

    def toggle_vram(self, e: steam.LibraryEntry, on: bool) -> None:
        try:
            opts = runner.with_vram_saving(e.launch_options, on)
        except RuntimeError as err:
            self.error("Can't change this setting", str(err))
            self.refresh_library()
            return
        library.update(e, launch_options=opts)
        self.toast(f"{e.name} saves video memory now" if on else f"{e.name} no longer saves video memory")
        self.refresh_library()

    def toggle_dx11(self, e: steam.LibraryEntry, on: bool) -> None:
        try:
            opts = runner.with_game_arg(e.launch_options, "-dx11", on)
        except RuntimeError as err:
            self.error("Can't change DX11 mode", str(err))
            self.refresh_library()
            return
        library.update(e, launch_options=opts)
        self.toast(f"{e.name} starts in DX11 mode now" if on else f"{e.name} starts in its default mode")
        self.refresh_library()

    def fix_game(self, e: steam.LibraryEntry) -> None:
        ws, secs = self.settings.test_workspace, self.settings.test_seconds

        def go():
            def done(rep):
                if isinstance(rep, Exception):
                    self.error("Fix it stopped", plain(rep), details(rep))
                    return
                self.error(f"{e.name}: fixed" if rep.fixed else f"{e.name}: no fix found", "\n".join(rep.lines()))
                self.refresh_library()
            self.run_task(f"Fixing {e.name}", lambda progress: doctor.fix_it(e, ws, secs, progress), done)
        self.confirm(f"Find a fix for {e.name}?",
                     f"Starts the game {runner.where(ws)} for {secs} seconds at a time: as it is, then with the fixes "
                     "its log points to (protontricks components, WineD3D), then other Proton versions, a fresh "
                     "Proton folder and the system's Wine. The first that works is kept. "
                     "Takes a few minutes; protontricks windows may open.", "Start", go)

    def change_runner(self, e: steam.LibraryEntry, tool: steam.Proton) -> None:
        from ..apply import switch_runner

        def go() -> None:
            switch_runner(e, tool)
            self.toast(f"{e.name} now runs with {tool.display}")
            self.refresh_library()
        if tool.internal == runners.WINE:
            self.confirm(f"Run {e.name} with {tool.display}?", "Plain Wine uses its own Windows folder, separate "
                         "from Proton's (saves there don't carry over).", "Change", go)
            self.refresh_library()  # the picker shows the saved choice until confirmed
        else:
            go()

    def uninstall_game(self, e: steam.LibraryEntry) -> None:
        """Run the game's uninstaller or move its folder to the Trash, then remove it from Steam."""
        plan = uninstall.make_plan(e, Path(self.settings.games_dir).expanduser(), library.entries())
        prefix_check = Gtk.CheckButton(label="Also move its Proton folder to the Trash (it may hold saves)",
                                       sensitive=plan.prefix is not None)
        body = Gtk.Label(label=plan.describe(False), wrap=True, xalign=0)
        prefix_check.connect("toggled", lambda c: body.set_label(plan.describe(c.get_active())))
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.append(body)
        box.append(prefix_check)
        note = Gtk.Label(label="Files go to the Trash, so you can restore them."
                         + (" Steam restarts for a moment." if e.steam_appid is not None else ""),
                         wrap=True, xalign=0)
        note.add_css_class("dim-label")
        box.append(note)
        alert = compat.AlertDialog(heading=f"Uninstall {e.name}?", extra_child=box)
        alert.add_response("cancel", "Cancel")
        alert.add_response("go", "Uninstall")
        alert.set_response_appearance("go", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        tool = next((t for t in self.protons if t.internal == e.tool), None) or steam.default_proton(self.protons)

        def respond(_a, r):
            if r != "go":
                return
            remove_prefix = prefix_check.get_active()

            def done(res):
                if isinstance(res, Exception):
                    self.error(f"Couldn't uninstall {e.name}", plain(res), details(res))
                    return
                self.drop_game(e, f"Uninstalled {e.name}. " + " ".join(res))
            self.run_task(f"Uninstalling {e.name}",
                          lambda progress: uninstall.execute(plan, tool, remove_prefix, progress), done)
        alert.connect("response", respond)
        alert.present(self)

    def drop_game(self, e: steam.LibraryEntry, done_text: str) -> None:
        """Take the game out of the list, and out of Steam too when it has an entry there."""
        library.remove(e.appid)
        if e.steam_appid is None:
            self.toast(done_text)
            self.refresh_library()
        else:
            self.run_steam_task(f"Removing {e.name} from Steam",
                                lambda: steam.remove_shortcut(self.user, e.steam_appid), done_text)

    def remove_game(self, e: steam.LibraryEntry) -> None:
        self.confirm(f"Remove {e.name} from the library?",
                     "Only its entry goes (and its Steam entry, which makes Steam restart for a moment). "
                     "The game files, prefix and saves stay.", "Remove",
                     lambda: self.drop_game(e, f"Removed {e.name}"), destructive=True)

    def toggle_in_steam(self, e: steam.LibraryEntry, on: bool) -> None:
        library.update(e, in_steam=on)
        self.toast(f"{e.name} will be {'added to' if on else 'removed from'} Steam at the next sync")
        self.refresh_library()

    def sync_now(self, waiting: list[steam.LibraryEntry]) -> None:
        """Write every game that is out of date into Steam, with one Steam restart."""
        def go() -> None:
            def done(res):
                if isinstance(res, Exception):
                    self.error("Couldn't sync to Steam", plain(res), details(res))
                else:
                    bad = [r for r in res[0] if isinstance(r, Exception)]
                    self.toast(f"Synced {len(res[0]) - len(bad)} game(s) to Steam" if not bad
                               else f"Sync stopped for {len(bad)} game(s): {bad[0]}")
                self.refresh_library()
            s = self.settings
            self.run_task("Syncing to Steam", lambda progress: apply.sync_to_steam(
                waiting, progress, s.keep_backups, s.reopen_steam), done, steam_note=True)
        self.confirm("Sync to Steam?", f"{len(waiting)} game(s) get a Steam entry that starts them through Proton "
                     "Porter, with their cover and collection. Steam closes for a moment and reopens. "
                     "Prefixes and saves aren't touched.", "Sync", go)
