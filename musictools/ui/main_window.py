"""Main window: sidebar navigation, shared library store, the job indicator and the folder watcher."""

import threading
import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QHBoxLayout, QMainWindow, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ..core import library, pipeline
from ..core.jobs import EXCLUSIVE
from ..core.tags import read_track
from ..core.util import APP_NAME, AUDIO_EXTS, SETTINGS, plural
from . import icons, theme
from .frame import ActivityBar, CommandPalette, Sidebar
from .widgets import JobManager, PageHeader


class Background(QObject):
    """Run fn() on a thread and deliver the result to callback on the UI thread."""
    _done = Signal(object, object)

    def __init__(self):
        super().__init__()
        self._done.connect(lambda cb, res: cb(res), Qt.QueuedConnection)

    def run(self, fn, callback=None):
        def worker():
            try:
                res = fn()
            except Exception as e:
                res = e
            if callback:
                try:
                    self._done.emit(callback, res)
                except RuntimeError:    # the page (or the whole window) closed while this ran
                    pass
        threading.Thread(target=worker, daemon=True).start()


class LibraryStore(QObject):
    """Tracks of the library folder, read once and shared by the tag, health, art and playlist pages."""
    changed = Signal()
    updated = Signal(list)
    loadingChanged = Signal(bool)

    def __init__(self, bg):
        super().__init__()
        self.bg = bg
        self.tracks = []
        self.loading = False
        self.loaded_once = False

    def reload(self):
        if self.loading:
            return
        self.loading = True
        self.loadingChanged.emit(True)
        self.bg.run(lambda: library.scan(SETTINGS.library, None, AUDIO_EXTS), self._loaded)

    def _loaded(self, tracks):
        self.loading = False
        self.loaded_once = True
        self.tracks = tracks if isinstance(tracks, list) else []
        self.loadingChanged.emit(False)
        self.changed.emit()

    def reread(self, paths):
        """Refresh specific tracks after their tags changed (cheap, keeps selection)."""
        paths = set(paths)
        for t in self.tracks:
            if t.path in paths and t.path.exists():
                t.__dict__.update(read_track(t.path).__dict__)
        self.updated.emit(list(paths))


