"""Library: every song, and a side panel for the selected ones: tags, lyrics, cover and file.

Replaces the tag editor. Everything it did is here: editing many songs at once (only the fields you change are
written, the Opus copies follow), renaming files and filling tags from file names by a template, a new cover.
"""

import re
import time
from pathlib import Path

from PySide6.QtCore import (QAbstractTableModel, QModelIndex, QObject, QRectF, QRunnable, QSize, QSortFilterProxyModel,
                            Qt, QThreadPool, Signal)
from PySide6.QtGui import QImage, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton, QScrollArea,
                               QSizePolicy, QStackedWidget, QStyle, QStyledItemDelegate, QTableView, QVBoxLayout,
                               QWidget)

from ...core import convert, lyrics, organize, overview, tags, undo
from ...core.jobs import EXCLUSIVE
from ...core.util import SETTINGS, export_path_for, human_duration, human_size, plural
from .. import icons, theme
from ..main_window import Page
from ..widgets import FormGrid, LogPanel, button, label, search_box
from .tags import MULTI, ParseDialog, RenameDialog

QUICK = 25                     # saving this many songs or fewer happens at once; more run as a job

# ------------------------------------------------------------------------------------------ covers

THUMB = 32


class _Loaded(QObject):
    done = Signal(object, object)          # path, QImage or None


class _Load(QRunnable):
    def __init__(self, path, size, sink):
        super().__init__()
        self.path, self.size, self.sink = path, size, sink

    def run(self):
        img = None
        try:
            pic = tags.get_picture(self.path)
            if pic:
                img = QImage()
                if img.loadFromData(pic[0]):
                    s = self.size
                    img = img.scaled(QSize(s, s), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    img = img.copy((img.width() - s) // 2, (img.height() - s) // 2, s, s)
                else:
                    img = None
        except Exception:
            img = None
        try:
            self.sink.done.emit(self.path, img)
        except RuntimeError:
            pass


class CoverCache(QObject):
    """Small covers for the song list, read on worker threads only for the rows that are shown."""
    loaded = Signal(object)

    def __init__(self, size=THUMB * 2):
        super().__init__()
        self.size, self.pix, self.waiting = size, {}, set()
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.sink = _Loaded()
        self.sink.done.connect(self._done)

    def get(self, path):
        if path in self.pix:
            return self.pix[path]
        if path not in self.waiting:
            self.waiting.add(path)
            self.pool.start(_Load(path, self.size, self.sink))
        return None

    def forget(self, paths):
        for p in paths:
            self.pix.pop(p, None)

    def _done(self, path, img):
        self.waiting.discard(path)
        self.pix[path] = QPixmap.fromImage(img) if img is not None else None
        self.loaded.emit(path)


# ------------------------------------------------------------------------------------------ the song list

COLUMNS = [("title", "Title"), ("artist", "Artist"), ("album", "Album"), ("duration", "Length"),
           ("added", "Added"), ("issue", "")]


MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def day(ts):
    """'3 Jul 2026', in English like the rest of the app (strftime would follow the system's language)."""
    t = time.localtime(ts)
    return f"{t.tm_mday} {MONTHS[t.tm_mon - 1]} {t.tm_year}"


def issues_of(t, pending):
    out = []
    if not t.has_art:
        out.append("No cover")
    if not (t.tag("title") and t.tag("artist") and t.tag("album")):
        out.append("Tags missing")
    if t.path in pending:
        out.append("No phone copy")
    return out


class SongModel(QAbstractTableModel):
    def __init__(self, covers):
        super().__init__()
        self.tracks, self.rows, self.added, self.pending = [], {}, {}, set()
        self.covers = covers
        covers.loaded.connect(self._cover_loaded)

    def set_tracks(self, tracks):
        self.beginResetModel()
        self.tracks = list(tracks)
        self.rows = {t.path: i for i, t in enumerate(self.tracks)}
        self.endResetModel()

    def set_extra(self, added, pending):
        self.added, self.pending = added, pending
        if self.tracks:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self.tracks) - 1, len(COLUMNS) - 1))

    def refresh_rows(self, paths):
        self.covers.forget(paths)
        for p in paths:
            if (i := self.rows.get(p)) is not None:
                self.dataChanged.emit(self.index(i, 0), self.index(i, len(COLUMNS) - 1))

    def _cover_loaded(self, path):
        if (i := self.rows.get(path)) is not None:
            self.dataChanged.emit(self.index(i, 0), self.index(i, 0), [Qt.DecorationRole])

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.tracks)

    def columnCount(self, parent=QModelIndex()):
        return len(COLUMNS)

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return COLUMNS[section][1]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        t = self.tracks[index.row()]
        key = COLUMNS[index.column()][0]
        if role == Qt.DisplayRole:
            if key == "title":
                return t.title
            if key == "duration":
                return human_duration(t.duration)
            if key == "added":
                when = self.added.get(t.path)
                return day(when) if when else ""
            if key == "issue":
                found = issues_of(t, self.pending)
                return found[0] + (f" +{len(found) - 1}" if len(found) > 1 else "") if found else ""
            return t.tag(key)
        if role == Qt.UserRole:                      # sort key
            if key == "duration":
                return t.duration
            if key == "added":
                return self.added.get(t.path, 0)
            return str(self.data(index)).lower()
        if role == Qt.DecorationRole and key == "title":
            return self.covers.get(t.path) if t.has_art else None
        if role == Qt.ToolTipRole:
            if key == "issue":
                return "\n".join(issues_of(t, self.pending)) or None
            if key == "title":
                return str(t.path)
        return None


