"""Automatic upkeep: the library looks after itself.

Whenever songs appear in the library or change size (an import, a download, a file copied in by hand), and
once they've stopped changing, the app makes their phone copies, copies the covers into them, measures volume
levelling and exports the playlists, as a quiet job you can cancel. It also runs once after the start. It
replaces the old Upkeep page with its watch-folder switch and pipeline checkboxes (the steps are a setting now).

Also here: adding music (dropped on the window, or "Add music…"), imported at once with Undo, or after a review.
"""

import time
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QDialog, QFileDialog, QMenu

from ..core import convert, pipeline, undo
from ..core.jobs import EXCLUSIVE
from ..core.util import AUDIO_EXTS, SETTINGS, converts_to_opus, plural

NAME = "Keeping things up to date"
STEPS = ["convert", "art", "loudness", "playlists"]     # "sync" (the phone without the app) when chosen


def _snapshot(lib):
    """The library's audio files with their sizes: when this changes, something new may need doing."""
    if not lib.is_dir():
        return None
    return frozenset((p.as_posix(), p.stat().st_size) for p in lib.rglob("*")
                     if p.suffix.lower() in AUDIO_EXTS and p.is_file() and "/.import-tmp-" not in p.as_posix())


class Upkeep(QObject):
    statusChanged = Signal(str)

    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.status = "Off"
        self._snap, self._stable, self._due = None, 0, True    # due: look once after the start
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.apply_settings()

    # --- settings

    @property
    def on(self):
        return bool(SETTINGS["auto_upkeep"])

    def apply_settings(self):
        self.timer.setInterval(max(5, SETTINGS["watch_interval"]) * 1000)
        if self.on:
            self.timer.start()
            self._say("Watching the library")
            QTimer.singleShot(3000, self._tick)
        else:
            self.timer.stop()
            self._say("Off: run it from Home when you like")

    def _say(self, text):
        self.status = text
        self.statusChanged.emit(text)

    @staticmethod
    def steps():
        chosen = [s for s in SETTINGS["pipeline_steps"] if s in dict(pipeline.STEPS)]
        return chosen or STEPS

    # --- watching

    def _tick(self):
        if not self.on or self.win.jobs.busy or EXCLUSIVE.locked():
            return                  # a job here or from a device runs: look again later
        lib = SETTINGS.library
        self.win.bg.run(lambda: _snapshot(lib), self._compare)

    def _compare(self, snap):
        if isinstance(snap, Exception) or snap is None:
            return
        if snap != self._snap:
            first = self._snap is None
            self._snap, self._stable = snap, 0
            if not first:
                self._due = True
                self._say("New or changed songs: waiting until they've finished copying…")
                return
        self._stable += 1
        if self._due and self._stable >= 1:
            self._due = False
            self.check()

    def check(self, manual=False):
        """See what needs doing, and do it (manual: from the Home button; runs every chosen step)."""
        lib, opus = SETTINGS.library, SETTINGS.opus
        tracks = list(self.win.store.tracks) if self.win.store.loaded_once else []

        def work():
            pending = convert.status(lib, opus)["pending"] if lib.is_dir() else []
            unlevelled = [t for t in tracks if converts_to_opus(t.path) and t.rg_gain is None and t.r128 is None
                          and not t.error]
            return len(pending), len(unlevelled)

        def found(res):
            if isinstance(res, Exception):
                self._say(f"Couldn't look at the library: {res}")
                return
            pending, unlevelled = res
            if manual or pending or unlevelled:
                self.run(pending, unlevelled, manual)
            else:
                self._say(f"Up to date · checked {time.strftime('%H:%M')}")

        self.win.bg.run(work, found)

    def run(self, pending=0, unlevelled=0, manual=False):
        if self.win.jobs.busy:
            if manual:
                self.win.undoer.say(f"Waiting for “{self.win.jobs.name}” to finish first")
            self._due = True
            return
        steps = self.steps() if manual else [s for s in self.steps() if s != "sync" or SETTINGS["watch_sync"]]
        self._say("Working…")

        def done(_):
            self._snap = None           # what upkeep itself wrote doesn't count as a change
            self.win.store.reload()
            did = []
            if pending:
                did.append(f"made {plural(pending, 'phone copy', 'phone copies')}")
            if unlevelled and "loudness" in steps:
                did.append(f"levelled the volume of {plural(unlevelled, 'song')}")
            text = ("Up to date: " + " and ".join(did)) if did else "Everything was up to date already"
            self._say(f"Up to date · {time.strftime('%H:%M')}")
            if did or manual:
                self.win.undoer.say(text)

        self.win.jobs.start(NAME, pipeline.run, SETTINGS, steps, on_done=done)