class Page(QWidget):
    title = ""
    subtitle = ""
    icon = "dashboard"
    scroll = True
    # Pages that change the library are read-only on a computer that follows another PC; this says why
    follower_note = None

    def __init__(self, win, embedded=False):
        """embedded: shown inside another page, so no header, margins or scroll area of its own."""
        super().__init__()
        self.win, self.jobs, self.store, self.bg = win, win.jobs, win.store, win.bg
        self.locked = []
        self.setFocusPolicy(Qt.ClickFocus)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        content = QWidget()
        content.setObjectName("content")
        self.body = QVBoxLayout(content)
        self.body.setContentsMargins(*((0, 0, 0, 0) if embedded else (34, 28, 34, 28)))
        self.body.setSpacing(16)
        if not embedded:
            self.body.addWidget(PageHeader(self.title, self.subtitle))
        if self.scroll and not embedded:
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setWidget(content)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            outer.addWidget(area)
        else:
            outer.addWidget(content)
        self.jobs.busyChanged.connect(self._busy)

    def add(self, w, stretch=0):
        if isinstance(w, QWidget):
            self.body.addWidget(w, stretch)
        else:
            self.body.addLayout(w, stretch)
        return w

    def lock(self, *widgets):
        """Disable these while any job runs."""
        self.locked.extend(widgets)
        return widgets[0] if len(widgets) == 1 else widgets

    def _busy(self, busy):
        for w in self.locked:
            w.setEnabled(not busy)

    def on_show(self):
        pass

    def set_follower(self, on, main_name):
        """Called when this computer becomes (or stops being) a follower. Default: read-only with a note."""
        if not self.follower_note:
            return
        if not hasattr(self, "_banner"):
            from .widgets import label
            self._banner = label("", "followerNote", wrap=True)
            self.body.insertWidget(1, self._banner)
        self._banner.setText(f"🔒  This computer follows <b>{main_name}</b>. {self.follower_note}")
        self._banner.setVisible(on)
        for i in range(self.body.count()):
            w = self.body.itemAt(i).widget()
            if w is not None and w is not self._banner and not isinstance(w, PageHeader):
                w.setEnabled(not on)
            elif (lay := self.body.itemAt(i).layout()) is not None:
                for j in range(lay.count()):
                    if (cw := lay.itemAt(j).widget()) is not None:
                        cw.setEnabled(not on)


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setWindowIcon(icons.app_icon())
        self.resize(1280, 820)
        self.setMinimumSize(980, 640)

        self.bg = Background()
        self.jobs = JobManager()
        self.store = LibraryStore(self.bg)
        from ..core.netsync.follow import Follower
        self.follower = Follower(SETTINGS)

        from .pages import (convert, dashboard, enhance, health, home, importer, library, lyrics, organize, phone,
                            playlists, settings)
        self.pages = [home.HomePage(self), dashboard.DashboardPage(self), convert.ConvertPage(self), importer.ImportPage(self),
                      phone.PhonePage(self), library.LibraryPage(self), lyrics.LyricsPage(self), health.HealthPage(self),
                      enhance.EnhancePage(self), playlists.PlaylistsPage(self), organize.OrganizePage(self),
                      settings.SettingsPage(self)]

        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        self.sidebar = self._sidebar()
        lay.addWidget(self.sidebar)
        main = QWidget()
        col = QVBoxLayout(main)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        self.stack = QStackedWidget()
        for p in self.pages:
            self.stack.addWidget(p)
        col.addWidget(self.stack, 1)
        self.activity = ActivityBar(self.jobs, main)
        col.addWidget(self.activity)
        from .undo_ui import Undoer
        self.undoer = Undoer(self, main, self.activity)
        self.activity.panel.add_changes(self.undoer.recent)
        self.undoer.after["reopen"] = lambda ids: self.page(phone.PhonePage).app.reopen(ids)
        lay.addWidget(main, 1)
        self.setCentralWidget(root)
        self.show_page(0)

        self.palette = CommandPalette(self)
        for keys, fn in (("Ctrl+K", self.palette.open_), ("Ctrl+B", self.sidebar.toggle)):
            QShortcut(QKeySequence(keys), self, fn)
        for n, idx in enumerate(self._nav_order[:9], 1):
            QShortcut(QKeySequence(f"Ctrl+{n}"), self, lambda i=idx: self.show_page(i))

        # Folder watcher: poll the library and run the pipeline when new FLACs settle
        self._snapshot = None
        self._stable = 0
        self.watch_status = "Off"
        self.watch_timer = QTimer(self)
        self.watch_timer.setInterval(SETTINGS["watch_interval"] * 1000)
        self.watch_timer.timeout.connect(self._watch_tick)
        self.set_watch(SETTINGS["watch"])
        self.apply_role()

        self.store.reload()
        from .update_dialog import check_on_startup
        check_on_startup(self)

    def apply_role(self):
        """Main library, or a follower of another PC. A follower works on its own copy with every tool; its
        changes are merged with the main PC's when it syncs."""
        follower = SETTINGS["role"] == "follower"
        main = self.follower.main
        name = main["name"] if follower and main else "the main PC"
        for p in self.pages:
            p.set_follower(follower, name)

    # --- sidebar and pages

    # Until the pages are rebuilt for 4.4 the sidebar groups today's pages by what they're for; the tools in
    # "Tools" become automatic upkeep (and actions in the Library) later.
    NAV = [(None, ["HomePage"]),
           ("Library", ["LibraryPage", "LyricsPage", "PlaylistsPage", "HealthPage", "OrganizePage"]),
           ("Devices", ["PhonePage"]),
           ("Tools", ["ImportPage", "ConvertPage", "EnhancePage", "DashboardPage"])]

    def _sidebar(self):
        index = {type(p).__name__: i for i, p in enumerate(self.pages)}
        entry = lambda name: (index[name], self.pages[index[name]].title, self.pages[index[name]].icon)  # noqa: E731
        sections = [(head, [entry(n) for n in names]) for head, names in self.NAV]
        self._nav_order = [i for _, items in sections for i, _, _ in items] + [index["SettingsPage"]]
        side = Sidebar(sections, entry("SettingsPage"))
        side.pageChosen.connect(self.show_page)
        side.searchClicked.connect(lambda: self.palette.open_())
        return side

    def keyPressEvent(self, e):
        # Ctrl+Z that no text box or editor took: undo the last change to the library
        if e.matches(QKeySequence.Undo):
            self.undoer.undo()
            return
        super().keyPressEvent(e)

    def changed(self, entry, text=None):
        """A page changed the library: say so, with Undo when entry (from core.undo) can be taken back."""
        self.undoer.changed(entry, text)

    def show_page(self, idx):
        self.sidebar.select(idx)
        self.stack.setCurrentIndex(idx)
        self.pages[idx].setFocus(Qt.OtherFocusReason)     # Tab starts from the page, not the sidebar
        self.pages[idx].on_show()

    def showEvent(self, e):
        super().showEvent(e)
        QTimer.singleShot(0, lambda: self.stack.currentWidget().setFocus(Qt.OtherFocusReason))

    def go(self, page_cls):
        for idx, p in enumerate(self.pages):
            if isinstance(p, page_cls):
                self.show_page(idx)
                return p

    def page(self, page_cls):
        return next(p for p in self.pages if isinstance(p, page_cls))

    # --- Ctrl K

    def palette_entries(self):
        """Everything the Ctrl K box can find: pages, actions and the library's songs."""
        from .pages.dashboard import DashboardPage
        from .pages.enhance import EnhancePage
        from .pages.health import HealthPage
        from .pages.lyrics import LyricsPage
        from .pages.settings import SettingsPage
        from .pages.library import LibraryPage
        out = []
        for idx in self._nav_order:
            p = self.pages[idx]
            out.append({"group": "Go to", "title": p.title, "icon": p.icon, "keywords": p.subtitle,
                        "run": lambda i=idx: self.show_page(i)})

        def act(title, page_cls, method, icon="sparkle", keywords=""):
            def run():
                getattr(self.go(page_cls), method)()
            out.append({"group": "Do", "title": title, "icon": icon, "keywords": keywords, "run": run})

        act("Bring everything up to date", DashboardPage, "run_pipeline", "sparkle", "pipeline convert sync")
        act("Check every song now", HealthPage, "scan", "health", "health check damaged duplicates")
        act("Find lyrics for many songs…", LyricsPage, "find_many", "mic", "lyrics bulk lrclib")
        act("Fetch missing covers", EnhancePage, "fetch", "image", "cover art")
        act("Check for updates", SettingsPage, "check_updates", "refresh", "update version")
        for mode, title in (("system", "Same theme as the system"), ("dark", "Dark theme"), ("light", "Light theme")):
            out.append({"group": "Appearance", "title": title, "icon": "eye", "keywords": "theme mode appearance",
                        "run": lambda m=mode: self.set_appearance(theme=m)})
        for name, title in theme.ACCENT_NAMES.items():
            out.append({"group": "Appearance", "title": f"Accent colour: {title}", "icon": "image",
                        "keywords": "accent colour color appearance", "run": lambda n=name: self.set_appearance(accent=n)})
        out.append({"group": "Appearance", "title": "Collapse or show the sidebar", "icon": "sidebar",
                    "hint": "Ctrl B", "keywords": "sidebar", "run": self.sidebar.toggle})
        for t in self.store.tracks:
            out.append({"group": "Songs", "title": t.title, "hint": t.artist, "icon": "music",
                        "keywords": t.tag("album"), "run": lambda path=t.path: self.go(LibraryPage).select_path(path)})
        return out

    def set_appearance(self, **values):
        from .pages.settings import SettingsPage
        self.page(SettingsPage).apply(values)

    # --- watch folder

    def set_watch(self, on):
        SETTINGS["watch"] = bool(on)
        SETTINGS.save()
        self._snapshot = None
        if on:
            self.watch_timer.start()
            self.watch_status = "Watching for new FLAC files…"
            QTimer.singleShot(1000, self._watch_tick)
        else:
            self.watch_timer.stop()
            self.watch_status = "Off"
        self._watch_changed()

    def _watch_changed(self):
        from .pages.dashboard import DashboardPage
        self.page(DashboardPage).update_watch(self.watch_status)

    def _watch_tick(self):
        if self.jobs.busy or EXCLUSIVE.locked():  # a job from the desktop or the phone app is running
            return
        lib = SETTINGS.library

        def snap():
            if not lib.is_dir():
                return None
            return frozenset((p.as_posix(), p.stat().st_size) for p in lib.rglob("*.flac") if p.is_file())

        self.bg.run(snap, self._watch_compare)

    def _watch_compare(self, snapshot):
        if isinstance(snapshot, Exception) or snapshot is None:
            return
        if snapshot != self._snapshot:
            first = self._snapshot is None
            self._snapshot, self._stable = snapshot, 0
            if not first:
                self.watch_status = "Change detected — waiting for files to finish copying…"
                self._watch_changed()
            else:
                self._stable = 1
                self._watch_maybe_run(snapshot)
            return
        self._stable += 1
        if self._stable == 1:
            self._watch_maybe_run(snapshot)

    def _watch_maybe_run(self, snapshot):
        from ..core.util import opus_path_for
        lib, opus = SETTINGS.library, SETTINGS.opus
        pending = [p for p, _ in snapshot if not opus_path_for(p, lib, opus).exists()]
        if not pending:
            self.watch_status = f"Up to date · checked {time.strftime('%H:%M')}"
            self._watch_changed()
            return
        steps = ["convert", "art", "loudness", "playlists"] + (["sync"] if SETTINGS["watch_sync"] else [])
        from .pages.dashboard import DashboardPage
        dash = self.page(DashboardPage)
        self.watch_status = f"{plural(len(pending), 'new file')} — running pipeline…"
        self._watch_changed()

        def done(_):
            self.watch_status = f"Processed {plural(len(pending), 'new file')} at {time.strftime('%H:%M')}"
            self._watch_changed()
            self.store.reload()

        self.jobs.start("Auto-convert", pipeline.run, SETTINGS, steps, log=dash.log, on_done=done)

    def closeEvent(self, e):
        if not all(p.confirm_close() for p in self.pages if hasattr(p, "confirm_close")):
            e.ignore()
            return
        if self.jobs.busy:
            from PySide6.QtWidgets import QMessageBox
            if QMessageBox.question(self, "Quit", f"“{self.jobs.name}” is still running. Stop it and quit?") \
                    != QMessageBox.Yes:
                e.ignore()
                return
            self.jobs.cancel()
        for p in self.pages:
            if hasattr(p, "shutdown"):
                p.shutdown()
        SETTINGS.save()
        e.accept()
