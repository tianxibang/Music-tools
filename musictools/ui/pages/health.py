from collections import Counter
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QMessageBox,
                               QTableWidget, QTableWidgetItem, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from ...core import health, playlists
from ...core.jobs import Context
from ...core.util import LOSSLESS_EXTS, SETTINGS, human_duration, human_size, opus_path_for, plural, reveal
from .. import theme
from ..main_window import Page
from ..widgets import Card, LogPanel, Toggle, button, hbox, label, trash_file as _trash

KIND_COLORS = {"Corrupt": theme.ERR, "Unreadable": theme.ERR, "Lossy source": theme.WARN, "Duplicate": theme.WARN,
               "Possible duplicate": theme.MUTED, "Missing tags": theme.ACCENT_HI, "No cover art": theme.ACCENT_HI,
               "Low quality": theme.WARN, "Broken phone copy": theme.ERR, "Outdated phone copy": theme.WARN}


def _quality(t):
    if t.path.suffix.lower() in LOSSLESS_EXTS:
        return f"{t.codec.upper()} {t.bits or '?'}-bit / {t.sample_rate / 1000:g} kHz"
    return f"{t.codec.upper()} {t.bitrate} kbps"


class DuplicatesDialog(QDialog):
    """One entry per song with all its files: extra copies are ticked, the best copy and other versions
    (demo, live, …) are not."""

    def __init__(self, parent, groups):
        super().__init__(parent)
        self.setWindowTitle("Remove duplicates")
        self.resize(1140, 660)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 16)
        lay.setSpacing(10)
        lay.addWidget(label("Ticked files go to the trash together with their phone copies, so you can still restore "
                            "them, and they're taken out of your playlists. Extra copies of a song are ticked and "
                            "the best copy (lossless, highest resolution, cover art, most tags) is kept. Other "
                            "versions (demo, live, acoustic, …) are never ticked for you: decide for yourself.",
                            "hint", wrap=True))

        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["File", "What it is", "Length", "Quality", "Size", "Folder"])
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.NoSelection)
        for col, width in enumerate((360, 200, 70, 160, 80)):
            self.tree.setColumnWidth(col, width)
        self.groups = []  # (header item, file items)
        for files in groups:
            copies = sum(f.note in ("Copy", "Best copy (kept)") for f in files)
            others = sum(f.note.startswith("Other version") for f in files)
            parts = [f"{copies} copies"] * bool(copies) + [f"{others} other version{'s' * (others > 1)}"] * bool(others)
            top = QTreeWidgetItem([f"{files[0].track.display}  ·  {len(files)} files: {', '.join(parts)}"])
            top.setFirstColumnSpanned(True)
            font = top.font(0)
            font.setBold(True)
            top.setFont(0, font)
            self.tree.addTopLevelItem(top)
            children = []
            for f in files:
                t = f.track
                item = QTreeWidgetItem(top, [t.path.name, f.note, human_duration(t.duration), _quality(t),
                                             human_size(t.size), str(t.path.parent)])
                item.setData(0, Qt.UserRole, str(t.path))
                item.setData(1, Qt.UserRole, f.remove)
                item.setToolTip(0, str(t.path))
                item.setToolTip(5, str(t.path.parent))
                if f.note != "Copy":
                    item.setForeground(1, QColor(theme.MUTED))
                item.setCheckState(0, Qt.Checked if f.remove else Qt.Unchecked)
                children.append(item)
            self.groups.append((top, children))
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._update)
        lay.addWidget(self.tree, 1)

        reset = button("Suggested", icon="check", tip="Tick the extra copies, keep the best copy and other versions")
        reset.clicked.connect(lambda: self._set_all(True))
        none = button("Untick all")
        none.clicked.connect(lambda: self._set_all(False))
        self.count = label("", "muted")
        lay.addLayout(hbox(reset, none, 12, self.count, None))

        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = btns.button(QDialogButtonBox.Ok)
        self.ok.setProperty("kind", "danger")
        btns.accepted.connect(self._confirm)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._update()

    def _set_all(self, suggested):
        self.tree.blockSignals(True)
        for _, children in self.groups:
            for item in children:
                item.setCheckState(0, Qt.Checked if suggested and item.data(1, Qt.UserRole) else Qt.Unchecked)
        self.tree.blockSignals(False)
        self._update()

    def _update(self, *_):
        paths = self.chosen()
        size = sum(p.stat().st_size for p in paths if p.exists())
        self.count.setText(f"{plural(len(paths), 'file')} ticked, {human_size(size)}")
        self.ok.setText(f"Move {len(paths)} to trash")
        self.ok.setEnabled(bool(paths))
        for top, children in self.groups:
            every = all(c.checkState(0) == Qt.Checked for c in children)
            top.setForeground(0, QColor(theme.ERR if every else theme.TEXT))
            top.setToolTip(0, "Every copy of this song is ticked — none would be left!" if every else "")

    def chosen(self):
        return [Path(c.data(0, Qt.UserRole)) for _, children in self.groups for c in children
                if c.checkState(0) == Qt.Checked]

    def _confirm(self):
        lost = [top.text(0).split("  ·  ")[0] for top, children in self.groups
                if all(c.checkState(0) == Qt.Checked for c in children)]
        if lost:
            names = "\n".join(f"• {n}" for n in lost[:8]) + ("\n…" if len(lost) > 8 else "")
            if QMessageBox.warning(self, "No copy left", f"Every copy of these songs is ticked, so they'd be gone "
                                   f"from your library:\n\n{names}\n\nTrash them anyway?",
                                   QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
        self.accept()


class HealthPage(Page):
    title = "Health check"
    subtitle = "Find broken files, duplicates, missing tags or art, “lossless” files that came from MP3s, and " \
               "phone copies that are broken or out of date."
    icon = "health"
    scroll = False

    def __init__(self, win):
        super().__init__(win)
        card = Card()
        self.opus = Toggle("Check the phone copies", True)
        self.opus.setToolTip("Compare each phone copy with its song: readable, as long, and with "
                             "the same tags, cover art and lyrics")
        self.decode = Toggle("Decode every file to find corruption (slow)")
        self.spectrum = Toggle("Detect FLACs made from lossy sources (slow)")
        self.scan_btn = self.lock(button("Run health check", "primary", "health"))
        self.scan_btn.clicked.connect(self.scan)
        card.add(hbox(self.opus, 24, self.decode, 24, self.spectrum, None, self.scan_btn))
        card.add(label("The quick check (tags, cover art, duplicates, phone copies) takes a few seconds. The slow "
                       "checks use ffmpeg and every CPU core; on a ~700 track library expect a few minutes each. "
                       "Decoding also plays every phone copy through.", "hint", wrap=True))
        self.add(card)

        self.filter = QComboBox()
        self.filter.setMinimumWidth(220)
        self.filter.currentIndexChanged.connect(self._apply_filter)
        self.summary = label("Run a check to see results.", "muted")
        open_tags = button("Open in tag editor", icon="tag")
        open_tags.clicked.connect(self.open_in_tags)
        show = button("Show in folder", icon="folder")
        show.clicked.connect(self.show_in_folder)
        self.dupes_btn = button("Remove duplicates…", "danger", "trash")
        self.dupes_btn.clicked.connect(self.remove_duplicates)
        self.dupes_btn.setEnabled(False)
        self.redo_btn = self.lock(button("Make the phone copies again…", icon="convert",
                                         tip="Move the broken or outdated phone copies to the trash and make "
                                             "them again"))
        self.redo_btn.clicked.connect(self.recreate_opus)
        self.redo_btn.setEnabled(False)
        self.add(hbox(self.filter, self.summary, None, open_tags, show, self.redo_btn, self.dupes_btn))

        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Issue", "File", "Details"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(30)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.Interactive)
        hh.setSectionResizeMode(1, QHeaderView.Interactive)
        hh.setStretchLastSection(True)
        self.table.setColumnWidth(0, 170)
        self.table.setColumnWidth(1, 380)
        self.table.doubleClicked.connect(lambda _: self.open_in_tags())
        self.add(self.table, 1)

        self.log = LogPanel(self.jobs, 70)
        self.log.view.setMaximumHeight(110)
        self.add(self.log)
        self.issues = []
        self.tracks = []

    def scan(self):
        decode, spectrum, opus = self.decode.isChecked(), self.spectrum.isChecked(), self.opus.isChecked()
        lib = SETTINGS.library

        def job(ctx):
            from ...core import library
            tracks = self.store.tracks if self.store.loaded_once else library.scan(lib, ctx)
            return tracks, health.check(ctx, tracks, decode, spectrum, SETTINGS["jobs"], opus=opus)

        self.jobs.start("Health check", job, log=self.log, on_done=self._done)

    def _done(self, result):
        if result:
            self.tracks, issues = result
            self._show(issues + self._damaged_here([i.path for i in issues if i.kind == "Corrupt"]))

    def _damaged_here(self, known):
        """Files the sync server found damaged on this PC (its spot-checks), as Corrupt issues."""
        from .phone import PhonePage
        page = next((p for p in self.win.pages if isinstance(p, PhonePage)), None)
        hashes = page.app.server.hashes if page else None
        if not hashes:
            return []
        return [health.Issue(Path(p), "Corrupt", f"Damaged on the disk ({d.get('error', '')}): a device with a good "
                                                 f"copy sends it back at its next sync")
                for p, d in dict(hashes.damaged).items() if Path(p) not in known]

    def _show(self, issues):
        self.issues = issues
        self.dupes_btn.setEnabled(any(i.kind in ("Duplicate", "Possible duplicate") for i in self.issues))
        self.redo_btn.setEnabled(any(i.kind in health.OPUS_KINDS for i in self.issues))
        counts = Counter(i.kind for i in self.issues)
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItem(f"All issues ({len(self.issues)})", None)
        for kind in health.KINDS:
            if counts[kind]:
                self.filter.addItem(f"{kind} ({counts[kind]})", kind)
        self.filter.blockSignals(False)
        self._apply_filter()
        files = len({i.path for i in self.issues})
        self.summary.setText("No problems found — nice library!" if not self.issues
                             else f"{plural(len(self.issues), 'issue')} in {plural(files, 'file')}")

    def _apply_filter(self):
        kind = self.filter.currentData()
        rows = [i for i in self.issues if kind is None or i.kind == kind]
        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r, issue in enumerate(rows):
            k = QTableWidgetItem(f"●  {issue.kind}")
            k.setForeground(QColor(KIND_COLORS.get(issue.kind, theme.TEXT)))
            k.setData(Qt.UserRole, str(issue.path))
            k.setData(Qt.UserRole + 1, str(issue.source or issue.path))     # what the tag editor opens
            f = QTableWidgetItem(issue.path.name)
            f.setToolTip(str(issue.path))
            d = QTableWidgetItem(issue.detail)
            d.setForeground(QColor(theme.MUTED))
            d.setToolTip(issue.detail)
            for c, item in enumerate((k, f, d)):
                self.table.setItem(r, c, item)
        self.table.setSortingEnabled(True)

    def _current_path(self, role=Qt.UserRole):
        row = self.table.currentRow()
        if row < 0:
            return None
        return Path(self.table.item(row, 0).data(role))

    def open_in_tags(self):
        path = self._current_path(Qt.UserRole + 1)      # an Opus copy opens its source
        if path:
            from .library import LibraryPage
            self.win.go(LibraryPage).select_path(path)

    def show_in_folder(self):
        path = self._current_path()
        if path:
            reveal(path)

    def set_follower(self, on, main_name):
        # Checking is fine anywhere; removing files and converting are done on the main PC
        self.dupes_btn.setVisible(not on)
        self.redo_btn.setVisible(not on)

    def recreate_opus(self):
        bad = {i.path: i.source for i in self.issues if i.kind in health.OPUS_KINDS}
        if not bad or QMessageBox.question(
                self, "Make the phone copies again", f"Move {plural(len(bad), 'phone copy', 'phone copies')} to the trash and "
                "make them again from their songs? Covers, volume levelling and lyrics are added like upkeep does, "
                "and your devices pick up the new copies with their next sync.") != QMessageBox.Yes:
            return
        trashed = []
        for o in bad:
            if not o.exists() or _trash(o):
                trashed.append(o)
            else:
                self.log.append(f"Couldn't move to trash: {o}", "error")
        if not trashed:
            return

        def job(ctx):
            from ...core import pipeline
            pipeline.run(ctx, SETTINGS, ["convert", "art", "loudness"])

        def done(_):
            self.issues = [i for i in self.issues if i.path not in trashed]
            self._show(self.issues)
            self.log.append("Run the check again to confirm the new copies.")

        self.jobs.start("Making phone copies again", job, log=self.log, on_done=done)

    def remove_duplicates(self):
        if self.jobs.busy:
            QMessageBox.information(self, "Busy", f"Wait for “{self.jobs.name}” to finish first.")
            return
        if not self.tracks and self.store.loaded_once:      # not checked yet (opened from Home): the library
            self.tracks = list(self.store.tracks)
        groups = health.duplicate_groups(self.tracks)
        if not groups:
            QMessageBox.information(self, "No duplicates", "No duplicates left to remove.")
            return
        dlg = DuplicatesDialog(self, groups)
        if dlg.exec() != QDialog.Accepted:
            return
        library, opus = SETTINGS.library, SETTINGS.opus
        trashed, failed, copies = set(), [], []
        for path in dlg.chosen():
            if not _trash(path):
                failed.append(path)
                continue
            trashed.add(path)
            self.log.append(f"Moved to trash: {path}")
            # Its Opus copy goes too, or the phone would keep the song
            try:
                copy = opus_path_for(path, library, opus) if path.is_relative_to(library) else None
            except ValueError:
                copy = None
            if copy and copy.exists():
                copies.append(copy)
                if _trash(copy):
                    self.log.append(f"Moved to trash: {copy}")
                else:
                    self.log.append(f"Couldn't move the phone copy to the trash: {copy}", "error")
        for path in failed:
            self.log.append(f"Couldn't move to trash: {path}", "error")
        if not trashed:
            return
        from ...core import undo
        self.win.changed(undo.log().trashed(f"Moved {plural(len(trashed), 'duplicate')} to the trash",
                                            sorted(trashed) + [c for c in copies if not c.exists()]))
        if changed := playlists.drop(library, trashed):
            playlists.export(Context(), library, opus)
            self.log.append(f"Removed them from {plural(changed, 'playlist')}.")
        # Drop the trashed files and recount duplicates among what's left
        self.tracks = [t for t in self.tracks if t.path not in trashed]
        if self.store.loaded_once:
            self.store.tracks = [t for t in self.store.tracks if t.path not in trashed]
            self.store.changed.emit()
        dup_kinds = ("Duplicate", "Possible duplicate")
        self._show([i for i in self.issues if i.path not in trashed and i.kind not in dup_kinds]
                   + health.duplicate_issues(self.tracks))
        msg = f"Moved {plural(len(trashed), 'duplicate')} to the trash."
        if failed:
            msg += f" {len(failed)} couldn't be moved — see the log."
        self.log.append(msg, "warn" if failed else "info")