class SongFilter(QSortFilterProxyModel):
    """The search words, the view (all, needs attention, recently added) and an album or artist picked."""

    def __init__(self):
        super().__init__()
        self.setSortRole(Qt.UserRole)
        self.needle, self.view, self.group = "", "songs", None

    def set(self, needle=None, view=None, group=...):
        if needle is not None:
            self.needle = needle.lower().strip()
        if view is not None:
            self.view = view
        if group is not ...:
            self.group = group
        self.invalidate()

    def filterAcceptsRow(self, row, parent):
        m = self.sourceModel()
        t = m.tracks[row]
        if self.view == "attention" and not issues_of(t, m.pending):
            return False
        if self.view == "recent" and time.time() - m.added.get(t.path, 0) > 60 * 86400:
            return False
        if self.group:
            kind, value = self.group
            if kind == "album" and (t.tag("albumartist") or t.artist, t.album) != value:
                return False
            if kind == "artist" and t.artist != value and t.tag("albumartist") != value:
                return False
        if not self.needle:
            return True
        hay = " ".join((t.title, t.artist, t.album, t.tag("genre"), t.path.name)).lower()
        return all(w in hay for w in self.needle.split())


class RowDelegate(QStyledItemDelegate):
    """Rounded rows (selected and hovered), the cover beside the title and the issue as a small pill."""

    def __init__(self, view):
        super().__init__(view)
        self.view, self.hover = view, -1

    def paint(self, p, option, index):
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect)
        model = index.model()
        first = index.column() == self._first_visible()
        last = index.column() == self._last_visible()
        selected = option.state & QStyle.State_Selected
        if selected or index.row() == self.hover:
            fill = theme.qcolor(theme.ACCENT_SOFT if selected else theme.HOVER)
            path = QPainterPath()
            rr = r.adjusted(0, 2, 0, -2)
            radius = 10
            path.addRoundedRect(rr.adjusted(0 if first else -radius, 0, 0 if last else radius, 0), radius, radius)
            p.setClipRect(r)
            p.fillPath(path, fill)
            p.setClipping(False)
        key = COLUMNS[model.mapToSource(index).column()][0] if hasattr(model, "mapToSource") else ""
        text = index.data() or ""
        x = r.left() + (12 if first else 6)
        if key == "title":
            pm = index.data(Qt.DecorationRole)
            box = QRectF(x, r.center().y() - THUMB / 2, THUMB, THUMB)
            clip = QPainterPath()
            clip.addRoundedRect(box, 7, 7)
            p.setClipPath(clip)
            if isinstance(pm, QPixmap) and not pm.isNull():
                p.drawPixmap(box.toRect(), pm)
            else:
                p.fillRect(box, theme.qcolor(theme.RAISED))
                p.drawPixmap(int(box.center().x() - 8), int(box.center().y() - 8), icons.pixmap("music", theme.FAINT, 16))
            p.setClipping(False)
            x += THUMB + 12
        if key == "issue":
            if text:
                p.setFont(theme.font("tiny", 600))
                w = p.fontMetrics().horizontalAdvance(text) + 20
                pill = QRectF(r.right() - w - 12, r.center().y() - 11, w, 22)
                p.setPen(Qt.NoPen)
                p.setBrush(theme.qcolor(theme.WARN_SOFT))
                p.drawRoundedRect(pill, 11, 11)
                p.setPen(theme.qcolor(theme.WARN))
                p.drawText(pill, Qt.AlignCenter, text)
            p.restore()
            return
        p.setFont(theme.font("body", 500) if key == "title" else theme.app_font())
        p.setPen(theme.qcolor(theme.TEXT if key == "title" else theme.MUTED))
        tr = QRectF(x, r.top(), r.right() - x - 10, r.height())
        p.drawText(tr, Qt.AlignVCenter | Qt.AlignLeft, p.fontMetrics().elidedText(str(text), Qt.ElideRight,
                                                                                  int(tr.width())))
        p.restore()

    def _first_visible(self):
        h = self.view.horizontalHeader()
        return h.logicalIndex(next(i for i in range(h.count()) if not h.isSectionHidden(h.logicalIndex(i))))

    def _last_visible(self):
        h = self.view.horizontalHeader()
        return h.logicalIndex(next(i for i in reversed(range(h.count())) if not h.isSectionHidden(h.logicalIndex(i))))

    def sizeHint(self, option, index):
        return QSize(100, 48)


class SongView(QTableView):
    def __init__(self, proxy):
        super().__init__()
        self.setObjectName("songList")
        self.setModel(proxy)
        self.delegate = RowDelegate(self)
        self.setItemDelegate(self.delegate)
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.AscendingOrder)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setShowGrid(False)
        self.setWordWrap(False)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(48)
        h = self.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionResizeMode(QHeaderView.Fixed)
        h.setMinimumSectionSize(40)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        h.setSortIndicatorShown(True)
        self.setColumnHidden(4, True)

    FIXED = {3: 70, 4: 110, 5: 140}         # length, added, the issue pill; the rest share what's left

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fit()

    def fit(self):
        width = self.viewport().width()
        fixed = sum(w for c, w in self.FIXED.items() if not self.isColumnHidden(c))
        rest = max(240, width - fixed)
        for c, share in ((0, 0.42), (1, 0.30), (2, 0.28)):
            self.setColumnWidth(c, int(rest * share))
        for c, w in self.FIXED.items():
            self.setColumnWidth(c, w)

    def mouseMoveEvent(self, e):
        row = self.rowAt(e.position().toPoint().y())
        if row != self.delegate.hover:
            self.delegate.hover = row
            self.viewport().update()
        super().mouseMoveEvent(e)

    def leaveEvent(self, e):
        self.delegate.hover = -1
        self.viewport().update()
        super().leaveEvent(e)


# ------------------------------------------------------------------------------------------ albums and artists

class GroupView(QTableView):
    """Albums or artists: name, songs and length; a click shows their songs."""
    picked = Signal(object)

    def __init__(self, covers):
        super().__init__()
        self.setObjectName("songList")
        self.covers = covers
        self.model_ = GroupModel(covers)
        proxy = QSortFilterProxyModel()
        proxy.setSourceModel(self.model_)
        proxy.setSortRole(Qt.UserRole)
        proxy.setFilterCaseSensitivity(Qt.CaseInsensitive)
        proxy.setFilterKeyColumn(-1)
        self.proxy = proxy
        self.setModel(proxy)
        self.delegate = RowDelegate(self)
        self.setItemDelegate(self.delegate)
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.AscendingOrder)
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.NoFrame)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(48)
        h = self.horizontalHeader()
        h.setHighlightSections(False)
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for col, w in ((1, 220), (2, 90), (3, 90)):
            self.setColumnWidth(col, w)
        self.clicked.connect(lambda idx: self.picked.emit(self.model_.groups[proxy.mapToSource(idx).row()]["key"]))

    mouseMoveEvent = SongView.mouseMoveEvent
    leaveEvent = SongView.leaveEvent


