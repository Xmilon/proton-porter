"""Shared GTK helpers: markup escaping, icons, links, maker button, debug snapshot."""

from __future__ import annotations

import shutil
from importlib import resources
from pathlib import Path

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from ..apply import data_dir
from ..config import MAKER, MAKER_URL

APP_ID = "io.github.xmilon.ProtonPorter"
SAVE_PLACES = ["Documents/My Games", "Documents", "Saved Games", "AppData/Local", "AppData/LocalLow", "AppData/Roaming"]


def esc(text: str) -> str:
    return GLib.markup_escape_text(str(text))


def asset_bytes(name: str) -> bytes:
    return resources.files("proton_porter").joinpath("assets", name).read_bytes()


def maker_texture() -> Gdk.Texture | None:
    try:
        return Gdk.Texture.new_from_bytes(GLib.Bytes.new(asset_bytes("maker-avatar.jpg")))
    except (GLib.Error, OSError, FileNotFoundError):
        return None


def install_app_icon() -> None:
    """Make the app icon findable even when running from the source tree or the .pyz."""
    theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if not theme.has_icon("applications-games-symbolic"):
        Gtk.Settings.get_default().set_property("gtk-icon-theme-name", "Adwaita")
        theme = Gtk.IconTheme.get_for_display(Gdk.Display.get_default())
    if not theme.has_icon(APP_ID):
        folder = data_dir() / "icon"
        folder.mkdir(exist_ok=True)
        (folder / f"{APP_ID}.svg").write_bytes(asset_bytes("app-icon.svg"))
        theme.add_search_path(str(folder))


def load_css() -> None:
    """The app's style sheet (assets/style.css): cover cards, badges, the game page hero."""
    provider = Gtk.CssProvider()
    provider.load_from_string(asset_bytes("style.css").decode())
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


THEMES = [("system", "System"), ("light", "Light"), ("dark", "Dark"), ("midnight", "Midnight")]
_midnight: Gtk.CssProvider | None = None


def apply_theme(name: str) -> None:
    """System follows the desktop; Light and Dark force a scheme; Midnight is Dark on pure black (assets/midnight.css,
    loaded only while chosen). Takes effect at once, in every open window."""
    global _midnight
    scheme = {"light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK,
              "midnight": Adw.ColorScheme.FORCE_DARK}.get(name, Adw.ColorScheme.DEFAULT)
    Adw.StyleManager.get_default().set_color_scheme(scheme)
    display = Gdk.Display.get_default()
    if name == "midnight" and _midnight is None:
        _midnight = Gtk.CssProvider()
        _midnight.load_from_string(asset_bytes("midnight.css").decode())
        Gtk.StyleContext.add_provider_for_display(display, _midnight, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
    elif name != "midnight" and _midnight is not None:
        Gtk.StyleContext.remove_provider_for_display(display, _midnight)
        _midnight = None
    for win in Gtk.Window.list_toplevels():
        (win.add_css_class if name == "midnight" else win.remove_css_class)("theme-midnight")


def open_uri(uri: str) -> None:
    Gio.AppInfo.launch_default_for_uri(uri, None)


def open_web(uri: str, parent: Gtk.Window | None = None) -> None:
    """Open a link in the default browser: Gtk.UriLauncher (GTK 4.10+, goes through the portal), else Gio."""
    if hasattr(Gtk, "UriLauncher"):
        def done(launcher, res):
            try:
                launcher.launch_finish(res)
            except GLib.Error:
                open_uri(uri)  # no portal or no handler: let Gio try
        Gtk.UriLauncher.new(uri).launch(parent, None, done)
    else:
        open_uri(uri)


def open_path(path: Path) -> None:
    open_uri(Gio.File.new_for_path(str(path)).get_uri())


def tool_installed(name: str) -> bool:
    return shutil.which(name) is not None


def maker_button() -> Gtk.Widget:
    """“Made by Xmilon” with the GitHub avatar, linking to the profile."""
    box = Gtk.Box(spacing=8)
    avatar = Adw.Avatar(size=28, text=MAKER, show_initials=True)
    tex = maker_texture()
    if tex:
        avatar.set_custom_image(tex)
    box.append(avatar)
    label = Gtk.Label(label=f"Made by {MAKER}")
    label.add_css_class("dim-label")
    box.append(label)
    btn = Gtk.Button(child=box, halign=Gtk.Align.CENTER, tooltip_text=MAKER_URL)
    btn.add_css_class("flat")
    btn.connect("clicked", lambda *_: open_uri(MAKER_URL))
    return btn


def guide_markup(text: str) -> str:
    """The guide's small Markdown subset (# headings, - bullets, **bold**, `code`) as Pango markup."""
    import re
    out = []
    for line in text.splitlines():
        line = esc(line)
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        line = re.sub(r"`(.+?)`", r"<tt>\1</tt>", line)
        if line.startswith("# "):
            out.append(f"\n<span size='large'><b>{line[2:]}</b></span>")
        elif line.startswith("- "):
            out.append(f"  •  {line[2:]}")
        else:
            out.append(line)
    return "\n".join(out).strip()


def render_png(widget: Gtk.Widget, path: str) -> bool:
    """Debug aid (PROTON_PORTER_SNAPSHOT=file.png): draw the window to a PNG."""
    w, h = widget.get_width(), widget.get_height()
    snap = Gtk.Snapshot()
    Gtk.WidgetPaintable(widget=widget).snapshot(snap, w, h)
    node = snap.to_node()
    if node is not None:
        widget.get_native().get_renderer().render_texture(node, None).save_to_png(path)
    return False
