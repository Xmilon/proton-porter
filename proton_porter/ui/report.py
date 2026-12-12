"""“Report a problem”: a small form that opens a pre-filled GitHub issue in the default browser."""

from __future__ import annotations

from typing import TYPE_CHECKING

from gi.repository import Adw, Gtk, Pango

from .. import compat, report
from .jobs import run_job
from .widgets import open_web

if TYPE_CHECKING:
    from .window import Window


def present(win: Window, title: str = "", what: str = "", proton: str = "") -> None:
    """The form. `proton` is the open game's Proton version, added to the details when there is one."""
    alert = compat.AlertDialog(heading="Report a problem",
                               body="This opens a new issue on GitHub in your browser, ready to edit. "
                                    "Nothing is sent from here.")
    alert.add_response("cancel", "Cancel")
    alert.add_response("open", "Open on GitHub")
    alert.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
    alert.set_default_response("open")
    alert.set_close_response("cancel")

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    summary = Gtk.Entry(placeholder_text="Short summary", text=title, activates_default=True)
    summary.update_property([Gtk.AccessibleProperty.LABEL], ["Title"])
    box.append(summary)
    box.append(Gtk.Label(label="What happened?", xalign=0, css_classes=["dim-label"]))
    text = Gtk.TextView(wrap_mode=Gtk.WrapMode.WORD_CHAR, top_margin=8, bottom_margin=8, left_margin=8, right_margin=8,
                        accepts_tab=False)
    text.update_property([Gtk.AccessibleProperty.LABEL], ["What happened?"])
    text.get_buffer().set_text(what)
    box.append(Gtk.ScrolledWindow(child=text, min_content_height=110, max_content_height=180, propagate_natural_height=True,
                                  hscrollbar_policy=Gtk.PolicyType.NEVER, css_classes=["card"]))
    include = Gtk.CheckButton(label="Include system details", active=True)
    box.append(include)
    shown = Gtk.Label(label="Looking up…", xalign=0, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, selectable=True,
                      css_classes=["caption", "dim-label", "monospace"])
    box.append(shown)
    include.connect("toggled", lambda c: shown.set_visible(c.get_active()))
    alert.set_extra_child(box)

    rows: list[tuple[str, str]] = []

    def loaded(result) -> None:
        if isinstance(result, Exception):
            result = [("Proton Porter", report.__version__)]
        rows[:] = result
        shown.set_label("\n".join(f"{k}: {v}" for k, v in rows))  # exactly what goes in the issue
    run_job(lambda: report.system_details(proton), loaded)

    def sync(*_) -> None:
        alert.set_response_enabled("open", bool(summary.get_text().strip()))
    summary.connect("changed", sync)
    sync()

    def respond(_a, r: str) -> None:
        if r != "open":
            return
        buf = text.get_buffer()
        body = buf.get_text(buf.get_start_iter(), buf.get_end_iter(), False)
        open_web(report.issue_url(summary.get_text(), body, rows if include.get_active() else None), win)
    alert.connect("response", respond)
    alert.present(win)