class GroupModel(QAbstractTableModel):
    def __init__(self, covers):
        super().__init__()
        self.covers, self.groups, self.kind = covers, [], "album"
        covers.loaded.connect(lambda path: self.layoutChanged.emit())

    def set_groups(self, kind, tracks):
        self.beginResetModel()
        self.kind = kind
        found = {}
        for t in tracks:
            if kind == "album":
                if not t.album:
                    continue
                key = ("album", (t.tag("albumartist") or t.artist, t.album))
                name, sub = t.album, t.tag("albumartist") or t.artist
            else:
                if not t.artist:
                    continue
                key = ("artist", t.artist)
                name, sub = t.artist, ""
            g = found.setdefault(key, {"key": key, "name": name, "sub": sub, "songs": 0, "length": 0, "art": None,
                                       "albums": set()})
            g["songs"] += 1
            g["length"] += t.duration
            g["albums"].add(t.album)
            if g["art"] is None and t.has_art:
                g["art"] = t.path
        self.groups = list(found.values())
        self.endResetModel()

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.groups)

    def columnCount(self, parent=QModelIndex()):
        return 4

    def headerData(self, section, orientation, role=Qt.DisplayRole):
        if orientation == Qt.Horizontal and role == Qt.DisplayRole:
            return ("Album" if self.kind == "album" else "Artist",
                    "Artist" if self.kind == "album" else "Albums", "Songs", "Length")[section]
        return None

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        g, col = self.groups[index.row()], index.column()
        if role in (Qt.DisplayRole, Qt.UserRole):
            values = [g["name"], g["sub"] if self.kind == "album" else len(g["albums"] - {""}), g["songs"],
                      human_duration(g["length"])]
            if role == Qt.UserRole:
                values[3] = g["length"]
                return values[col].lower() if isinstance(values[col], str) else values[col]
            return values[col]
        if role == Qt.DecorationRole and col == 0 and g["art"]:
            return self.covers.get(g["art"])
        return None


# ------------------------------------------------------------------------------------------ the side panel

class Segmented(QFrame):
    """Tabs as a segmented control."""
    changed = Signal(int)

    def __init__(self, names, on_page=False):
        super().__init__()
        self.setObjectName("segmentedPage" if on_page else "segmented")     # on the page or on a card
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        for i, n in enumerate(names):
            b = QPushButton(n)
            b.setObjectName("segment")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.group.addButton(b, i)
            lay.addWidget(b, 1)
        self.group.button(0).setChecked(True)
        self.group.idClicked.connect(self.changed)
        if on_page:
            self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set(self, i):
        self.group.button(i).setChecked(True)
        self.changed.emit(i)


def _info_rows():
    box = QFrame()
    box.setObjectName("infoBox")
    lay = QVBoxLayout(box)
    lay.setContentsMargins(16, 6, 16, 6)
    lay.setSpacing(0)
    return box, lay


