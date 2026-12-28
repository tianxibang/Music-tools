"""Lyrics editor: plain lyrics, syncing them to the song line by line or word by word, duets and ad-libs,
and looking lyrics up online for many songs at once."""

from PySide6.QtCore import QEvent, QRectF, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QAbstractSpinBox, QApplication, QButtonGroup, QComboBox, QDialog,
                               QDoubleSpinBox, QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QLineEdit, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QStyle,
                               QStyledItemDelegate, QTableView, QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout,
                               QWidget, QWidgetAction)

from ...core import lyrics, tags, undo
from ...core.jobs import EXCLUSIVE
from ...core.util import SETTINGS, human_duration, plural
from .. import audio, icons, theme
from ..lyrics_dialogs import BulkDialog, FilesDialog, OnlineDialog, ReviewTab
from ..lyrics_widgets import ADLIB, MIN_LINE, MIN_WORD, VOICE_NAMES, Preview, Timeline, adlib_end, voice_colors
from ..main_window import Page
from ..widgets import Toggle, TrackFilter, TrackModel, button, hbox, label, search_box, selected_tracks, vbox
from .library import CoverCache, Segmented, _rounded

FILTERS = [("all", "All songs"), ("none", "Without lyrics"), ("unsynced", "Not synced yet"), ("synced", "Synced"),
           ("instrumental", "Instrumental")]
SPEEDS = [(1.0, "1×"), (0.75, "0.75×"), (0.5, "0.5×"), (0.25, "0.25×")]
KEYS_SHORT = ("<b>Space</b> play/pause · <b>Enter</b> next line starts · <b>E</b> line ends (instrumental) · "
              "<b>↑</b> back · <b>[ ]</b> start / end at the playhead · drag blocks and edges on the timeline · "
              "<u>more…</u>")
KEYS = ("<b>Space</b> play/pause · <b>Enter</b> the next line (word) starts now · <b>E</b> the line ends now "
        "(instrumental) · <b>↑</b> back one · <b>← →</b> 2 s (Shift: 0.1 s) · <b>[ ]</b> set the selected line's "
        "start / end to the playhead · <b>Del</b> clear its times · <b>V</b> change its singer · <b>A</b> add an "
        "ad-lib at the playhead · <b>Ctrl+Z</b> undo<br>"
        "Timeline: drag blocks or their edges · <b>Shift</b>+drag moves all later lines too · <b>Ctrl</b>+drag "
        "where two lines (or words) touch ends the first one early · <b>Ctrl</b>+wheel zooms · double-click plays · "
        "right-click for singers and ad-libs")
KEYS_SHEET = ("<table cellspacing='0' cellpadding='3'>" + "".join(
    f"<tr><td style='padding-right:24px'>{what}</td><td align='right'><b>{key}</b></td></tr>" for what, key in (
        ("The next line (word) starts now", "Enter"), ("The line ends now (instrumental part)", "E"),
        ("Back a line", "↑"), ("Play / pause", "Space"), ("Back / forward 2 s", "← →"), ("… 0.1 s", "Shift ← →"),
        ("Selected line starts / ends at the playhead", "[  ]"), ("Clear its times", "Delete"),
        ("Who sings it", "V"), ("Add an ad-lib at the playhead", "A"), ("Zoom the timeline", "+  −"),
        ("Undo / redo", "Ctrl Z · Ctrl Y"), ("Save", "Ctrl S"))) + "</table>"
    "<p>Timeline: drag blocks or their edges · <b>Shift</b>+drag moves all later lines too · <b>Ctrl</b>+drag where "
    "two lines (or words) touch ends the first one early · <b>Ctrl</b>+wheel zooms · double-click plays · "
    "right-click for singers and ad-libs</p>")
VOICE_CYCLE = ["", "v1", "v2"]
PILLS = {"": ("None", "RAISED", "MUTED"), "plain": ("Text only", "WARN_SOFT", "WARN"),
         "lines": ("Synced", "OK_SOFT", "OK"), "words": ("By word", "OK_SOFT", "OK"),
         "instrumental": ("Instrumental", "RAISED", "ACCENT_SOFT_TEXT")}


def _summary(counts):
    return " · ".join(f"{n} {lyrics.OUTCOMES[k].lower()}" for k, n in counts.items() if k in lyrics.OUTCOMES and n)


class LyricsModel(TrackModel):
    def __init__(self):
        super().__init__([("title", "Title"), ("artist", "Artist"), ("lyrics", "Lyrics")])

    def value(self, t, key):
        if key == "lyrics":
            return lyrics.KIND_LABELS[t.lyrics]
        return super().value(t, key)

    def data(self, index, role=Qt.DisplayRole):
        if index.isValid() and self.columns[index.column()][0] == "lyrics":
            t = self.tracks[index.row()]
            if role == Qt.ForegroundRole:
                return QColor({"words": theme.OK, "lines": theme.OK, "plain": theme.MUTED,
                               "instrumental": theme.MUTED}.get(t.lyrics, theme.FAINT))
            if role == Qt.UserRole:
                return lyrics._RANK[t.lyrics]
        return super().data(index, role)