# ------------------------------------------------------------------------------------------ adding music

class MusicAdder(QObject):
    """Music dropped on the window or picked with "Add music…": into the library at once (with Undo), or after
    a review (the new_music setting)."""

    def __init__(self, win):
        super().__init__(win)
        self.win = win

    def menu(self, anchor):
        """'Add music…': files or a folder."""
        m = QMenu(anchor)
        m.addAction("Songs…", self.pick_files)
        m.addAction("A folder or drive…", self.pick_folder)
        m.exec(anchor.mapToGlobal(anchor.rect().bottomLeft()))

    def pick_files(self):
        exts = " ".join(f"*{e}" for e in sorted(AUDIO_EXTS))
        files, _ = QFileDialog.getOpenFileNames(self.win, "Add songs", str(Path.home()), f"Music ({exts})")
        if files:
            self.add([Path(f) for f in files])

    def pick_folder(self):
        folder = QFileDialog.getExistingDirectory(self.win, "Add a folder or drive", SETTINGS["import_source"] or
                                                  str(Path.home()))
        if folder:
            SETTINGS["import_source"] = folder
            SETTINGS.save()
            self.add([Path(folder)])

    def add(self, paths):
        from ..core import importer, library
        lib = SETTINGS.library.resolve()
        paths = [p for p in paths if p.exists()]
        inside = [p for p in paths if p.resolve() == lib or p.resolve().is_relative_to(lib)
                  or lib.is_relative_to(p.resolve())]
        if inside:
            self.win.undoer.say("That's in your library already")
            paths = [p for p in paths if p not in inside]
        if not paths:
            return
        if self.win.jobs.busy:
            self.win.undoer.say(f"Waiting for “{self.win.jobs.name}” to finish: add the music again then")
            return
        store = self.win.store
        check = SETTINGS["import_check_fakes"]

        def job(ctx):
            source = []
            for p in paths:
                if p.is_dir():
                    source += importer.scan(ctx, p)
                elif p.suffix.lower() in AUDIO_EXTS:
                    from ..core.tags import read_track
                    source.append(read_track(p))
            lib_tracks = store.tracks if store.loaded_once else library.scan(SETTINGS.library, ctx)
            return importer.plan(ctx, source, lib_tracks, check_fakes=check)

        self.win.jobs.start("Looking at the new music", job, on_done=self._planned)

    def _planned(self, candidates):
        if not candidates:
            self.win.undoer.say("No music found there")
            return
        if not any(c.tick for c in candidates):
            self.win.undoer.say("You have all of it already")
            return
        if SETTINGS["new_music"] == "ask":
            from .pages.importer import ReviewDialog
            dlg = ReviewDialog(self.win, candidates)
            if dlg.exec() != QDialog.Accepted:
                return
            dlg.apply_ticks()
        self._import(candidates)

    def _import(self, candidates):
        from ..core import importer
        from .widgets import trash_file
        chosen = [c for c in candidates if c.tick]

        def done(res):
            self.win.store.reload()
            added = [c for c in chosen if getattr(c, "dest", None) and c.action != "upgrade"]
            upgraded = [c for c in chosen if getattr(c, "dest", None) and c.action == "upgrade"]
            parts = []
            if added:
                parts.append(f"added {plural(len(added), 'song')}")
            if upgraded:
                parts.append(f"replaced {plural(len(upgraded), 'song')} with a better copy")
            if not parts:
                self.win.undoer.say("Nothing was added: see Activity for why")
                return
            title = " and ".join(parts)
            title = title[0].upper() + title[1:]
            items = [{"path": str(c.dest)} for c in added] + \
                    [{"path": str(c.dest), "old": str(c.target.path)} for c in upgraded]
            self.win.changed(undo.log().add("added", title, items), title)

        self.win.jobs.start("Adding music", importer.apply, chosen, SETTINGS, trash_file, on_done=done)