class SidePanel(QFrame):
    """What the selected songs are: their tags, lyrics, cover and file, each changeable right here."""

    def __init__(self, page):
        super().__init__()
        self.page = page
        self.setObjectName("sidePanel")
        self.setFixedWidth(360)
        self.tracks = []
        self.new_cover = None
        self.found_lyrics, self.found_at = [], 0
        outer = QVBoxLayout(self)
        outer.setContentsMargins(22, 26, 22, 18)
        outer.setSpacing(16)

        head = QHBoxLayout()
        head.setSpacing(14)
        self.art = QLabel()
        self.art.setFixedSize(72, 72)
        head.addWidget(self.art)
        names = QVBoxLayout()
        names.setSpacing(3)
        self.name = label("", "panelTitle")
        self.name.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.sub = label("", "muted")
        self.sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        names.addStretch(1)
        names.addWidget(self.name)
        names.addWidget(self.sub)
        names.addStretch(1)
        head.addLayout(names, 1)
        outer.addLayout(head)

        self.tabs = Segmented(["Tags", "Lyrics", "Cover", "File"])
        outer.addWidget(self.tabs)
        self.stack = QStackedWidget()
        for build in (self._tags_tab, self._lyrics_tab, self._cover_tab, self._file_tab):
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            w = build()
            w.setObjectName("panelPage")
            scroll.setWidget(w)
            self.stack.addWidget(scroll)
        self.tabs.changed.connect(self._tab)
        outer.addWidget(self.stack, 1)

        self.empty = label("Pick a song to see its tags, lyrics, cover and file. Pick several (Shift or Ctrl) "
                           "to change them together.", "muted", wrap=True)
        outer.addWidget(self.empty)
        self.show_tracks([])

    # --- tabs
    def _tags_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)
        form = FormGrid()
        self.fields = {}
        for key in tags.FIELDS:
            edit = QLineEdit()
            edit.textEdited.connect(lambda _t, e=edit: self._dirty(e))
            edit.editingFinished.connect(self.save_tags)        # Enter, or leaving the field
            form.add(tags.FIELD_LABELS[key], edit)
            self.fields[key] = edit
        lay.addWidget(form)
        self.tags_note = label("", "hint", wrap=True)
        lay.addWidget(self.tags_note)
        lay.addStretch(1)
        return w

    def _lyrics_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)
        self.lyrics_state = label("", "panelHeading")
        lay.addWidget(self.lyrics_state)
        self.lyrics_text = QPlainTextEdit()
        self.lyrics_text.setReadOnly(True)
        self.lyrics_text.setObjectName("lyricsPreview")
        self.lyrics_text.setMinimumHeight(160)
        lay.addWidget(self.lyrics_text, 1)
        # what was found online
        self.found = QFrame()
        self.found.setObjectName("infoBox")
        fl = QVBoxLayout(self.found)
        fl.setContentsMargins(16, 14, 16, 14)
        fl.setSpacing(6)
        self.found_kind = label("", "okText")
        self.found_match = label("", wrap=True)
        self.found_preview = label("", "muted", wrap=True)
        fl.addWidget(self.found_kind)
        fl.addWidget(self.found_match)
        fl.addWidget(self.found_preview)
        frow = QHBoxLayout()
        self.use_btn = button("Use these", "primary")
        self.use_btn.clicked.connect(self.use_lyrics)
        self.next_btn = button("Next match", "ghost")
        self.next_btn.clicked.connect(lambda: self._show_found(self.found_at + 1))
        frow.addWidget(self.use_btn)
        frow.addWidget(self.next_btn)
        frow.addStretch(1)
        fl.addLayout(frow)
        self.found.hide()
        lay.addWidget(self.found)
        row = QHBoxLayout()
        self.find_lyrics_btn = button("Find online", "soft", "search")
        self.find_lyrics_btn.clicked.connect(self.find_lyrics)
        self.editor_btn = button("Open editor", "soft", "mic")
        self.editor_btn.clicked.connect(self.open_editor)
        row.addWidget(self.find_lyrics_btn, 1)
        row.addWidget(self.editor_btn, 1)
        lay.addLayout(row)
        return w

    def _cover_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)
        self.big = QLabel()
        self.big.setFixedSize(312, 312)
        self.big.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.big, 0, Qt.AlignHCenter)
        self.cover_note = label("", "muted", wrap=True)
        self.cover_note.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay.addWidget(self.cover_note)
        self.cover_confirm = QHBoxLayout()
        self.use_cover_btn = button("Use this cover", "primary", "check")
        self.use_cover_btn.clicked.connect(self.save_cover)
        self.drop_cover_btn = button("Keep the old one", "ghost")
        self.drop_cover_btn.clicked.connect(lambda: self.show_tracks(self.tracks))
        self.cover_confirm.addWidget(self.use_cover_btn)
        self.cover_confirm.addWidget(self.drop_cover_btn)
        self.cover_confirm.addStretch(1)
        lay.addLayout(self.cover_confirm)
        row = QHBoxLayout()
        self.find_cover_btn = button("Find online", "soft", "search")
        self.find_cover_btn.clicked.connect(self.find_cover)
        self.file_cover_btn = button("From a file…", "soft", "image")
        self.file_cover_btn.clicked.connect(self.pick_cover)
        row.addWidget(self.find_cover_btn, 1)
        row.addWidget(self.file_cover_btn, 1)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _file_tab(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 4, 0)
        lay.setSpacing(12)
        box, self.file_rows = _info_rows()
        lay.addWidget(box)
        row = QHBoxLayout()
        self.show_btn = button("Show in folder", "soft", "folder")
        self.show_btn.clicked.connect(self.show_in_folder)
        row.addWidget(self.show_btn)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addStretch(1)
        return w

    def _tab(self, i):
        self.stack.setCurrentIndex(i)
        SETTINGS["library_tab"] = i

    # --- showing a selection
    def show_tracks(self, tracks):
        self.tracks = list(tracks)
        self.new_cover = None
        self.found.hide()
        self.found_lyrics = []
        some = bool(self.tracks)
        for w in (self.tabs, self.stack, self.art, self.name, self.sub):
            w.setVisible(some)
        self.empty.setVisible(not some)
        if not some:
            return
        one = self.tracks[0] if len(self.tracks) == 1 else None
        if one:
            self.name.setText(one.title)
            self.sub.setText(" · ".join(x for x in (one.artist, one.album) if x))
            self.name.setToolTip(one.title)
        else:
            self.name.setText(plural(len(self.tracks), "song") + " selected")
            albums = {t.album for t in self.tracks}
            self.sub.setText(albums.pop() if len(albums) == 1 and "" not in albums else "Only the fields you change "
                                                                                       "are written")
            self.name.setToolTip("")
        pic = tags.get_picture(self.tracks[0].path)
        self._set_art(pic[0] if pic else None)
        # tags
        for key, edit in self.fields.items():
            edit.setProperty("dirty", False)
            values = {t.tag(key) for t in self.tracks}
            if len(values) == 1:
                edit.setText(values.pop())
                edit.setPlaceholderText("")
            else:
                edit.setText("")
                edit.setPlaceholderText(MULTI)
        self._update_tag_buttons()
        # lyrics
        self.find_lyrics_btn.setEnabled(bool(one))
        self.editor_btn.setEnabled(bool(one))
        if one:
            text, where = lyrics.load(one.path)
            kind = lyrics.kind_of(text)
            self.lyrics_state.setText({"": "No lyrics yet", "instrumental": "Instrumental",
                                       "plain": "Plain lyrics (not synced)", "lines": "Synced by line",
                                       "words": "Synced by word"}.get(kind, lyrics.KIND_LABELS.get(kind, "")) +
                                      ("" if not kind else " · in the music file" if where == "embed" else
                                       " · in a .lrc file"))
            self.lyrics_text.setPlainText(_plain(text))
            self.lyrics_text.setVisible(bool(kind) and kind != "instrumental")
        else:
            self.lyrics_state.setText("Pick one song for its lyrics. For many at once, use Find lyrics on the "
                                      "Lyrics page.")
            self.lyrics_text.hide()
        # cover
        self._show_cover(pic[0] if pic else None)
        n_art = sum(t.has_art for t in self.tracks)
        self.cover_note.setText(("No cover yet." if not n_art else "") if one else
                                f"{n_art} of {len(self.tracks)} have a cover. A new one goes on all of them.")
        self._cover_pending(False)
        # file
        self._fill_file()

    def _set_art(self, data):
        self.art.setPixmap(_rounded(data, 72, 14))

    def _show_cover(self, data):
        self.big.setPixmap(_rounded(data, 312, 18))

    def _cover_pending(self, on):
        for b in (self.use_cover_btn, self.drop_cover_btn):
            b.setVisible(on)

    def _fill_file(self):
        while self.file_rows.count():
            item = self.file_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        ts = self.tracks
        one = ts[0] if len(ts) == 1 else None
        lib, opus = SETTINGS.library, SETTINGS.opus
        rows = []
        if one:
            rows.append(("File", one.path.name, None, str(one.path)))
            try:
                rows.append(("Folder", one.path.parent.relative_to(lib).as_posix() or "(library folder)", None, None))
            except ValueError:
                rows.append(("Folder", str(one.path.parent), None, None))
            q = [one.codec.upper()]
            if one.bits:
                q.append(f"{one.bits}-bit")
            if one.sample_rate:
                q.append(f"{one.sample_rate / 1000:g} kHz")
            if one.bitrate:
                q.append(f"{one.bitrate} kbps")
            rows.append(("Quality", " · ".join(x for x in q if x), None, None))
            rows.append(("Length", human_duration(one.duration), None, None))
        rows.append(("Size", human_size(sum(t.size for t in ts)), None, None))
        levelled = sum(1 for t in ts if t.rg_gain is not None or t.r128 is not None)
        if one:
            rows.append(("Volume levelling", f"{one.rg_gain:+.1f} dB" if one.rg_gain is not None else
                         "measured" if one.r128 is not None else "not measured yet",
                         None if levelled else theme.WARN, None))
        else:
            rows.append(("Volume levelling", f"{levelled} of {len(ts)} measured", None if levelled == len(ts)
                         else theme.WARN, None))
        copies = []
        for t in ts:
            try:
                copies.append(export_path_for(t.path, lib, opus))
            except ValueError:
                pass
        have = [c for c in copies if c.exists()]
        if one:
            if have:
                rows.append(("Phone copy", f"{have[0].suffix[1:].upper()} · {human_size(have[0].stat().st_size)}",
                             None, str(have[0])))
            else:
                rows.append(("Phone copy", "Missing · made with the next update", theme.WARN, None))
        else:
            rows.append(("Phone copies", f"{len(have)} of {len(ts)}", None if len(have) == len(ts) else theme.WARN,
                         None))
        added = self.page.model.added
        if one and added.get(one.path):
            rows.append(("Added", day(added[one.path]), None, None))
        for i, (k, v, color, tip) in enumerate(rows):
            r = QWidget()
            rl = QHBoxLayout(r)
            rl.setContentsMargins(0, 10, 0, 10)
            rl.setSpacing(12)
            rl.addWidget(label(k, "muted"))
            val = label(v)
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            val.setWordWrap(True)
            val.setTextInteractionFlags(Qt.TextSelectableByMouse)
            if color:
                val.setStyleSheet(f"color:{color};")
            if tip:
                val.setToolTip(tip)
            rl.addWidget(val, 1)
            self.file_rows.addWidget(r)
        self.show_btn.setEnabled(bool(one))

    # --- tags
    def _dirty(self, edit):
        edit.setProperty("dirty", True)
        self._update_tag_buttons()

    def changes(self):
        return {k: e.text().strip() for k, e in self.fields.items() if e.property("dirty")}

    def _update_tag_buttons(self):
        many = len(self.tracks) > 1
        self.tags_note.setText("Changes save when you press Enter or leave the field; Ctrl+Z takes them back."
                               + (" Fields showing “(multiple values)” differ between the songs and stay as they are "
                                  "unless you type something." if many else ""))

    def save_tags(self):
        changes = self.changes()
        if changes and self.tracks:
            self.page.write(self.tracks, changes=changes)

    # --- cover
    def pick_cover(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a cover", "", "Images (*.jpg *.jpeg *.png)")
        if path:
            with open(path, "rb") as f:
                self._offer_cover(f.read(), f"From {Path(path).name}")

    def find_cover(self):
        t = self.tracks[0]
        self.find_cover_btn.setEnabled(False)
        self.cover_note.setText("Looking it up…")
        from ...core import art
        tracks = self.tracks

        def done(res):
            self.find_cover_btn.setEnabled(True)
            if tracks is not self.tracks:
                return
            if isinstance(res, Exception) or not res:
                self.cover_note.setText("No cover found online for this album." if not isinstance(res, Exception)
                                        else f"Couldn't look it up: {res}")
                return
            self._offer_cover(res[0], "Found online (MusicBrainz / Cover Art Archive)")

        self.page.bg.run(lambda: art.fetch_cover(t.artist, t.album, t.tag("title")), done)

    def _offer_cover(self, data, where):
        pm = QPixmap()
        if not pm.loadFromData(data):
            QMessageBox.warning(self, "Cover", "That file isn't a picture this app can read.")
            return
        self.new_cover = data
        self._show_cover(data)
        self.cover_note.setText(f"{where} · {pm.width()} × {pm.height()}. Use it for "
                                f"{'this song' if len(self.tracks) == 1 else plural(len(self.tracks), 'song')}?")
        self._cover_pending(True)

    def save_cover(self):
        if self.new_cover and self.tracks:
            self.page.write(self.tracks, cover=self.new_cover)

    # --- lyrics
    def find_lyrics(self):
        t = self.tracks[0]
        self.find_lyrics_btn.setEnabled(False)
        self.found.hide()
        self.lyrics_state.setText("Looking them up…")
        tracks = self.tracks

        def done(res):
            self.find_lyrics_btn.setEnabled(True)
            if tracks is not self.tracks:
                return
            if isinstance(res, Exception):
                self.show_tracks(self.tracks)
                self.lyrics_state.setText(f"Couldn't look them up: {res}")
                return
            self.found_lyrics = [r for r in res if r["synced"] or r["plain"] or r["instrumental"]]
            self.show_tracks_keep_found()

        self.page.bg.run(lambda: lyrics.search_online(t.artist, t.tag("title") or t.path.stem, t.album, t.duration),
                         done)

    def show_tracks_keep_found(self):
        found = self.found_lyrics
        self.show_tracks(self.tracks)
        self.found_lyrics = found
        if not found:
            self.lyrics_state.setText(self.lyrics_state.text() + " · nothing found online")
            return
        self._show_found(0)

    def _show_found(self, i):
        if not self.found_lyrics:
            return
        i %= len(self.found_lyrics)
        self.found_at = i
        r = self.found_lyrics[i]
        t = self.tracks[0]
        sure = lyrics.confident(r, t.artist, t.tag("title") or t.path.stem, t.duration)
        kind = "Synced lyrics" if r["synced"] else "Instrumental" if r["instrumental"] and not r["plain"] else \
            "Plain lyrics"
        self.found_kind.setText(f"{kind} found online" if sure else f"{kind} · maybe a different version")
        self.found_kind.setObjectName("okText" if sure else "warnText")
        self.found_kind.style().unpolish(self.found_kind)
        self.found_kind.style().polish(self.found_kind)
        m, s = divmod(round(r["duration"] or 0), 60)
        self.found_match.setText(f"{r['artist']} – {r['title']}" + (f" ({m}:{s:02})" if r["duration"] else "") +
                                 (f" · {i + 1} of {len(self.found_lyrics)}" if len(self.found_lyrics) > 1 else ""))
        lines = [x for x in _plain(r["synced"] or r["plain"]).splitlines() if x.strip()]
        self.found_preview.setText("\n".join(lines[:4]) + ("\n…" if len(lines) > 4 else ""))
        self.next_btn.setVisible(len(self.found_lyrics) > 1)
        self.found.show()

    def use_lyrics(self):
        if not self.found_lyrics or len(self.tracks) != 1:
            return
        r = self.found_lyrics[self.found_at]
        text = lyrics.INSTRUMENTAL if r["instrumental"] and not (r["synced"] or r["plain"]) else \
            r["synced"] or r["plain"]
        self.page.write_lyrics(self.tracks[0], text)

    def open_editor(self):
        from .lyrics import LyricsPage
        self.page.win.go(LyricsPage).open_path(self.tracks[0].path)

    def show_in_folder(self):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.tracks[0].path.parent)))