class SongRow(QStyledItemDelegate):
    """A song in the list: its cover, title and artist, and how far its lyrics are as a pill."""

    def __init__(self, view, covers):
        super().__init__(view)
        self.view, self.covers = view, covers

    def paint(self, p, option, index):
        proxy = index.model()
        t = proxy.sourceModel().tracks[proxy.mapToSource(index).row()]
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(option.rect).adjusted(0, 1, 0, -1)
        if option.state & QStyle.State_Selected or option.state & QStyle.State_MouseOver:
            path = QPainterPath()
            path.addRoundedRect(r, 11, 11)
            p.fillPath(path, theme.qcolor(theme.ACCENT_SOFT if option.state & QStyle.State_Selected else theme.HOVER))
        box = QRectF(r.left() + 10, r.center().y() - 15, 30, 30)
        clip = QPainterPath()
        clip.addRoundedRect(box, 8, 8)
        p.setClipPath(clip)
        pm = self.covers.get(t.path) if t.has_art else None
        if isinstance(pm, QPixmap) and not pm.isNull():
            p.drawPixmap(box.toRect(), pm)
        else:
            p.fillRect(box, theme.qcolor(theme.RAISED))
            p.drawPixmap(int(box.center().x() - 7), int(box.center().y() - 7), icons.pixmap("music", theme.FAINT, 14))
        p.setClipping(False)
        text, bg, fg = PILLS.get(t.lyrics, PILLS[""])
        p.setFont(theme.font("tiny", 600))
        pw = p.fontMetrics().horizontalAdvance(text) + 16
        pill = QRectF(r.right() - pw - 8, r.center().y() - 10, pw, 20)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.qcolor(getattr(theme, bg), theme.CARD))
        p.drawRoundedRect(pill, 10, 10)
        p.setPen(theme.qcolor(getattr(theme, fg)))
        p.drawText(pill, Qt.AlignCenter, text)
        x, w = box.right() + 10, pill.left() - box.right() - 18
        p.setFont(theme.font("small", 600))
        p.setPen(theme.qcolor(theme.TEXT))
        p.drawText(QRectF(x, r.top() + 6, w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(t.title, Qt.ElideRight, int(w)))
        p.setFont(theme.font("tiny"))
        p.setPen(theme.qcolor(theme.MUTED))
        p.drawText(QRectF(x, r.top() + 24, w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   p.fontMetrics().elidedText(t.artist, Qt.ElideRight, int(w)))
        p.restore()

    def sizeHint(self, option, index):
        return QSize(200, 50)


class SongList(QTableView):
    def __init__(self, proxy, covers):
        super().__init__()
        self.setObjectName("songList")
        self.setModel(proxy)
        self.setItemDelegate(SongRow(self, covers))
        self.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.setSelectionMode(QAbstractItemView.SingleSelection)
        self.setShowGrid(False)
        self.setMouseTracking(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.horizontalHeader().hide()
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(50)
        self.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.setColumnHidden(1, True)
        self.setColumnHidden(2, True)
        self.setSortingEnabled(True)
        self.sortByColumn(1, Qt.AscendingOrder)       # by artist


class LyricsFilter(TrackFilter):
    def __init__(self):
        super().__init__()
        self.kind = "all"

    def set_kind(self, kind):
        self.kind = kind
        self.invalidateFilter()

    def filterAcceptsRow(self, row, parent):
        t = self.sourceModel().tracks[row]
        ok = {"all": True, "none": not t.lyrics, "unsynced": t.lyrics in ("", "plain"),
              "synced": t.lyrics in ("lines", "words"), "instrumental": t.lyrics == "instrumental"}[self.kind]
        return ok and super().filterAcceptsRow(row, parent)


class LyricsText(QPlainTextEdit):
    """The text editor; pasting an .lrc keeps its timings."""
    lrcPasted = Signal(str)

    def insertFromMimeData(self, source):
        text = source.text()
        if lyrics.is_lrc(text) and not self.toPlainText().strip():
            self.lrcPasted.emit(text)
            return
        super().insertFromMimeData(source)


class LyricsPage(Page):
    title = "Lyrics"
    subtitle = "Write lyrics, look them up online, and sync them to the song line by line or word by word."
    icon = "mic"
    scroll = False

    def __init__(self, win):
        super().__init__(win)
        self.player = audio.Player(self)
        self.track = None
        self.song = None
        self.doc = lyrics.Lyrics()
        self._last = self.doc.copy()      # the doc as of the last undo step
        self.loaded_text = ""
        self.undo_stack, self.redo_stack = [], []
        self.cursor = self.wcursor = 0    # the next line (and word) to tap
        self._rows = []                   # table rows: (line, ad-lib or None)
        self._token = 0
        self._current_row = -1
        self._updating = False

        # --- left: the songs
        self.search = search_box("Search songs…")
        self.search.setMinimumWidth(0)
        self.filter = QComboBox()                 # the chips below choose; this keeps the value
        for key, text in FILTERS:
            self.filter.addItem(text, key)
        keys = [k for k, _ in FILTERS]
        self.filter.setCurrentIndex(keys.index(SETTINGS["lyrics_filter"]) if SETTINGS["lyrics_filter"] in keys else 0)
        self.filter.hide()
        self.count = label("", "muted")
        self.bulk_btn = button("Find for many songs…", "soft", "search",
                               tip="Look up lyrics online for the songs in the list and save the sure matches")
        self.bulk_btn.clicked.connect(self.find_many)
        self.files_btn = button("Lyrics files…", icon="folder",
                                tip="Move lyrics out of the music files into .lrc files, or the other way round")
        self.files_btn.clicked.connect(self.move_files)
        self.files_btn.hide()                     # in the More… menu
        self.lock(self.bulk_btn, self.files_btn)

        self.model = LyricsModel()
        self.proxy = LyricsFilter()
        self.proxy.setSourceModel(self.model)
        self.covers = CoverCache()
        self.covers.loaded.connect(lambda _p: self.view.viewport().update())
        self.view = SongList(self.proxy, self.covers)
        self.view.selectionModel().selectionChanged.connect(self._track_selected)
        self.search.textChanged.connect(self._filter)
        self.filter.currentIndexChanged.connect(self._filter)

        left = QFrame()
        left.setObjectName("lyricsSongs")
        left.setFixedWidth(290)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(14, 22, 14, 10)
        ll.setSpacing(10)
        title_row = QHBoxLayout()
        title_row.addWidget(label("Lyrics", "pageTitle"))
        title_row.addStretch(1)
        title_row.addWidget(self.count, 0, Qt.AlignBottom)
        reload_btn = button("", "ghost", "refresh", "Read the library folder again")
        reload_btn.clicked.connect(self.store.reload)
        title_row.addWidget(reload_btn)
        ll.addLayout(title_row)
        ll.addWidget(self.search)
        self.chip_group = QButtonGroup(self)
        self.chips = {}

        def chip(key, text):
            b = QPushButton(text)
            b.setProperty("kind", "chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False: self._pick_filter(key))
            self.chip_group.addButton(b)
            self.chips[key] = b
            return b
        # two tabs: the songs, and the lyrics found online for many songs at once (to check, or undo)
        self.source = Segmented(["Songs", "Found online"])
        self.source.changed.connect(lambda i: self.pages.setCurrentIndex(i))
        self.source.setFocusPolicy(Qt.NoFocus)
        ll.insertWidget(1, self.source)
        for keys_ in ((("all", "All"), ("none", "None yet"), ("synced", "Synced")),
                      (("unsynced", "Not synced"), ("instrumental", "Instrumental"))):
            r = QHBoxLayout()
            r.setSpacing(6)
            for key, text in keys_:
                r.addWidget(chip(key, text))
            r.addStretch(1)
            ll.addLayout(r)
        ll.addWidget(self.bulk_btn)
        ll.addWidget(self.view, 1)

        # --- right: the editor, or the songs found online to check
        self.review = ReviewTab(self.jobs)
        self.review.openSong.connect(self.open_path)
        self.review.saveText.connect(self._save_from_review)
        self.pages = QTabWidget()
        self.pages.tabBar().hide()
        self.pages.setDocumentMode(True)
        self.pages.addTab(self._editor(), "Editor")
        self.pages.addTab(self.review, "")
        self._review_title()

        row = QHBoxLayout()
        row.setSpacing(0)
        row.addWidget(left)
        row.addWidget(self.pages, 1)
        # this page fills the window edge to edge: the song column is a column of its own
        self.body.setContentsMargins(0, 0, 0, 0)
        for i in range(self.body.count()):
            w = self.body.itemAt(i).widget()
            if w is not None:
                w.hide()
        self.add(row, 1)
        self.pages.currentChanged.connect(lambda _i: self._show_filter_chip())
        theme._notifier().changed.connect(self._restyle)
        self._show_filter_chip()

        self.timer = QTimer(self, interval=33, timeout=self._tick)
        self.player.stateChanged.connect(self._play_state)
        self.store.changed.connect(self._reload)
        self.store.updated.connect(self.model.refresh_rows)
        self._set_track(None)

    # ------------------------------------------------------------------ layout

    def _editor(self):
        panel = QWidget()
        lay = QVBoxLayout(panel)
        lay.setContentsMargins(28, 22, 24, 16)
        lay.setSpacing(14)

        # the song, and what to do with its lyrics
        self.art = QLabel()
        self.art.setFixedSize(56, 56)
        self.song_title = label("Pick a song", "panelTitle")
        self.song_sub = label("", "muted")
        for lab in (self.song_title, self.song_sub):     # long titles mustn't widen the editor
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.online_btn = button("Find online…", "soft", "search", "Look the lyrics up on LRCLIB")
        self.online_btn.clicked.connect(self.find_online)
        self.publish_btn = button("Share…", "soft", "up", "Publish these lyrics on LRCLIB, so everyone (and every "
                                  "app that uses LRCLIB) can find them")
        self.publish_btn.clicked.connect(self.publish)
        self.instrumental = Toggle("Instrumental")
        self.instrumental.setToolTip("A song without words: it's marked as such ([instrumental:true]) instead of "
                                     "counting as missing lyrics")
        self.instrumental.toggled.connect(self._instrumental_toggled)
        self.save_mode = QComboBox()              # chosen in the More… menu
        for key, text in lyrics.SAVE_MODES.items():
            self.save_mode.addItem(text, key)
        self.save_mode.setCurrentIndex(max(0, list(lyrics.SAVE_MODES).index(SETTINGS.get("lyrics_save", "embed"))))
        self.save_mode.currentIndexChanged.connect(self._save_mode_changed)
        self.save_mode.hide()
        self.remove_btn = button("Remove", "danger", "trash", "Delete this song's lyrics")
        self.remove_btn.clicked.connect(self.remove)
        self.remove_btn.hide()                    # in the More… menu
        self.more_btn = button("More…", "ghost")
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(self._fill_more)
        self.more_btn.setMenu(self.more_menu)
        self.save_btn = button("Save", "primary", "check", "Save (Ctrl S)")
        self.save_btn.clicked.connect(self.save)
        QShortcut(QKeySequence("Ctrl+S"), self, self.save)
        head = QHBoxLayout()
        head.setSpacing(10)
        head.addWidget(self.art)
        head.addSpacing(4)
        head.addLayout(vbox(self.song_title, self.song_sub, spacing=2), 1)
        for w in (self.online_btn, self.publish_btn, self.instrumental, self.more_btn, self.save_btn):
            head.addWidget(w)
        lay.addLayout(head)

        # how: sync, edit the text, or the LRC itself
        self.mode_seg = Segmented(["Sync", "Edit text", "LRC"], on_page=True)
        self.mode_seg.changed.connect(lambda i: self.tabs.setCurrentIndex((1, 0, 2)[i]))
        self.mode = QComboBox()                   # the grain segment chooses; this keeps the value
        self.mode.addItem("Line by line", False)
        self.mode.addItem("Word by word", True)
        self.mode.currentIndexChanged.connect(self._mode_changed)
        self.mode.hide()
        self.grain = Segmented(["Line by line", "Word by word"], on_page=True)
        self.grain.setToolTip("Line by line: Enter times the next line. Word by word: Enter times the next word, "
                              "for karaoke-style lyrics.")
        self.grain.changed.connect(self.mode.setCurrentIndex)
        self.mode_hint = label("", "muted")
        self.mode_hint.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)     # never squeezes the switches
        self.preview_btn = button("Preview", "ghost", "eye", "Show how players show the lyrics")
        self.preview_btn.setCheckable(True)
        self.preview_btn.setChecked(SETTINGS.get("lyrics_preview", True))
        self.preview_btn.toggled.connect(self._preview_toggled)
        keys_btn = button("?", "ghost", tip="Keyboard shortcuts")
        keys_menu = QMenu(self)
        keys_box = QWidgetAction(keys_menu)
        sheet = label(KEYS_SHEET)
        sheet.setContentsMargins(14, 10, 14, 10)
        keys_box.setDefaultWidget(sheet)
        keys_menu.addAction(keys_box)
        keys_btn.setMenu(keys_menu)
        for w in (self.mode_seg, self.grain, self.preview_btn, keys_btn, self.more_btn):
            w.setFocusPolicy(Qt.NoFocus)
        for b in self.mode_seg.group.buttons() + self.grain.group.buttons():
            b.setFocusPolicy(Qt.NoFocus)
        sync = self._sync_tab()                   # makes undo/redo, which sit in this row
        mode_row = hbox(self.mode_seg, self.grain, 8, self.mode_hint, self.undo_btn, self.redo_btn, 8,
                        self.preview_btn, keys_btn)
        mode_row.setStretchFactor(self.mode_hint, 1)
        lay.addLayout(mode_row)

        self.tabs = QTabWidget()
        self.tabs.tabBar().hide()
        self.tabs.setDocumentMode(True)
        self.text = LyricsText()
        self.text.setPlaceholderText("Type or paste the lyrics here, one line per lyric line.\n\n"
                                     "Pasting an .lrc file keeps its timings. Then sync them in Sync.")
        f = QFont(self.text.font())
        f.setPointSizeF(12)
        self.text.setFont(f)
        self.text.setObjectName("lyricsText")
        self.text.textChanged.connect(lambda: self._text_timer.start() if not self._updating else None)
        self.text.lrcPasted.connect(lambda t: self._replace_doc(lyrics.parse(t)))
        self._text_timer = QTimer(self, singleShot=True, interval=350, timeout=self._text_edited)
        self.tabs.addTab(self.text, "Text")
        self.tabs.addTab(sync, "Sync")
        self.lrc = QPlainTextEdit()
        self.lrc.setFont(theme.mono_font())
        self.lrc.setObjectName("lyricsText")
        self.lrc.setPlaceholderText("The lyrics as they're saved (LRC). You can edit them here too.")
        self.lrc.textChanged.connect(lambda: self._lrc_timer.start() if not self._updating else None)
        self._lrc_timer = QTimer(self, singleShot=True, interval=500, timeout=self._lrc_edited)
        self.tabs.addTab(self.lrc, "LRC")
        self.tabs.currentChanged.connect(self._tab_changed)
        self.tabs.currentChanged.connect(self._show_mode)
        lay.addWidget(self.tabs, 1)
        self._show_mode(self.tabs.currentIndex())
        return panel

    def _sync_tab(self):
        tab = QWidget()
        tab.setFocusPolicy(Qt.StrongFocus)
        self.sync_tab = tab
        self.play_btn = QPushButton()
        self.play_btn.setObjectName("playButton")
        self.play_btn.setFixedSize(40, 40)
        self.play_btn.setCursor(Qt.PointingHandCursor)
        self.play_btn.setToolTip("Play / pause (Space)")
        icons.bind(self.play_btn, "play", "BG", size=16)
        self.play_btn.clicked.connect(self.toggle_play)
        self.time_label = label("00:00.00 / 00:00.00", "muted")
        f = theme.mono_font()
        f.setPointSizeF(theme.SIZE["small"])
        self.time_label.setFont(f)
        self.time_label.setMinimumWidth(self.time_label.fontMetrics().horizontalAdvance("000:00.00 / 000:00.00"))
        self.tap_btn = button("Line starts now", "primary", tip="The next line starts now (Enter)")
        self.tap_btn.clicked.connect(self.tap)
        self.tap_end_btn = button("Ends now", "soft", tip="The line ends now, before an instrumental part (E)")
        self.tap_end_btn.clicked.connect(self.tap_end)
        back = button("↑", "ghost", tip="Back a line (↑)")
        back.clicked.connect(self.tap_back)
        self.speed = QComboBox()
        for rate, text in SPEEDS:
            self.speed.addItem(text, rate)
        self.speed.setToolTip("Playback speed. Slower makes tapping easier; the pitch stays the same.")
        self.speed.currentIndexChanged.connect(lambda: self.player.set_rate(self.speed.currentData()))
        self.speed.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.delay = QDoubleSpinBox()
        self.delay.setRange(0, 1)
        self.delay.setSingleStep(0.05)
        self.delay.setDecimals(2)
        self.delay.setPrefix("Delay ")
        self.delay.setSuffix(" s")
        self.delay.setValue(float(SETTINGS.get("lyrics_tap_offset", 0.0)))
        self.delay.setToolTip("Tap delay: taps are moved this much earlier, to make up for your reaction time")
        self.delay.valueChanged.connect(self._delay_changed)
        self.delay.editingFinished.connect(lambda: self.sync_tab.setFocus())
        self.undo_btn = button("", "ghost", "undo", "Undo (Ctrl+Z)")
        self.undo_btn.clicked.connect(self.undo)
        self.redo_btn = button("", "ghost", "redo", "Redo (Ctrl+Shift+Z)")
        self.redo_btn.clicked.connect(self.redo)
        zoom_out = button("−", "ghost", tip="Zoom out (− or Ctrl+wheel)")
        zoom_in = button("+", "ghost", tip="Zoom in (+ or Ctrl+wheel)")
        for w in (self.play_btn, self.tap_btn, self.tap_end_btn, back, self.speed, self.undo_btn, self.redo_btn,
                  zoom_out, zoom_in):
            w.setFocusPolicy(Qt.NoFocus)

        self.preview = Preview()
        self.preview.setFixedWidth(280)
        self.preview.setVisible(self.preview_btn.isChecked())
        self.table = QTableWidget(0, 5)
        self.table.setObjectName("linesTable")
        self.table.setHorizontalHeaderLabels(["", "Start", "End", "Singer", "Line"])
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setFrameShape(QFrame.NoFrame)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.EditKeyPressed)
        self.table.verticalHeader().setDefaultSectionSize(34)
        self.table.setContextMenuPolicy(Qt.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._table_menu)
        self.table.horizontalHeaderItem(3).setToolTip("Who sings the line, for duets: 1, 2 or empty. Press V to "
                                                      "change it.")
        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(4, QHeaderView.Stretch)
        hdr.setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for c, w in ((0, 26), (1, 92), (2, 92), (3, 54)):
            self.table.setColumnWidth(c, w)
        self.table.itemChanged.connect(self._cell_edited)
        self.table.itemSelectionChanged.connect(self._row_selected)
        self.table.cellClicked.connect(self._row_clicked)

        self.timeline = Timeline(self.player)
        self.timeline.edited.connect(self.commit)
        self.timeline.lineClicked.connect(self._timeline_clicked)
        self.timeline.playFrom.connect(lambda t: self.player.play(t))
        self.timeline.addAdlib.connect(self.add_adlib)
        zoom_out.clicked.connect(lambda: self.timeline.zoom(1 / 1.5))
        zoom_in.clicked.connect(lambda: self.timeline.zoom(1.5))
        self.status = label("", "muted")

        player = QFrame()
        player.setObjectName("card")
        pl = QVBoxLayout(player)
        pl.setContentsMargins(16, 12, 16, 12)
        pl.setSpacing(8)
        pl.addWidget(self.timeline)
        pl.addWidget(self.timeline.scrollbar)
        zoom = hbox(zoom_out, zoom_in, spacing=0)
        pl.addLayout(hbox(self.play_btn, self.time_label, 8, self.tap_btn, self.tap_end_btn, back, None,
                          self.speed, self.delay, 8, zoom, spacing=8))
        lines = hbox(self.table, self.preview, spacing=16)
        tab.setLayout(vbox(lines, hbox(self.status, None), player, spacing=10, margins=(0, 4, 0, 0)))
        return tab

    # ------------------------------------------------------------------ the new layout's controls

    def _pick_filter(self, key):
        self.filter.setCurrentIndex([k for k, _ in FILTERS].index(key))
        self._show_filter_chip()

    def _show_filter_chip(self):
        self.chips[self.filter.currentData()].setChecked(True)
        self.source.group.button(self.pages.currentIndex()).setChecked(True)

    def _show_mode(self, i):
        sync = i == 1
        self.mode_seg.group.button({1: 0, 0: 1, 2: 2}[i]).setChecked(True)
        self.grain.setVisible(sync)
        self.preview_btn.setVisible(sync)
        words = bool(self.mode.currentData())
        self.grain.group.button(int(words)).setChecked(True)
        self.mode_hint.setText({0: "Fix typos or paste new lyrics. Lines you don't change keep their times.",
                                2: "The lyrics as they're saved. Edit with care."}.get(
            i, "Press Enter as each word starts." if words else "Press Enter as each line starts."))
        self.tap_btn.setText(("Word" if words else "Line") + " starts now")
        self.tap_btn.setToolTip(f"The next {'word' if words else 'line'} starts now (Enter)")

    def _restyle(self):
        """The line colours are set when the table is filled: fill it again in the new theme's."""
        self._fill_table()
        self.timeline.update()
        self.preview.update()

    def _preview_toggled(self, on):
        self.preview.setVisible(on)
        SETTINGS["lyrics_preview"] = on

    def _fill_more(self):
        m = self.more_menu
        m.clear()
        has = self.track is not None
        for text, fn, ok in (("Shift all times…", self.shift_all, has), ("Clear all times", self.clear_times, has),
                             ("Lyrics files…  (.lrc ↔ in the song)", self.move_files, self.files_btn.isEnabled()),
                             ("Remove this song's lyrics", self.remove, has and self.remove_btn.isEnabled())):
            a = m.addAction(text, fn)
            a.setEnabled(ok)
        m.addSeparator()
        head = m.addAction("Save to")
        head.setEnabled(False)
        for i, (key, text) in enumerate(lyrics.SAVE_MODES.items()):
            a = m.addAction(text, lambda i=i: self.save_mode.setCurrentIndex(i))
            a.setCheckable(True)
            a.setChecked(self.save_mode.currentIndex() == i)

    # ------------------------------------------------------------ track list

    def on_show(self):
        if not self.store.loaded_once:
            self.count.setText("Loading library…")

    def showEvent(self, e):
        # Keys for tapping go to the editor wherever the focus is on this page (the tab bar, a button…)
        QApplication.instance().installEventFilter(self)
        super().showEvent(e)

    def hideEvent(self, e):
        QApplication.instance().removeEventFilter(self)
        self.player.pause()
        super().hideEvent(e)

    def shutdown(self):
        self.player.shutdown()

    def confirm_close(self):
        return self._confirm_discard()

    def _reload(self):
        path = self.track.path if self.track else None
        self.model.set_tracks(self.store.tracks)
        self._filter()
        if path:
            self._select_path(path)

    def _filter(self):
        kind = self.filter.currentData()
        SETTINGS["lyrics_filter"] = kind
        self.proxy.set_kind(kind)
        self.proxy.set_needle(self.search.text())
        shown, total = self.proxy.rowCount(), len(self.model.tracks)
        self.count.setText(f"{total:,} songs" if shown == total else f"{shown:,} of {total:,}")

    def shown_tracks(self):
        return [self.model.tracks[self.proxy.mapToSource(self.proxy.index(r, 0)).row()]
                for r in range(self.proxy.rowCount())]

    def _select_path(self, path):
        for row, t in enumerate(self.model.tracks):
            if t.path == path:
                idx = self.proxy.mapFromSource(self.model.index(row, 0))
                if idx.isValid():
                    self.view.selectionModel().blockSignals(True)
                    self.view.selectRow(idx.row())
                    self.view.selectionModel().blockSignals(False)
                    self.view.scrollTo(idx, QAbstractItemView.PositionAtCenter)
                return t

    def open_path(self, path):
        """Open a song in the editor (from the "Added online" tab)."""
        from pathlib import Path
        path = Path(path)
        track = next((t for t in self.model.tracks if t.path == path), None)
        if track is None:
            QMessageBox.information(self, "Lyrics", "That song isn't in the library any more.")
            return
        if not (self.track and self.track.path == path) and not self._confirm_discard():
            return
        self.search.clear()
        self.filter.setCurrentIndex(0)
        self._select_path(path)
        if not (self.track and self.track.path == path):
            self._set_track(track)
        self.pages.setCurrentIndex(0)

    def _track_selected(self):
        sel = selected_tracks(self.view, self.proxy, self.model)
        new = sel[0] if sel else None
        if new is not None:
            self.pages.setCurrentIndex(0)           # a song picked on "Found online" opens in the editor
        if new is None or (self.track and new.path == self.track.path):
            return      # (filtered out of view: keep editing it)
        if not self._confirm_discard():
            if self.track:
                self._select_path(self.track.path)
            return
        self._set_track(new)

    def _flush(self):
        """Apply typing that's still waiting for its timer."""
        for timer, apply in ((self._text_timer, self._text_edited), (self._lrc_timer, self._lrc_edited)):
            if timer.isActive():
                timer.stop()
                apply()

    def _confirm_discard(self):
        self._flush()
        if not self.dirty:
            return True
        box = QMessageBox(QMessageBox.Question, "Unsaved lyrics",
                          f"Save the lyrics of “{self.track.title}” first?",
                          QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel, self)
        answer = box.exec()
        if answer == QMessageBox.Save:
            return self.save()
        return answer == QMessageBox.Discard

    def _set_track(self, track):
        self.player.stop()
        self.track = track
        self.song = None
        self._token += 1
        self.undo_stack.clear()
        self.redo_stack.clear()
        self.cursor = self.wcursor = 0
        for w in (self.online_btn, self.publish_btn, self.save_btn, self.remove_btn, self.tabs, self.save_mode,
                  self.instrumental):
            w.setEnabled(track is not None)
        if self.publish_btn.text() != "Share…":     # still sharing the previous song
            self.publish_btn.setEnabled(False)
        self.art.setPixmap(_rounded((tags.get_picture(track.path) or (None,))[0] if track else None, 56, 14))
        if track is None:
            self.song_title.setText("Pick a song")
            self.song_sub.setText("Choose a song on the left to write or sync its lyrics.")
            self.loaded_text = ""
            self._replace_doc(lyrics.Lyrics(), undoable=False)
            self.timeline.set_song(None, 0)
            self.timeline.message = "Pick a song to see its waveform."
            return
        self.song_title.setText(track.title)
        text, where = lyrics.load(track.path)
        doc = lyrics.parse(text)
        what = (lyrics.KIND_LABELS[doc.kind] + (" duet" if doc.duet else "") + " lyrics "
                + ("in the music file" if where == "embed" else "in a .lrc file")) if where else "No lyrics yet"
        self.song_sub.setText(f"{track.artist or 'Unknown artist'} · {human_duration(track.duration)} · {what}")
        self._replace_doc(doc, undoable=False)
        self.loaded_text = lyrics.serialize(doc) if text.strip() else ""
        self.cursor = self._first_untimed(doc)
        self.timeline.duration = 0
        self.timeline.message = "Loading the audio…"
        self.timeline.update()
        token, path = self._token, track.path
        self.bg.run(lambda: audio.decode(path), lambda res: self._audio_loaded(token, res))
        if not doc.lines and not doc.instrumental:
            self.tabs.setCurrentIndex(0)
        self._update_title()

    def _audio_loaded(self, token, res):
        if token != self._token:
            return
        if isinstance(res, Exception):
            self.timeline.message = f"Couldn't load the audio: {res}"
            self.timeline.update()
            return
        self.song = res
        self.player.load(res)
        self.timeline.set_song(res.peaks, res.duration)
        self.timeline.zoom(1.0)
        self._tick()

    # ---------------------------------------------------------------- doc state

    @property
    def dirty(self):
        return self.track is not None and lyrics.serialize(self.doc).strip() != self.loaded_text.strip()

    def commit(self, source=None):
        """The doc changed: one undo step. source: the editor it was typed in, which is left alone."""
        self.doc.normalize()
        self.undo_stack.append(self._last)
        del self.undo_stack[:-200]
        self.redo_stack.clear()
        self._last = self.doc.copy()
        self._refresh(source)

    def _replace_doc(self, doc, undoable=True):
        if undoable:
            self.undo_stack.append(self._last)
            self.redo_stack.clear()
        self.doc = doc
        self.doc.normalize()
        self._last = doc.copy()
        if self.mode.currentData():
            for l in doc.lines:
                l.ensure_words()
        self._refresh()

    def undo(self):
        if not self.undo_stack:
            return
        self.redo_stack.append(self._last)
        self._restore(self.undo_stack.pop())

    def redo(self):
        if not self.redo_stack:
            return
        self.undo_stack.append(self._last)
        self._restore(self.redo_stack.pop())

    def _restore(self, doc):
        self.doc = doc
        self._last = doc.copy()
        self.cursor = min(self.cursor, len(doc.lines))
        self.wcursor = 0
        self._refresh()

    def _refresh(self, source=None):
        """Show the doc everywhere."""
        self._updating = True
        if source != "text" and self.text.toPlainText() != self.doc.text():
            self.text.setPlainText(self.doc.text())
        if source != "lrc" and self.tabs.currentIndex() == 2:
            self.lrc.setPlainText(lyrics.serialize(self.doc))
        self.instrumental.blockSignals(True)
        self.instrumental.setChecked(self.doc.instrumental)
        self.instrumental.blockSignals(False)
        self._updating = False
        self.text.setReadOnly(self.doc.instrumental)
        self.text.setPlaceholderText("Marked as instrumental: untick “Instrumental” to write lyrics."
                                     if self.doc.instrumental else
                                     "Type or paste the lyrics here, one line per lyric line.\n\n"
                                     "Pasting an .lrc file keeps its timings. Then sync them in the Sync tab.")
        self.timeline.set_doc(self.doc)
        self._fill_table()
        self.undo_btn.setEnabled(bool(self.undo_stack))
        self.redo_btn.setEnabled(bool(self.redo_stack))
        self._update_title()
        self._tick()

    def _update_title(self):
        if self.track:
            self.song_title.setText(("● " if self.dirty else "") + self.track.title)
            self.save_btn.setEnabled(self.dirty)
            self.remove_btn.setEnabled(bool(self.loaded_text.strip()))

    def _text_edited(self):
        text = self.text.toPlainText()
        if text == self.doc.text():
            return
        self.doc.set_text(text)
        if self.mode.currentData():
            for l in self.doc.lines:
                l.ensure_words()
        self.commit("text")

    def _lrc_edited(self):
        text = self.lrc.toPlainText()
        if text.strip() == lyrics.serialize(self.doc).strip():
            return
        self.doc = lyrics.parse(text)
        self.commit("lrc")

    def _tab_changed(self, i):
        self._flush()
        if i == 2:
            self._updating = True
            self.lrc.setPlainText(lyrics.serialize(self.doc))
            self._updating = False
        elif i == 1:
            self.sync_tab.setFocus()
        if i != 1:
            self.player.pause()

    def _instrumental_toggled(self, on):
        if self._updating:
            return
        if on and self.doc.text().strip() and QMessageBox.question(
                self, "Instrumental", "Mark this song as instrumental? Its lyrics are replaced by the "
                "instrumental mark when you save (Undo brings them back).") != QMessageBox.Yes:
            self.instrumental.blockSignals(True)
            self.instrumental.setChecked(False)
            self.instrumental.blockSignals(False)
            return
        self.doc.instrumental = on
        self.commit()

    def load_settings(self):
        """Show values changed on the Settings page."""
        with QSignalBlocker(self.save_mode), QSignalBlocker(self.delay):
            self.save_mode.setCurrentIndex(list(lyrics.SAVE_MODES).index(SETTINGS["lyrics_save"]))
            self.delay.setValue(SETTINGS["lyrics_tap_offset"])

    def _save_mode_changed(self):
        SETTINGS["lyrics_save"] = self.save_mode.currentData()
        SETTINGS.save()

    def _delay_changed(self, v):
        SETTINGS["lyrics_tap_offset"] = v

    def _mode_changed(self):
        on = bool(self.mode.currentData())
        if on:
            for l in self.doc.lines:
                l.ensure_words()
        self.wcursor = 0
        self.timeline.set_words(on)
        self._fill_table()
        self._say_next()
        self._show_mode(self.tabs.currentIndex())

    # ------------------------------------------------------------------ table

    def _fill_table(self):
        self._updating = True
        self.table.blockSignals(True)
        rows = []
        for l in self.doc.lines:
            rows.append((l, None))
            rows += [(l, b) for b in l.bg]
        self._rows = rows
        self.table.setRowCount(len(rows))
        sel = self.timeline.selected
        selected_row = None
        for r, (l, b) in enumerate(rows):
            item_line = b or l
            end = adlib_end(b) if b is not None and b.start is not None and b.end is None else item_line.end
            cells = ["", lyrics.stamp(item_line.start) if item_line.start is not None else "—",
                     lyrics.stamp(end) if end is not None else "",
                     "" if b is not None else VOICE_NAMES.get(l.voice, l.voice),
                     ("↳  " + b.text) if b is not None else l.text]
            for c, v in enumerate(cells):
                item = self.table.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(r, c, item)
                item.setText(v)
                flags = Qt.ItemIsEnabled | Qt.ItemIsSelectable
                if c and not (c == 3 and b is not None):
                    flags |= Qt.ItemIsEditable
                item.setFlags(flags)
                f = item.font()
                f.setItalic(b is not None)
                item.setFont(f)
                if c in (0, 3):
                    item.setTextAlignment(Qt.AlignCenter)
                if c in (1, 2):
                    has = (item_line.start if c == 1 else item_line.end) is not None
                    item.setForeground(QColor(theme.TEXT if has else theme.FAINT))
                    item.setToolTip("" if c == 1 else "Empty: shown until the next line starts")
                elif c == 3:
                    item.setForeground(QColor(voice_colors(l.voice)[1] if l.voice else theme.FAINT))
                elif c == 4:
                    item.setForeground(QColor(ADLIB[1] if b is not None else theme.TEXT))
            if l is sel and b is None:
                selected_row = r
        if selected_row is not None:
            self.table.selectRow(selected_row)
        self._current_row = -1
        self._mark_rows()
        self.table.blockSignals(False)
        self._updating = False
        empty = "Type or paste the lyrics in the Text tab first."
        if not self.doc.lines:
            self.status.setText("Marked as instrumental." if self.doc.instrumental else empty)
        elif self.status.text() == empty:
            self.status.setText("")

    def _row_of(self, line):
        return next((r for r, (l, b) in enumerate(self._rows) if l is line and b is None), None)

    def _mark_rows(self, current=None):
        """♪ marks the line playing now, › the next one Enter will time."""
        self._skip_headings()
        blocked = self.table.blockSignals(True)
        cursor_line = self.doc.lines[self.cursor] if self.cursor < len(self.doc.lines) else None
        for r, (l, b) in enumerate(self._rows):
            item = self.table.item(r, 0)
            if item is None or b is not None:
                continue
            mark = "♪" if r == current else "›" if l is cursor_line else ""
            item.setText(mark)
            item.setForeground(QColor(theme.ACCENT_HI if r == current else theme.WARN))
            f = self.table.item(r, 4).font()
            f.setBold(r == current)
            self.table.item(r, 4).setFont(f)
        self.table.blockSignals(blocked)

    def _cell_edited(self, item):
        if self._updating:
            return
        r, c = item.row(), item.column()
        if r >= len(self._rows):
            return
        line, b = self._rows[r]
        target = b if b is not None else line
        text = item.text().strip()
        if c == 4:
            text = text.removeprefix("↳").strip() if b is not None else text
            if text == target.text:
                return
            if not text:
                if b is not None:
                    line.bg = [x for x in line.bg if x is not b]
                else:
                    self.doc.lines.remove(line)
            else:
                target.text, target.words = text, []
                if b is None and self.mode.currentData():
                    line.ensure_words()
        elif c == 3:
            v = {"": "", "—": "", "-": "", "0": ""}.get(text, f"v{text}" if text.isdigit() else None)
            if v is None:
                self.status.setText("The singer is a number: 1, 2… (or empty).")
                self._fill_table()
                return
            line.voice = v
        elif c in (1, 2):
            t = None if text in ("", "—") else lyrics.parse_time(text)
            if text not in ("", "—") and t is None:
                self.status.setText(f"“{text}” isn't a time. Use minutes:seconds, like 1:23.45.")
                self._fill_table()
                return
            if c == 1:
                if t is None:
                    target.start = target.end = None
                    target.words = []
                elif target.start is not None:
                    target.shift(t - target.start)       # words (and ad-libs) move along
                else:
                    target.start = t
                    if target.words:
                        target.words[0].start = t
            else:
                if t is not None and target.start is not None and t <= target.start:
                    self.status.setText("It has to end after it starts.")
                    self._fill_table()
                    return
                target.end = t
                if b is not None and b.words:
                    b.words[-1].end = t
        self.commit()

    def _row_selected(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows or self._updating:
            return
        r = rows[0].row()
        if r < len(self._rows):
            line, b = self._rows[r]
            self.timeline.selected = line
            self.cursor, self.wcursor = self.doc.lines.index(line), 0
            self._mark_rows(self._current_row)
            start = (b or line).start
            if start is not None:
                self.timeline.show_time(start, 0.3)
            self.timeline.update()
            self._say_next()

    def _row_clicked(self, r, _col):
        """A click on a line puts the playhead where it starts (playing on from there if it was playing)."""
        if r < len(self._rows):
            line, b = self._rows[r]
            start = (b or line).start
            if start is not None and self.song is not None:
                self.seek(start)

    def _timeline_clicked(self, line):
        r = self._row_of(line)
        if r is None:
            return
        self.table.blockSignals(True)
        self.table.selectRow(r)
        self.table.blockSignals(False)
        self.table.scrollToItem(self.table.item(r, 4))
        self.cursor, self.wcursor = self.doc.lines.index(line), 0
        self._mark_rows(self._current_row)
        self._say_next()

    def _table_menu(self, pos):
        r = self.table.rowAt(pos.y())
        if r < 0 or r >= len(self._rows):
            return
        line, b = self._rows[r]
        menu = QMenu(self)
        if b is not None:
            menu.addAction("Remove this ad-lib", lambda: self._remove_adlib(line, b))
        else:
            singer = menu.addMenu("Sung by")
            for v, name in (("", "Not set"), ("v1", "Singer 1"), ("v2", "Singer 2"), ("v3", "Singer 3")):
                act = singer.addAction(name, lambda v=v: self._set_voice(line, v))
                act.setCheckable(True)
                act.setChecked(line.voice == v)
            menu.addAction("Add an ad-lib at the playhead…", lambda: self.add_adlib(line, self.player.position()))
        menu.exec(self.table.viewport().mapToGlobal(pos))

    def _set_voice(self, line, voice):
        line.voice = voice
        self.commit()

    def _remove_adlib(self, line, b):
        line.bg = [x for x in line.bg if x is not b]
        self.commit()

    def add_adlib(self, line, t):
        """A background vocal / ad-lib going with a line, starting at t."""
        text, ok = QInputDialog.getText(self, "Add an ad-lib", f"Ad-lib with “{line.text}”, starting at "
                                        f"{lyrics.stamp(t)} (e.g. “(yeah)”):")
        if ok and text.strip():
            line.bg.append(lyrics.Line(text.strip(), t))
            line.bg.sort(key=lambda b: b.start if b.start is not None else 1e9)
            self.commit()

    # --------------------------------------------------------------- playback

    def toggle_play(self):
        if self.song:
            self.player.toggle()

    def _play_state(self, playing):
        self.play_btn.setIcon(icons.themed("pause" if playing else "play", "BG", None, 16))
        if playing:
            self.timer.start()
        else:
            self.timer.stop()
            self._tick()

    def _tick(self):
        pos = self.player.position()
        if self.player.playing and pos >= self.player.duration - 0.01:
            self.player.pause()
            pos = self.player.position()
        self.time_label.setText(f"{lyrics.stamp(pos)} / {lyrics.stamp(self.player.duration)}")
        self.timeline.set_playhead(pos, self.player.playing)
        self.preview.set_time(self.doc, pos, self._tap_state())
        current = None
        timed = self.doc.timed()
        for i, l in enumerate(timed):
            if l.start > pos:
                break
            end = l.end_at(timed[i + 1] if i + 1 < len(timed) else None)
            current = self._row_of(l) if end is None or pos < end else None
        if current != self._current_row:
            self._current_row = current
            self._mark_rows(current)
            if current is not None and self.player.playing:
                self.table.scrollToItem(self.table.item(current, 4), QAbstractItemView.PositionAtCenter)

    def seek(self, t):
        self.player.seek(t)
        self._tick()

    # --------------------------------------------------------------- tapping

    def eventFilter(self, obj, e):
        if e.type() != QEvent.KeyPress or self.tabs.currentIndex() != 1 or not self.track \
                or self.pages.currentIndex() != 0 or not self.isVisible():
            return False
        focus = QApplication.focusWidget()
        if QApplication.activeModalWidget() is not None or focus is None or focus.window() is not self.window():
            return False
        if focus is not self and not self.isAncestorOf(focus):
            return False
        if isinstance(focus, (QLineEdit, QAbstractSpinBox, QPlainTextEdit)) \
                or self.table.state() == QAbstractItemView.EditingState:
            return False
        if self._key(e):
            if not self.sync_tab.isAncestorOf(focus) and focus is not self.sync_tab:
                self.sync_tab.setFocus()       # e.g. the tab bar had it: keep the keys coming here
            return True
        return False

    def _key(self, e):
        k, mods = e.key(), e.modifiers()
        ctrl, shift = bool(mods & Qt.ControlModifier), bool(mods & Qt.ShiftModifier)
        if e.isAutoRepeat() and k in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_E, Qt.Key_Space):
            return True                         # holding a key down mustn't tap many lines
        if ctrl and k == Qt.Key_Z:
            self.redo() if shift else self.undo()
        elif ctrl and k == Qt.Key_Y:
            self.redo()
        elif ctrl or mods & Qt.AltModifier:
            return False
        elif k == Qt.Key_Space:
            self.toggle_play()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            self.tap()
        elif k == Qt.Key_E:
            self.tap_end()
        elif k == Qt.Key_Up:
            self.tap_back()
        elif k in (Qt.Key_Left, Qt.Key_Right):
            step = (0.1 if shift else 2.0) * (1 if k == Qt.Key_Right else -1)
            self.seek(self.player.position() + step)
        elif k in (Qt.Key_BracketLeft, Qt.Key_BracketRight):
            self._set_selected("start" if k == Qt.Key_BracketLeft else "end")
        elif k in (Qt.Key_Delete, Qt.Key_Backspace):
            self._clear_selected()
        elif k == Qt.Key_V:
            line = self._selected_line()
            if line is not None:
                self._set_voice(line, VOICE_CYCLE[(VOICE_CYCLE.index(line.voice) + 1) % len(VOICE_CYCLE)]
                                if line.voice in VOICE_CYCLE else "")
        elif k == Qt.Key_A:
            line = self._selected_line()
            if line is not None:
                self.add_adlib(line, self.player.position())
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.timeline.zoom(1.5)
        elif k == Qt.Key_Minus:
            self.timeline.zoom(1 / 1.5)
        else:
            return False
        return True

    def _now(self):
        return max(0.0, self.player.position() - self.delay.value())

    @staticmethod
    def _first_untimed(doc):
        return next((i for i, l in enumerate(doc.lines) if l.start is None and not lyrics.is_heading(l.text)), 0)

    def _skip_headings(self, step=1):
        """Keep the tap cursor off titles like [Chorus]: Enter skips them (step -1: looking back)."""
        lines = self.doc.lines
        while 0 <= self.cursor < len(lines) and lyrics.is_heading(lines[self.cursor].text):
            self.cursor += step
        if self.cursor < 0:
            self.cursor = 0
            self._skip_headings()

    def _tap_state(self):
        return self.cursor, self.wcursor, bool(self.mode.currentData())

    def _say_next(self):
        """Show what the next Enter will time, and keep that line in view."""
        self._skip_headings()
        self.preview.set_time(self.doc, self.player.position(), self._tap_state())
        lines = self.doc.lines
        if self.cursor >= len(lines):
            if lines:
                self.status.setText("Every line has a time. Click a line to tap again from there.")
            return
        line = lines[self.cursor]
        r = self._row_of(line)
        if r is not None:
            self.table.scrollToItem(self.table.item(r, 4), QAbstractItemView.EnsureVisible)
        if self.mode.currentData():
            words = line.ensure_words()
            word = words[min(self.wcursor, len(words) - 1)].text.strip()
            self.next_text = f"Next: “{word}” in “{line.text}”"
        else:
            self.next_text = f"Next: “{line.text}”"

    def _done(self, msg):
        self._say_next()
        self.status.setText(f"{msg}   ·   {getattr(self, 'next_text', '')}".strip(" ·"))

    def tap(self):
        self._skip_headings()
        lines = self.doc.lines
        if self.cursor >= len(lines):
            self.status.setText("Every line has a time. Click a line to tap again from there.")
            return
        t = self._now()
        line = lines[self.cursor]
        if self.mode.currentData() and self.wcursor > 0:
            words = line.ensure_words()
            before = max((w.start for w in words[:self.wcursor] if w.start is not None), default=line.start)
            if t <= before + MIN_WORD:
                self.status.setText("Too soon after the previous word: that tap was skipped.")
                return
            words[self.wcursor].start = t
            for w in words[:self.wcursor]:
                if w.end is not None and w.end > t:
                    w.end = None
            word = words[self.wcursor].text.strip()
            self._advance_word(words)
            self.commit()
            self._done(f"“{word}” at {lyrics.stamp(t)}")
            return
        prev = next((l for l in reversed(lines[:self.cursor]) if l.start is not None), None)
        if prev is not None and t <= prev.start + MIN_LINE:
            self.status.setText("That's before the previous line starts, so the tap was skipped. Press ↑ to go "
                                "back, or click a line.")
            return
        if prev is not None and prev.end is not None and prev.end > t:
            prev.end = None
        for later in lines[self.cursor + 1:]:      # left over from an earlier try: tapped again next
            if later.start is not None and later.start <= t:
                later.start = later.end = None
                for w in later.words:
                    w.start = w.end = None
        if self.mode.currentData():
            words = line.ensure_words()
            old = line.start
            for w in words[1:]:
                w.start = w.end = None
            words[0].end = None
            line.start = words[0].start = t
            for b in line.bg:                      # ad-libs keep their place relative to the line
                if old is not None and b.start is not None:
                    b.shift(t - old)
            if line.end is not None and line.end <= t:
                line.end = None
            self._advance_word(words)
        else:
            if line.start is not None:
                line.shift(t - line.start)          # its words and ad-libs move along
            else:
                line.start = t
                line.words = []
            nxt = next((l for l in lines[self.cursor + 1:] if l.start is not None), None)
            if line.end is not None and (line.end <= t or nxt is not None and line.end > nxt.start):
                line.end = None
            self.cursor += 1
        self.commit()
        self._done(f"“{line.text}” starts at {lyrics.stamp(line.start)}")

    def _advance_word(self, words):
        self.wcursor += 1
        if self.wcursor >= len(words):
            self.cursor += 1
            self.wcursor = 0

    def tap_end(self):
        t = self._now()
        lines = self.doc.lines
        if self.mode.currentData() and self.wcursor > 0:
            target = lines[self.cursor]
            self.cursor += 1
            self.wcursor = 0
        else:
            target = next((l for l in reversed(lines[:self.cursor]) if l.start is not None), None)
        if target is None or target.start is None:
            return
        last = max((w.start for w in target.words if w.start is not None), default=target.start)
        if t <= last + MIN_LINE:
            self.status.setText("That's before the line has started.")
            return
        nxt = next((l for l in lines[lines.index(target) + 1:] if l.start is not None), None)
        if nxt is not None and nxt.start < t:
            self.status.setText("The next line already starts before that.")
            return
        target.end = t
        self.commit()
        self._done(f"“{target.text}” ends at {lyrics.stamp(t)}")

    def tap_back(self):
        if self.mode.currentData() and self.wcursor > 0:
            self.wcursor -= 1
        elif self.cursor > 0:
            self.cursor -= 1      # in word mode the whole line is tapped again
            self._skip_headings(-1)
        line = self.doc.lines[self.cursor] if self.cursor < len(self.doc.lines) else None
        if line is not None and line.start is not None:
            self.seek(max(0.0, line.start - 3))
        self._mark_rows(self._current_row)
        self._say_next()
        self.status.setText(getattr(self, "next_text", ""))

    def _selected_line(self):
        rows = self.table.selectionModel().selectedRows()
        return self._rows[rows[0].row()][0] if rows and rows[0].row() < len(self._rows) else None

    def _set_selected(self, what):
        line = self._selected_line()
        if line is None:
            return
        t = self.player.position()
        if line.start is None:
            if what == "end":
                return
            line.start = t
            self.commit()
            return
        if not self.timeline._set(line, what, t):
            self.status.setText(f"The {what} can't go there: it would overlap the line before or after.")

    def _clear_selected(self):
        line = self._selected_line()
        if line is None or line.start is None:
            return
        line.start = line.end = None
        for w in line.words:
            w.start = w.end = None
        self.commit()

    def shift_all(self):
        if not self.doc.synced:
            return
        secs, ok = QInputDialog.getDouble(self, "Shift all lines", "Seconds (negative: earlier, positive: later)",
                                          0.0, -600, 600, 2)
        if not ok or not secs:
            return
        secs = max(secs, -self.doc.timed()[0].start)
        for l in self.doc.timed():
            l.shift(secs)
        self.commit()

    def clear_times(self):
        if not self.doc.synced or QMessageBox.question(
                self, "Clear times", "Remove every line's timing and start syncing over?") != QMessageBox.Yes:
            return
        self.doc.clear_timings()
        if self.mode.currentData():
            for l in self.doc.lines:
                l.ensure_words()
        self.cursor = self.wcursor = 0
        self.commit()

    # ------------------------------------------------------------------ actions

    def find_online(self):
        if not self.track:
            return
        dlg = OnlineDialog(self, self.bg, self.track)
        if dlg.exec() != QDialog.Accepted or not dlg.text:
            return
        if (self.doc.lines or self.doc.instrumental) and QMessageBox.question(
                self, "Replace lyrics", "Replace the lyrics you have with these?") != QMessageBox.Yes:
            return
        doc = lyrics.parse(dlg.text)
        self._replace_doc(doc)
        self.cursor = self._first_untimed(doc)

    def publish(self):
        """Share the lyrics as they are in the editor on LRCLIB."""
        if not self.track:
            return
        self._flush()
        t = self.track
        missing = [name for name, v in (("title", t.tag("title")), ("artist", t.artist), ("album", t.album)) if not v]
        if missing:
            QMessageBox.information(self, "Share on LRCLIB", f"LRCLIB needs the song's {' and '.join(missing)}. "
                                    "Fill in the tags in the Tag editor first.")
            return
        duration = self.song.duration if self.song else t.duration
        if not 1 <= (duration or 0) <= 3600:
            QMessageBox.information(self, "Share on LRCLIB", "LRCLIB only takes songs between 1 second and an hour "
                                    "long (and the length of this one isn't known yet).")
            return
        if not self.doc.instrumental and not any(not lyrics.is_heading(l.text) for l in self.doc.lines):
            QMessageBox.information(self, "Share on LRCLIB", "There are no lyrics to share. (For a song without "
                                    "words, tick Instrumental first.)")
            return
        try:
            plain, synced = lyrics.for_lrclib(self.doc)
        except ValueError as e:
            QMessageBox.information(self, "Share on LRCLIB", f"Finish syncing first: {e}\n\nOr remove all the times "
                                    "(Clear times) to share them as plain lyrics.")
            return
        what = ("as an instrumental (no lyrics)" if self.doc.instrumental else
                f"synced line by line ({synced.count(chr(10)) + 1} timed lines)" if synced else "as plain lyrics")
        left_out = [x for x, has in (
            ("word timings", self.doc.kind == "words"),
            ("singer marks", self.doc.duet),
            ("ad-libs", any(l.bg for l in self.doc.lines)),
            ("titles like [Chorus]", any(lyrics.is_heading(l.text) for l in self.doc.lines))) if has]
        from html import escape
        msg = (f"<b>{escape(t.title)}</b> · {escape(t.artist)} · {escape(t.album)} · "
               f"{lyrics.stamp(duration)[:5]}<br>Shared {what}."
               + (f"<br>Left out, since LRCLIB doesn't have them: {', '.join(left_out)}." if left_out else "")
               + "<br><br>LRCLIB is public: anyone can download these lyrics, and apps (Poweramp, LRCGET…) "
               "will offer them for this song. <b>They can't be edited or removed afterwards</b>; sharing again "
               "adds a newer version.<br><br>LRCLIB asks for a moment of number crunching instead of an account, "
               "so this can take up to a minute.")
        box = QMessageBox(QMessageBox.Question, "Share on LRCLIB", msg, QMessageBox.Cancel, self)
        box.setTextFormat(Qt.RichText)
        ok = box.addButton("Share", QMessageBox.AcceptRole)
        box.exec()
        if box.clickedButton() is not ok:
            return
        self.publish_btn.setEnabled(False)
        self.publish_btn.setText("Sharing…")
        self.win.statusBar().showMessage(f"Sharing the lyrics of {t.title} on LRCLIB…")
        title, artist, album = t.tag("title"), t.artist, t.album
        self.bg.run(lambda: lyrics.publish_lrclib(title, artist, album, duration, plain, synced),
                    lambda res: self._published(title, res))

    def _published(self, title, res):
        self.publish_btn.setText("Share…")
        self.publish_btn.setEnabled(self.track is not None)
        if isinstance(res, Exception):
            self.win.statusBar().clearMessage()
            QMessageBox.warning(self, "Share on LRCLIB", f"Couldn't share the lyrics of “{title}”:\n{res}")
            return
        self.win.statusBar().showMessage(f"Shared the lyrics of {title} on LRCLIB. Thanks!", 8000)

    def remove(self):
        if not self.track or QMessageBox.question(
                self, "Remove lyrics", f"Delete the lyrics of “{self.track.title}”? This removes them from the "
                "music file and its .lrc file.") != QMessageBox.Yes:
            return
        self._replace_doc(lyrics.Lyrics())
        self.save()

    def _write(self, path, text, old):
        """Save lyrics to a song (and its Opus copy); on a follower they're queued for the main PC too."""
        lyrics.save(path, text, SETTINGS.get("lyrics_save", "embed"), SETTINGS.library, SETTINGS.opus)
        if SETTINGS["role"] == "follower":
            self.win.follower.record_tag_edit(path, {"lyrics": old}, {"lyrics": text})

    def save(self):
        if not self.track:
            return False
        self._flush()
        if not EXCLUSIVE.acquire(blocking=False):
            QMessageBox.information(self, "Busy", "A job is running. Save the lyrics when it's finished.")
            return False
        text = lyrics.serialize(self.doc)
        path = self.track.path
        try:
            snap = undo.snapshot_lyrics(path)
            self._write(path, text, self.loaded_text)
        except Exception as e:
            QMessageBox.warning(self, "Lyrics", f"Couldn't save the lyrics:\n{e}")
            return False
        finally:
            EXCLUSIVE.release()
        self.loaded_text = text
        self.store.reread([path])
        self._update_title()
        kind = lyrics.KIND_LABELS[self.doc.kind].lower()
        title = (f"Saved the lyrics of “{self.track.title}” ({kind})" if self.doc.kind else
                 f"Removed the lyrics of “{self.track.title}”")
        self.win.changed(undo.log().add("lyrics", title, [snap]))
        return True

    def after_undo(self, entry):
        """An undo changed this song's lyrics: show them as they are now (unless there are unsaved edits)."""
        if entry["kind"] == "lyrics" and self.track and not self.dirty and \
                any(i["path"] == str(self.track.path) for i in entry["items"]):
            self._set_track(self.track)

    def _save_from_review(self, path, text, what):
        """"Use this match" / "Undo" in the Added online tab."""
        from pathlib import Path
        path = Path(path)
        if self.track and self.track.path == path and not self._confirm_discard():
            return
        try:
            snap = undo.snapshot_lyrics(path)
            self._write(path, text, lyrics.load(path)[0])
        except Exception as e:
            QMessageBox.warning(self, "Lyrics", f"Couldn't save the lyrics:\n{e}")
            return
        self.store.reread([path])
        if self.track and self.track.path == path:
            self._set_track(self.track)
        self.win.changed(undo.log().add("lyrics", f"{what}: {path.stem}", [snap]))

    def _review_title(self):
        n = self.review.to_check()
        self.pages.setTabText(1, f"Added online ({n} to check)" if n else "Added online")
        if hasattr(self, "source"):
            self.source.group.button(1).setText(f"Found online · {n}" if n else "Found online")
            self.source.setToolTip("Lyrics found online for many songs at once: check them, or undo")

    def find_many(self):
        tracks = self.shown_tracks()
        if not tracks:
            return
        dlg = BulkDialog(self, tracks)
        if dlg.exec() != QDialog.Accepted:
            return
        if not self._confirm_discard():
            return
        want, mode = dlg.want, SETTINGS.get("lyrics_save", "embed")
        lib, opus = SETTINGS.library, SETTINGS.opus
        on_saved = None
        if SETTINGS["role"] == "follower":
            on_saved = lambda p, old, new: self.win.follower.record_tag_edit(p, {"lyrics": old}, {"lyrics": new})  # noqa: E731

        def job(ctx):
            ctx.log(f"Looking up lyrics on LRCLIB for {plural(len(tracks), 'song')}…", "head")
            counts = lyrics.fetch_many(ctx, tracks, want, mode, lib, opus, on_saved=on_saved)
            ctx.log(_summary(counts) or "Nothing to do: the songs already have lyrics.", "ok")
            return counts

        def done(counts):
            self.review.reload()
            self._review_title()
            counts = counts or {}
            if counts.get("stopped") or counts.get(lyrics.FAILED):
                self.review.filter.setCurrentIndex(1)       # everything, so the failed ones show
                QMessageBox.warning(self, "Finding lyrics",
                                    (f"Stopped early: {counts['stopped']}\n\n" if counts.get("stopped") else "")
                                    + f"{_summary(counts)}.\n\nSongs that couldn't be looked up are listed as "
                                    "“Couldn't look up” in the Added online tab, with the reason; they're tried "
                                    "again next time.")
            self.store.reread([t.path for t in tracks])
            if self.track and any(t.path == self.track.path for t in tracks) and not self.dirty:
                self._set_track(self.track)

        self.pages.setCurrentIndex(1)
        self.jobs.start("Finding lyrics", job, log=self.review.log, on_done=done)

    def move_files(self):
        tracks = self.shown_tracks()
        if not tracks:
            return
        dlg = FilesDialog(self, tracks)
        if dlg.exec() != QDialog.Accepted or not self._confirm_discard():
            return
        to, keep = dlg.to, dlg.keep.isChecked()
        lib, opus = SETTINGS.library, SETTINGS.opus

        def job(ctx):
            moved = 0
            for i, t in enumerate(tracks, 1):
                ctx.check()
                ctx.progress(i, len(tracks), f"Moving lyrics {i} / {len(tracks)}")
                try:
                    moved += lyrics.relocate(t.path, to, keep, lib, opus)
                except Exception as e:
                    ctx.log(f"  {t.path.name}: {e}", "error")
            where = ".lrc files" if to == "file" else "the music files"
            ctx.log(f"Moved the lyrics of {plural(moved, 'song')} into {where}.", "ok")
            return moved

        def done(_):
            self.store.reread([t.path for t in tracks])
            if self.track and not self.dirty:
                self._set_track(self.track)

        self.pages.setCurrentIndex(1)
        self.jobs.start("Moving lyrics", job, log=self.review.log, on_done=done)
