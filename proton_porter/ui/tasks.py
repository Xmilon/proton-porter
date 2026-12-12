"""Background jobs behind the progress page, and app updates."""

from __future__ import annotations

import logging
import threading
import traceback

from gi.repository import GLib, Gtk

from .. import __version__, compat, library, steam, update
from ..apply import Job, apply_many
from .jobs import Cancelled, details, plain, run_job
from .widgets import esc

log = logging.getLogger("proton_porter")


class TasksMixin:
    def check_update(self, manual: bool) -> None:
        """Ask GitHub's main branch for a newer version; on yes, download and install it."""
        def done(newer):
            if isinstance(newer, Exception):
                manual and self.error("Couldn't check for updates", plain(newer), details(newer))
            elif newer:
                self.confirm(f"Version {newer} is available", f"You have {__version__}. Download it from GitHub "
                             "and install it now? Restart Proton Porter afterwards.", "Update", self.do_update)
            elif manual:
                self.toast(f"Proton Porter {__version__} is up to date")
        run_job(update.check, done, self.error)

    def do_update(self) -> None:
        def done(res):
            if isinstance(res, Exception):
                self.error("Update failed", plain(res), details(res))
            elif res:
                self.error(f"Updated to {res}", "Close and reopen Proton Porter to use it.")
            else:
                self.toast("Already up to date")
        self.run_task("Updating Proton Porter", lambda progress: update.update(progress), done)

    def run_task(self, label: str, fn, done, cancellable: bool = False, steam_note: bool = False) -> None:
        """Run fn(progress) off the UI thread behind the progress page; done(result or Exception) runs after.

        cancellable: show Cancel; the next progress call then raises Cancelled. Only for work that cleans up
        after itself when interrupted (a test run kills the game, an extraction deletes its folder)."""
        self.root.set_visible_child_name("working")
        self.work_label.set_label(label)
        self.work_note.set_visible(steam_note)
        self.work_bar.set_fraction(0)
        cancel = threading.Event()
        self.work_cancel.set_visible(cancellable)
        self.work_cancel.set_sensitive(True)
        self.work_cancel_event = cancel

        def progress(msg, frac):
            if cancel.is_set():
                raise Cancelled()

            def ui():
                self.work_label.set_label(msg)
                if frac is None:
                    self.work_bar.pulse()
                else:
                    self.work_bar.set_fraction(frac)
                return False
            GLib.idle_add(ui)

        def finish(res):
            self.root.set_visible_child_name("main")
            self.work_cancel.set_visible(False)
            if isinstance(res, Cancelled):
                self.toast(f"Cancelled: {label}")
                return
            done(res)
        run_job(lambda: fn(progress), finish, self.error)

    def run_steam_task(self, label: str, task, done_text: str) -> None:
        """Run something that edits Steam's files, with Steam closed and a backup first."""
        if steam.game_running():
            self.error("A game is running", "Close it first: Steam has to restart.")
            return
        self.root.set_visible_child_name("working")
        self.work_label.set_label(label)
        self.work_note.set_visible(True)

        def work():
            was = steam.steam_running()
            error, trace = None, ""
            try:
                if was:
                    steam.close_steam()
                steam.backup(self.user, GLib.DateTime.new_now_local().format("%Y%m%d-%H%M%S"))
                task()
            except Exception as err:  # noqa: BLE001
                log.exception("Steam task failed")
                error, trace = "".join(traceback.format_exception_only(err)).strip(), details(err)
            finally:
                if was and self.settings.reopen_steam:
                    try:
                        steam.open_steam()
                    except Exception as err:  # noqa: BLE001
                        log.exception("Couldn't reopen Steam")
                        msg = "Couldn't reopen Steam: " + "".join(traceback.format_exception_only(err)).strip()
                        error = f"{error}\n{msg}" if error else msg
                        trace += details(err)
            return error, trace

        def ui(res):
            error, trace = res if isinstance(res, tuple) else (plain(res), details(res))
            self.root.set_visible_child_name("main")
            if error:
                self.error("That didn't work", error, trace)
            else:
                self.toast(done_text)
            self.refresh_library()
        run_job(work, ui, self.error)

    # ------------------------------------------------------------ running

    def working_page(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18, valign=Gtk.Align.CENTER,
                      margin_start=48, margin_end=48)
        spinner = compat.Spinner(width_request=48, height_request=48, halign=Gtk.Align.CENTER)
        self.work_label = Gtk.Label(label="Working…", wrap=True, justify=Gtk.Justification.CENTER)
        self.work_label.add_css_class("title-3")
        self.work_bar = Gtk.ProgressBar()
        note = self.work_note = Gtk.Label(label="Steam closes for a moment and reopens by itself.", wrap=True,
                                          visible=False)
        note.add_css_class("dim-label")
        self.work_cancel = Gtk.Button(label="Cancel", halign=Gtk.Align.CENTER, visible=False)
        self.work_cancel.add_css_class("pill")
        self.work_cancel.connect("clicked", lambda b: (self.work_cancel_event.set(), b.set_sensitive(False),
                                                       self.work_label.set_label("Stopping…")))
        for w in (spinner, self.work_label, self.work_bar, note, self.work_cancel):
            box.append(w)
        return box

    def run_jobs(self, jobs: list[Job], notes: list[str] | None = None) -> None:
        """notes: extra lines for the done page (e.g. what was copied before the jobs)."""
        wants = any(j.choices.in_steam for j in jobs) and library.steam_ready()

        def start():
            self.root.set_visible_child_name("working")
            self.work_note.set_visible(wants)
            self.work_bar.set_fraction(0)

            def progress(msg, frac):
                def ui():
                    self.work_label.set_label(msg)
                    if frac is None:
                        self.work_bar.pulse()
                    else:
                        self.work_bar.set_fraction(frac)
                GLib.idle_add(ui)

            def done(results):
                self.finished(jobs, [results] * len(jobs) if isinstance(results, Exception) else results, notes or [])
            run_job(lambda: apply_many(jobs, progress, self.settings.keep_backups, self.settings.reopen_steam),
                    done, self.error)

        if wants and steam.steam_running():
            n = len(jobs)
            self.confirm("Steam will close for a moment",
                         f"Steam only reads its game list at start, so it closes while "
                         f"{n} game{'s are' if n > 1 else ' is'} added to its library"
                         + (" and reopens by itself." if self.settings.reopen_steam else "."),
                         "Continue", start)
        else:
            start()

    def finished(self, jobs: list[Job], results, notes: tuple[str, ...] | list[str] = ()) -> None:
        ok = [r for r in results if not isinstance(r, Exception)]
        failed = [(j, r) for j, r in zip(jobs, results) if isinstance(r, Exception)]
        lines = []
        for r in ok:
            line = f"✓ {r.name}"
            if r.moved_to:
                line += f": moved to {r.moved_to.parent}"
            if r.saves_copied:
                line += f", {len(r.saves_copied)} save folder(s) copied"
            lines.append(line)
            lines += [f"    {n}" for n in r.notes]
        lines += [f"    {n}" for n in notes]
        for j, err in failed:
            lines.append(f"✗ {j.choices.name}: {err}")
        self.done_page.set_title(f"{len(ok)} game{'s' if len(ok) != 1 else ''} added" if ok
                                 else "Nothing was added")
        self.done_page.set_icon_name("dialog-warning-symbolic" if failed else "object-select-symbolic")
        collection = jobs[0].choices.collection.strip() if jobs else ""
        if ok and collection and any(r.entry and r.entry.synced for r in ok):
            lines.append(f"\nIn the “{collection}” collection in Steam.")
        if failed:
            lines.append("\nSteam's files were backed up first (Settings › Backups).")
        self.done_page.set_description(esc("\n".join(lines)))
        back = Gtk.Button(label="Done", halign=Gtk.Align.CENTER)
        back.add_css_class("pill")
        back.add_css_class("suggested-action")

        def go_back(*_):
            self.add_stack.set_visible_child_name("welcome")
            self.root.set_visible_child_name("main")
        back.connect("clicked", go_back)
        self.done_page.set_child(back)
        self.root.set_visible_child_name("done")