def _plain(text):
    """Lyrics as plain text, without their timings."""
    if not text or lyrics.is_instrumental(text):
        return ""
    if lyrics.is_lrc(text):
        text = "\n".join(line.text.strip() for line in lyrics.parse(text).lines)
    text = re.sub(r"^\[[a-z]+:.*\]$", "", text, flags=re.M)              # [ar: …] and the like
    return re.sub(r"\[\d+:\d+(?:[.:]\d+)?\]|<\d+:\d+(?:[.:]\d+)?>", "", text).strip()


def _rounded(data, size, radius):
    ratio = 2.0
    side = int(size * ratio)
    out = QPixmap(side, side)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.Antialiasing)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0, 0, side, side), radius * ratio, radius * ratio)
    p.setClipPath(path)
    pm = QPixmap()
    if data and pm.loadFromData(data):
        pm = pm.scaled(side, side, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        p.drawPixmap((side - pm.width()) // 2, (side - pm.height()) // 2, pm)
    else:
        p.fillRect(out.rect(), theme.qcolor(theme.RAISED))
        icon = icons.pixmap("music", theme.FAINT, size // 3, ratio)
        p.drawPixmap((side - icon.width()) // 2, (side - icon.height()) // 2, icon)
    p.end()
    out.setDevicePixelRatio(ratio)
    return out


# ------------------------------------------------------------------------------------------ the page

VIEWS = [("songs", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("attention", "Needs attention"),
         ("recent", "Recently added")]


class LibraryPage(Page):
    title = "Library"
    subtitle = "Every song. Pick one, or many, to change tags, lyrics or the cover."
    icon = "library"
    scroll = False

    def __init__(self, win):
        super().__init__(win)
        self.body.setSpacing(14)
        for i in range(self.body.count()):                  # the title sits in the toolbar instead
            w = self.body.itemAt(i).widget()
            if w is not None:
                w.hide()

        top = QHBoxLayout()
        top.setSpacing(10)
        top.addWidget(label("Library", "pageTitle"))
        self.count = label("", "muted")
        top.addWidget(self.count, 0, Qt.AlignBottom)
        top.addStretch(1)
        self.search = search_box("Search songs, artists, albums…")
        top.addWidget(self.search)
        self.parse_btn = button("Tags from names…", "ghost", tip="Fill in tags from the file names of the selected songs")
        self.parse_btn.clicked.connect(self.parse)
        self.rename_btn = button("Rename…", "soft", "edit", "Rename the selected files by their tags")
        self.rename_btn.clicked.connect(self.rename)
        reload_btn = button("", "ghost", "refresh", "Read the library folder again")
        reload_btn.clicked.connect(self.store.reload)
        add = self.add_btn = button("Add music…", "primary", "plus", "Or drop songs or folders on the window")
        add.clicked.connect(self._add_music)
        for w in (self.parse_btn, self.rename_btn, reload_btn, add):
            top.addWidget(w)
        self.lock(self.parse_btn, self.rename_btn)
        self.add(top)

        chips = QHBoxLayout()
        chips.setSpacing(8)
        self.view_group = QButtonGroup(self)
        self.view_buttons = {}
        for key, text in VIEWS:
            b = QPushButton(text)
            b.setProperty("kind", "chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            self.view_group.addButton(b)
            b.clicked.connect(lambda _=False, k=key: self.set_view(k))
            self.view_buttons[key] = b
            chips.addWidget(b)
        self.group_chip = button("", "chipOn", tip="Show all songs again")
        self.group_chip.clicked.connect(lambda: self.set_view("albums" if self.proxy.group and
                                                              self.proxy.group[0] == "album" else "artists"))
        self.group_chip.hide()
        chips.addWidget(self.group_chip)
        chips.addStretch(1)
        self.fix_covers = button("Find covers", "soft", "image")
        self.fix_covers.clicked.connect(self._find_covers)
        self.fix_copies = button("Make phone copies", "soft", "phone")
        self.fix_copies.clicked.connect(self._make_copies)
        for b in (self.fix_covers, self.fix_copies):
            b.hide()
            chips.addWidget(b)
        self.lock(self.fix_covers, self.fix_copies)
        self.add(chips)

        self.covers = CoverCache()
        self.model = SongModel(self.covers)
        self.proxy = SongFilter()
        self.proxy.setSourceModel(self.model)
        self.view = SongView(self.proxy)
        self.groups = GroupView(self.covers)
        self.groups.picked.connect(self._group_picked)
        self.lists = QStackedWidget()
        self.lists.addWidget(self.view)
        self.lists.addWidget(self.groups)
        self.panel = SidePanel(self)
        row = QHBoxLayout()
        row.setSpacing(18)
        row.addWidget(self.lists, 1)
        row.addWidget(self.panel)
        self.add(row, 1)
        self.log = LogPanel(self.jobs, 70)          # jobs show in the Activity bar; this keeps their log
        self.log.hide()

        self.search.textChanged.connect(self._search)
        self.view.selectionModel().selectionChanged.connect(self._selection)
        self.store.changed.connect(self._reload)
        self.store.updated.connect(self._updated)
        self.store.loadingChanged.connect(lambda on: self.count.setText("Loading…") if on else self._count())
        QShortcut(QKeySequence("Ctrl+F"), self, lambda: (self.search.setFocus(), self.search.selectAll()))
        QShortcut(QKeySequence("Ctrl+S"), self, self.panel.save_tags)
        self.view_buttons["songs"].setChecked(True)
        self.panel.tabs.set(SETTINGS.get("library_tab", 0) or 0)

    # --- data
    def on_show(self):
        if not self.store.loaded_once:
            self.count.setText("Loading…")

    def _reload(self):
        keep = [t.path for t in self.selected()]
        self.model.set_tracks(self.store.tracks)
        if self.lists.currentWidget() is self.groups:
            self.groups.model_.set_groups(self.proxy.view[:-1] if self.proxy.view in ("albums", "artists") else
                                          "album", self.store.tracks)
        self._count()
        for p in keep:
            self.select_path(p, add=True, clear_search=False)
        tracks = list(self.store.tracks)
        lib, opus = SETTINGS.library, SETTINGS.opus

        def work():
            added = overview.AddedDates().update(tracks, lib)
            try:
                pending = set(convert.status(lib, opus)["pending"]) if lib.is_dir() else set()
            except OSError:
                pending = set()
            return added, pending

        self.bg.run(work, self._extra)

    def _extra(self, res):
        if isinstance(res, Exception):
            return
        self.model.set_extra(*res)
        self.proxy.invalidate()
        self._count()

    def _updated(self, paths):
        self.model.refresh_rows(paths)
        if set(paths) & {t.path for t in self.panel.tracks}:
            self.panel.show_tracks(self.panel.tracks)

    def _count(self):
        total = len(self.model.tracks)
        shown = self.proxy.rowCount()
        issues = sum(1 for t in self.model.tracks if issues_of(t, self.model.pending))
        self.view_buttons["attention"].setText(f"Needs attention · {issues}" if issues else "Needs attention")
        if self.lists.currentWidget() is self.groups:
            n = self.groups.model_.rowCount()
            self.count.setText(plural(n, "album" if self.groups.model_.kind == "album" else "artist"))
        else:
            self.count.setText(f"{total:,} songs" if shown == total else f"{shown:,} of {total:,}")
        self.search.setPlaceholderText(f"Search {total:,} songs…" if total else "Search songs, artists, albums…")
        attention = self.proxy.view == "attention"
        no_cover = sum(1 for t in self.model.tracks if not t.has_art)
        self.fix_covers.setVisible(attention and no_cover > 0)
        self.fix_copies.setVisible(attention and bool(self.model.pending))

    # --- views
    def set_view(self, key):
        self.view_buttons[key].setChecked(True)
        self.group_chip.hide()
        if key in ("albums", "artists"):
            self.groups.model_.set_groups(key[:-1], self.store.tracks)
            self.groups.proxy.setFilterFixedString(self.search.text())
            self.lists.setCurrentWidget(self.groups)
            self.proxy.set(view=key, group=None)
        else:
            self.lists.setCurrentWidget(self.view)
            self.proxy.set(view=key, group=None)
            if key == "recent":
                self.view.sortByColumn(4, Qt.DescendingOrder)
        self.view.setColumnHidden(4, key != "recent")
        self.view.fit()
        self._count()

    def _group_picked(self, key):
        kind, value = key
        self.lists.setCurrentWidget(self.view)
        self.proxy.set(view="songs", group=key)
        name = value[1] if kind == "album" else value
        self.group_chip.setText(f"‹  {name}")
        self.group_chip.show()
        if kind == "album":
            self.view.sortByColumn(0, Qt.AscendingOrder)
        self._count()
        self.view.selectAll() if kind == "album" else None

    def _search(self, text):
        if self.lists.currentWidget() is self.groups:
            self.groups.proxy.setFilterFixedString(text)
        else:
            self.proxy.set(needle=text)
        self._count()

    # --- selection
    def selected(self):
        rows = sorted({self.proxy.mapToSource(i).row() for i in self.view.selectionModel().selectedRows()})
        return [self.model.tracks[r] for r in rows]

    def _selection(self):
        self.panel.show_tracks(self.selected())

    def select_path(self, path, add=False, clear_search=True):
        if clear_search and self.search.text():
            self.search.clear()
        if not add and (self.proxy.view != "songs" or self.proxy.group):
            self.set_view("songs")
        row = self.model.rows.get(Path(path))
        if row is None:
            return
        idx = self.proxy.mapFromSource(self.model.index(row, 0))
        if not idx.isValid():
            return
        from PySide6.QtCore import QItemSelectionModel
        flags = QItemSelectionModel.Rows | (QItemSelectionModel.Select if add else QItemSelectionModel.ClearAndSelect)
        self.view.selectionModel().select(idx, flags)
        if not add:     # the cursor only: setCurrentIndex would toggle the row off while Ctrl is down
            self.view.selectionModel().setCurrentIndex(idx, QItemSelectionModel.NoUpdate)
        self.view.scrollTo(idx, QAbstractItemView.PositionAtCenter)

    # --- writing
    def write(self, tracks, changes=None, cover=None):
        """Tags and/or a cover for the songs and their phone copies. A few songs are written at once; many
        run as a job (with progress and Cancel)."""
        changes = changes or {}
        lib, opus = SETTINGS.library, SETTINGS.opus
        follower = SETTINGS["role"] == "follower"
        mime = tags.image_mime(cover) if cover else None

        log = undo.log()
        before = {}

        def one(t):
            if changes:
                old = dict(t.tags)
                before[t.path] = old
                organize.save_tags(t.path, changes, lib, opus)
                if follower:
                    self.win.follower.record_tag_edit(t.path, old, changes)
            if cover:
                tags.set_picture(t.path, cover, mime)
                try:
                    copy = export_path_for(t.path, lib, opus)
                except ValueError:
                    copy = None
                if copy and copy.exists() and copy != t.path:
                    tags.set_picture(copy, cover, mime)

        what = ", ".join(tags.FIELD_LABELS[k].lower() for k in changes) + (" and cover" if changes and cover
                                                                            else "cover" if cover else "")
        whose = f"“{tracks[0].title}”" if len(tracks) == 1 else plural(len(tracks), "song")
        title = f"Changed the {what} of {whose}"

        def note(old_covers):
            entries = []
            if changes and before:
                entries.append(log.tags(title, before, changes))
            if cover and old_covers:
                entries.append(log.add("cover", title, *old_covers))
            entries = [e for e in entries if e]
            if len(entries) == 2:               # one change for the toast: undo both together
                log.link(*entries)
            return entries[0] if entries else None
        if len(tracks) <= QUICK and not self.jobs.busy:
            if not EXCLUSIVE.acquire(blocking=False):
                QMessageBox.information(self, "Busy", "A job is running. Save when it's finished.")
                return
            errors = []
            try:
                old_covers = log.covers_before([t.path for t in tracks]) if cover else None
                for t in tracks:
                    try:
                        one(t)
                    except Exception as e:
                        errors.append(f"{t.path.name}: {e}")
            finally:
                EXCLUSIVE.release()
            self.covers.forget([t.path for t in tracks]) if cover else None
            self.store.reread([t.path for t in tracks])
            self.panel.show_tracks(self.panel.tracks)
            entry = note(old_covers)
            if errors:
                QMessageBox.warning(self, "Not everything was saved", "\n".join(errors[:10]))
            self.win.changed(entry, title)
            return

        def job(ctx):
            old_covers = log.covers_before([t.path for t in tracks]) if cover else None
            try:
                for i, t in enumerate(tracks, 1):
                    ctx.check()
                    try:
                        one(t)
                    except Exception as e:
                        ctx.log(f"  {t.path.name}: {e}", "error")
                    ctx.progress(i, len(tracks), f"Saving {i} / {len(tracks)}")
                ctx.log(f"Saved the {what} of {plural(len(tracks), 'song')}.", "ok")
            finally:                            # what was written before a Cancel can be undone too
                self._entry = note(old_covers)
            return [t.path for t in tracks]

        def done(paths):
            self.covers.forget([t.path for t in tracks])
            self.store.reread([t.path for t in tracks])
            self.panel.show_tracks(self.panel.tracks)
            self.win.changed(self._entry, title)

        self.jobs.start("Saving tags" if changes else "Saving the cover", job, log=self.log, on_done=done)

    def write_lyrics(self, track, text):
        if not EXCLUSIVE.acquire(blocking=False):
            QMessageBox.information(self, "Busy", "A job is running. Save the lyrics when it's finished.")
            return
        try:
            old, _ = lyrics.load(track.path)
            snap = undo.snapshot_lyrics(track.path)
            if old.strip():
                lyrics.backup(track.path, old, SETTINGS.library)
            lyrics.save(track.path, text, SETTINGS.get("lyrics_save", "embed"), SETTINGS.library, SETTINGS.opus)
            if SETTINGS["role"] == "follower":
                self.win.follower.record_tag_edit(track.path, {"lyrics": old}, {"lyrics": text})
        except Exception as e:
            QMessageBox.warning(self, "Lyrics", f"Couldn't save the lyrics:\n{e}")
            return
        finally:
            EXCLUSIVE.release()
        self.store.reread([track.path])
        self.panel.show_tracks(self.panel.tracks)
        title = f"Changed the lyrics of “{track.title}”" if text.strip() else f"Removed the lyrics of “{track.title}”"
        self.win.changed(undo.log().add("lyrics", title, [snap]))

    def rename(self):
        dlg = RenameDialog(self, self.selected(), self.store.tracks)
        if dlg.exec() != QDialog.Accepted or not dlg.moves:
            return
        SETTINGS["rename_template"] = dlg.template.currentText()
        SETTINGS.save()
        def done(moved):
            self.store.reload()
            if moved:
                self.win.changed(undo.log().moves(f"Renamed {plural(len(moved), 'song')}", moved))

        self.jobs.start("Renaming", organize.apply_moves, dlg.moves, False, SETTINGS.library, SETTINGS.opus,
                        log=self.log, on_done=done)

    def parse(self):
        dlg = ParseDialog(self, self.selected(), self.store.tracks)
        if dlg.exec() != QDialog.Accepted or not dlg.changes:
            return
        changes = dlg.changes
        lib, opus = SETTINGS.library, SETTINGS.opus
        follower = SETTINGS["role"] == "follower"

        before = []

        def job(ctx):
            for i, (t, diff) in enumerate(changes, 1):
                ctx.check()
                try:
                    old = dict(t.tags)
                    organize.save_tags(t.path, diff, lib, opus)
                    before.append({"path": str(t.path), "old": {k: old.get(k, "") for k in diff}})
                    if follower:
                        self.win.follower.record_tag_edit(t.path, old, diff)
                except Exception as e:
                    ctx.log(f"  {t.path.name}: {e}", "error")
                ctx.progress(i, len(changes))
            ctx.log(f"Updated tags of {plural(len(changes), 'file')}.", "ok")
            return [t.path for t, _ in changes]

        def done(paths):
            self.store.reread(paths or [])
            self.win.changed(undo.log().add("tags", f"Tags from file names for {plural(len(before), 'song')}",
                                            before))

        self.jobs.start("Tags from names", job, log=self.log, on_done=done)

    def _find_covers(self):
        from .enhance import EnhancePage
        self.win.page(EnhancePage).fetch()

    def _make_copies(self):
        from .convert import ConvertPage
        self.win.page(ConvertPage).run()

    def _add_music(self):
        self.win.adder.menu(self.add_btn)
