"""Home: the library at a glance, and everything that needs a decision, each a click or two away."""

import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (QBoxLayout, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
                               QSizePolicy, QSpacerItem, QVBoxLayout, QWidget)

from ...core import convert, overview
from ...core.util import SETTINGS, human_size, plural
from .. import icons, theme
from ..main_window import Page
from ..widgets import PageHeader, button, label

FIELD_NAMES = {"title": "title", "artist": "artist", "album": "album", "albumartist": "album artist",
               "genre": "genre", "date": "year", "tracknumber": "track number", "discnumber": "disc number",
               "lyrics": "lyrics", "cover": "cover"}


def _ago(ts):
    from .devices import _ago as ago
    return ago(ts)


def greeting(hour=None):
    hour = time.localtime().tm_hour if hour is None else hour
    return "Good morning" if 5 <= hour < 12 else "Good afternoon" if 12 <= hour < 18 else "Good evening"


# ------------------------------------------------------------------------------------------ small pieces

class Grow:
    """Bars grow in once, the first time real numbers arrive (and not again on every refresh)."""

    def __init__(self, widget):
        self.widget, self.t, self._anim = widget, 0.0, None

    def start(self):
        if self._anim is not None:
            return
        self._anim = QVariantAnimation(self.widget, startValue=0.0, endValue=1.0, duration=650,
                                       easingCurve=QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(self._step)
        self._anim.start()

    def _step(self, v):
        self.t = float(v)
        self.widget.update()


class Meter(QWidget):
    """A thin bar: how much of the library has something."""

    def __init__(self):
        super().__init__()
        self.value, self.grow = 0.0, Grow(self)
        self.setFixedHeight(5)

    def set(self, fraction):
        self.value = max(0.0, min(1.0, fraction))
        self.grow.start()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        r = QRectF(self.rect())
        p.setBrush(theme.qcolor(theme.RAISED))
        p.drawRoundedRect(r, 2.5, 2.5)
        w = r.width() * self.value * self.grow.t
        if w > 0:
            p.setBrush(theme.qcolor(theme.OK if self.value >= 0.999 else theme.ACCENT_HI))
            p.drawRoundedRect(QRectF(0, 0, max(w, 5), r.height()), 2.5, 2.5)


class MonthBars(QWidget):
    """Songs added per month, the last twelve; the current month in the accent."""

    def __init__(self):
        super().__init__()
        self.months, self.grow = [], Grow(self)
        self.setFixedHeight(40)
        self.setMouseTracking(True)

    def set(self, months):
        self.months = months
        names = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
        self.setToolTip("\n".join(f"{names[m - 1]} {y}: {plural(n, 'song')}" for y, m, n in months))
        self.setAccessibleDescription("Songs added per month: " +
                                      ", ".join(f"{names[m - 1]} {n}" for _, m, n in months))
        self.grow.start()
        self.update()

    def paintEvent(self, _):
        if not self.months:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        top = max(n for _, _, n in self.months) or 1
        gap = 3
        w = (self.width() - gap * (len(self.months) - 1)) / len(self.months)
        for i, (_, _, n) in enumerate(self.months):
            h = max(3.0, (self.height() * n / top) * self.grow.t)
            last = i == len(self.months) - 1
            p.setBrush(theme.qcolor(theme.ACCENT_HI if last else theme.ACCENT_SOFT, None if last else theme.CARD))
            p.drawRoundedRect(QRectF(i * (w + gap), self.height() - h, w, h), 2, 2)


class StorageBar(QWidget):
    def __init__(self):
        super().__init__()
        self.parts, self.grow = [], Grow(self)
        self.setFixedHeight(12)

    def set(self, parts):
        """parts: [(fraction, colour)] from the left; the rest is free space."""
        self.parts = parts
        self.grow.start()
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect())
        clip = QPainterPath()
        clip.addRoundedRect(r, 6, 6)
        p.setClipPath(clip)
        p.fillRect(r, theme.qcolor(theme.RAISED))
        x = 0.0
        for frac, role in self.parts:
            w = r.width() * frac * self.grow.t
            if w >= 0.5:
                p.fillRect(QRectF(x, 0, w, r.height()), theme.qcolor(role))
                x += w + 2


def _card(object_name="card"):
    f = QFrame()
    f.setObjectName(object_name)
    lay = QVBoxLayout(f)
    lay.setContentsMargins(20, 18, 20, 18)
    lay.setSpacing(10)
    return f, lay


def _heading(text, link=None, on_link=None):
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.addWidget(label(text, "homeHeading"))
    row.addStretch(1)
    if link:
        b = button(link, "link")
        b.clicked.connect(on_link)
        row.addWidget(b)
    return row


# ------------------------------------------------------------------------------------------ attention

class AttentionCard(QFrame):
    """One thing that needs you: what, why, and the action right there. It says "Done" once handled."""

    def __init__(self, icon, tone, title, detail, actions):
        """tone: "warn" | "err" | "accent"; actions: [(text, callback, kind)]"""
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(12)
        top = QHBoxLayout()
        top.setSpacing(12)
        badge = QLabel()
        badge.setObjectName(f"tone_{tone}")
        badge.setFixedSize(36, 36)
        badge.setAlignment(Qt.AlignCenter)
        role = {"warn": "WARN", "err": "ERR", "accent": "ACCENT_HI"}[tone]
        icons.bind(badge, icon, role, size=18, as_pixmap=True)
        top.addWidget(badge, 0, Qt.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = label(title, "attnTitle", wrap=True)
        self.detail = label(detail, "muted", wrap=True)
        text.addWidget(self.title)
        text.addWidget(self.detail)
        top.addLayout(text, 1)
        lay.addLayout(top)
        self.row = QHBoxLayout()
        self.row.setSpacing(8)
        self.buttons = []
        for text_, cb, kind in actions:
            b = button(text_, kind)
            b.clicked.connect(cb)
            self.row.addWidget(b)
            self.buttons.append(b)
        self.row.addStretch(1)
        lay.addLayout(self.row)
        lay.addStretch(1)
        self.setAccessibleName(f"{title}. {detail}")

    def done(self, text):
        for b in self.buttons:
            b.hide()
        ok = label(f"✓  {text}", "okText", wrap=True)
        self.row.insertWidget(0, ok, 1)


class CompareDialog(QDialog):
    """A song changed on both computers: the two versions side by side, pick one."""

    def __init__(self, parent, song, artist, fields, main_name):
        super().__init__(parent)
        self.setWindowTitle("Choose a version")
        self.choice = None
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(16)
        names = [FIELD_NAMES.get(f, f) for f in fields] or ["the file"]
        what = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
        lay.addWidget(label(f"Which {what} should “{song}” have?", "dialogTitle", wrap=True))
        lay.addWidget(label(f"{artist + ' · ' if artist else ''}Changed here and on {main_name} since the last "
                            "sync. Everything else was combined by itself.", "muted", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(14)
        for side, who, idx in (("mine", "This computer", 0), ("main", main_name, 1)):
            b = QPushButton()
            b.setObjectName("choice")
            b.setCursor(Qt.PointingHandCursor)
            inner = QVBoxLayout(b)
            inner.setContentsMargins(18, 16, 18, 16)
            inner.setSpacing(6)
            inner.addWidget(label(who, "muted"))
            for f, (mine, theirs) in fields.items():
                v = (mine, theirs)[idx]
                v = "(empty)" if v in (None, "") else str(v)
                if f == "cover":
                    v = "a different picture" if idx else "this computer's picture"
                elif len(v) > 60:
                    v = v[:57] + "…"
                inner.addWidget(label(v if len(fields) == 1 else f"{FIELD_NAMES.get(f, f)}: {v}", "choiceValue",
                                      wrap=True))
            inner.addWidget(label("Keep this one", "choiceAction"))
            b.setMinimumHeight(inner.sizeHint().height() + 8)
            b.clicked.connect(lambda _=False, s=side: self._pick(s))
            row.addWidget(b, 1)
        lay.addLayout(row)
        foot = QHBoxLayout()
        foot.addWidget(label("You can let it decide by itself in Settings › Other computers.", "hint"))
        foot.addStretch(1)
        later = button("Later", "ghost")
        later.clicked.connect(self.reject)
        foot.addWidget(later)
        lay.addLayout(foot)
        self.setMinimumWidth(620)

    def _pick(self, side):
        self.choice = side
        self.accept()


# ------------------------------------------------------------------------------------------ recently added

class Tile(QWidget):
    clicked = Signal()

    def __init__(self, size):
        super().__init__()
        self.size_px, self.pm, self.text, self.sub = size, None, "", ""
        self.setFixedSize(size, size + 44)
        self.setCursor(Qt.PointingHandCursor)
        self._hover = False

    def set(self, title, artist, pm):
        self.text, self.sub, self.pm = title, artist, pm
        self.setToolTip(f"{title}\n{artist}" if artist else title)
        self.setAccessibleName(f"{title} by {artist}" if artist else title)
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        lift = 3 if self._hover else 0
        r = QRectF(0, 3 - lift, self.size_px, self.size_px)
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.setClipPath(path)
        if self.pm:
            p.drawPixmap(r.toRect(), self.pm)
        else:
            p.fillRect(r, theme.qcolor(theme.RAISED))
            pm = icons.pixmap("music", theme.FAINT, 34)
            p.drawPixmap(int(r.center().x() - 17), int(r.center().y() - 17), pm)
        p.setClipping(False)
        p.setPen(theme.qcolor(theme.TEXT))
        p.setFont(theme.font("small", 600))
        fm = p.fontMetrics()
        y = self.size_px + 8
        p.drawText(QRectF(0, y, self.size_px, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self.text, Qt.ElideRight, self.size_px))
        p.setPen(theme.qcolor(theme.MUTED))
        p.setFont(theme.font("tiny"))
        fm = p.fontMetrics()
        p.drawText(QRectF(0, y + 18, self.size_px, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   fm.elidedText(self.sub, Qt.ElideRight, self.size_px))


class RecentRow(QWidget):
    """As many recently added songs as fit the width, newest first."""
    open_song = Signal(object)

    MIN, MAX, GAP = 112, 168, 16

    def __init__(self):
        super().__init__()
        self.tracks, self.covers, self.tiles = [], {}, []
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumWidth(self.MIN)
        self.setFixedHeight(self.MIN + 44 + 6)

    def set(self, tracks, covers):
        self.tracks, self.covers = tracks, covers
        self._lay_out()

    def resizeEvent(self, e):
        self._lay_out()

    def _lay_out(self):
        w = self.width()
        n = max(1, min(len(self.tracks) or 1, (w + self.GAP) // (self.MIN + self.GAP)))
        size = int(min(self.MAX, (w - self.GAP * (n - 1)) / n))
        for t in self.tiles:
            t.deleteLater()
        self.tiles = []
        self.setFixedHeight(size + 44 + 6)
        for i, track in enumerate(self.tracks[:n]):
            tile = Tile(size)
            tile.setParent(self)
            tile.move(i * (size + self.GAP), 0)
            tile.set(track.title, track.artist, self.covers.get(track.path))
            tile.clicked.connect(lambda t=track: self.open_song.emit(t))
            tile.show()
            self.tiles.append(tile)


# ------------------------------------------------------------------------------------------ the page

class HomePage(Page):
    title = "Home"
    subtitle = "Your library at a glance, and what needs you."
    icon = "home"

    def __init__(self, win):
        super().__init__(win)
        for i in range(self.body.count()):                  # this page has its own header
            w = self.body.itemAt(i).widget()
            if isinstance(w, PageHeader):
                w.hide()
        self.body.setSpacing(22)
        self.summary, self.store_info, self.pending, self._covers = None, None, [], {}
        self.added = overview.AddedDates()
        self.cards = {}
        self._handled = {}                                  # card key -> "done" text, kept until refresh drops it

        # --- header: greeting, the numbers, Add music
        head = QHBoxLayout()
        head.setSpacing(24)
        hello = QVBoxLayout()
        hello.setSpacing(2)
        self.hello = label(greeting(), "homeHello")
        self.where = label("", "muted")
        hello.addWidget(self.hello)
        hello.addWidget(self.where)
        head.addLayout(hello)
        self.stats = {}
        self.numbers = QWidget()
        nums = QHBoxLayout(self.numbers)
        nums.setContentsMargins(0, 0, 0, 0)
        nums.setSpacing(4)
        for key, caption in (("songs", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("hours", "Hours"),
                             ("size", "Library"), ("copies", "Phone copies")):
            box = QPushButton()
            box.setObjectName("stat")
            box.setCursor(Qt.PointingHandCursor)
            col = QVBoxLayout(box)
            col.setContentsMargins(10, 6, 10, 6)
            col.setSpacing(0)
            value = label("—", "statBig")
            cap = label(caption, "statCaption")
            col.addWidget(value)
            col.addWidget(cap)
            box.setMinimumHeight(54)
            box.clicked.connect(self._open_library)
            self.stats[key] = (value, cap, caption, box)
            nums.addWidget(box, 1)
        self.head = head
        head.addWidget(self.numbers, 1)
        self.head_gap = QSpacerItem(0, 0, QSizePolicy.Fixed, QSizePolicy.Minimum)
        head.addItem(self.head_gap)
        self.update_btn = button("Bring up to date", "soft", "sparkle")
        self.update_btn.clicked.connect(self._run_pipeline)
        head.addWidget(self.update_btn, 0, Qt.AlignVCenter)
        add = self.add_btn = button("Add music…", "primary", "plus", "Or drop songs or folders on the window")
        add.clicked.connect(self._add_music)
        head.addWidget(add, 0, Qt.AlignVCenter)
        self.add(head)
        self.below_head = QVBoxLayout()           # the numbers move here on a narrow window
        self.below_head.setContentsMargins(0, 0, 0, 0)
        self.add(self.below_head)

        # --- two columns: what needs you and the library on the left, storage and devices on the right
        cols = self.cols = QBoxLayout(QBoxLayout.LeftToRight)
        cols.setSpacing(20)
        left = QVBoxLayout()
        left.setSpacing(20)
        self.attn_head = label("Needs your attention", "homeSection")
        left.addWidget(self.attn_head)
        left.addSpacing(-8)
        self.attn = QGridLayout()
        self.attn.setSpacing(14)
        left.addLayout(self.attn)
        self.all_good = label("✓  Nothing needs you right now.", "okText")
        left.addWidget(self.all_good)
        left.addLayout(_heading("Recently added", "All songs", self._open_library))
        self.recent = RecentRow()
        self.recent.open_song.connect(self._open_song)
        left.addWidget(self.recent)
        left.addWidget(self._glance())
        left.addStretch(1)
        right = self.right = QBoxLayout(QBoxLayout.TopToBottom)
        right.setSpacing(16)
        right.addWidget(self._storage(), 0, Qt.AlignTop)
        right.addWidget(self._devices(), 0, Qt.AlignTop)
        side = self.side = QWidget()
        side.setLayout(right)
        cols.addLayout(left, 1)
        cols.addWidget(side, 0, Qt.AlignTop)
        self._wide = None
        self._lay_out(True)
        self.add(cols)
        self.body.addStretch(1)

        self.store.changed.connect(self.refresh)
        self.jobs.busyChanged.connect(self._busy)
        self._busy(False, refresh=False)               # the sidebar isn't there yet
        theme._notifier().changed.connect(self._restyle)

    # --- building
    def _glance(self):
        card, lay = _card()
        lay.setSpacing(14)
        lay.addLayout(_heading("Library at a glance", "Fix what's missing", self._fix_missing))
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        self.meters = {}
        for i, (key, name) in enumerate((("tags", "Tags"), ("covers", "Covers"), ("lyrics", "Lyrics"),
                                         ("levelling", "Volume levelling"), ("phone", "Phone copies"))):
            cell = QVBoxLayout()
            cell.setSpacing(5)
            top = QHBoxLayout()
            top.addWidget(label(name, "glanceName"))
            top.addStretch(1)
            pct = label("—", "glancePct")
            top.addWidget(pct)
            cell.addLayout(top)
            m = Meter()
            cell.addWidget(m)
            self.meters[key] = (pct, m, name)
            grid.addLayout(cell, i // 3, i % 3)
        # the sixth cell: songs added per month
        cell = QVBoxLayout()
        cell.setSpacing(5)
        top = QHBoxLayout()
        top.addWidget(label("Added per month", "glanceName"))
        top.addStretch(1)
        self.month_now = label("", "glancePct")
        top.addWidget(self.month_now)
        cell.addLayout(top)
        self.months = MonthBars()
        self.months.setFixedHeight(22)
        cell.addWidget(self.months)
        grid.addLayout(cell, 1, 2)
        for c in range(3):
            grid.setColumnStretch(c, 1)
        lay.addLayout(grid)
        facts = QHBoxLayout()
        facts.setSpacing(24)
        self.facts = {k: label("", "glanceFact") for k in ("artist", "genre", "quality", "synced")}
        for w in self.facts.values():
            facts.addWidget(w)
        facts.addStretch(1)
        lay.addLayout(facts)
        return card

    def _storage(self):
        card, lay = _card()
        head = QHBoxLayout()
        head.addWidget(label("Storage", "homeHeading"))
        head.addStretch(1)
        self.drive = label("", "muted")
        head.addWidget(self.drive)
        lay.addLayout(head)
        self.storage_bar = StorageBar()
        lay.addWidget(self.storage_bar)
        self.legend = QVBoxLayout()
        self.legend.setSpacing(6)
        lay.addLayout(self.legend)
        self.space_warning = label("", "warnText", wrap=True)
        self.space_warning.hide()
        lay.addWidget(self.space_warning)
        return card

    def _devices(self):
        card, lay = _card()
        lay.addLayout(_heading("Devices", "Open", self._open_devices))
        self.dev_rows = QVBoxLayout()
        self.dev_rows.setSpacing(8)
        lay.addLayout(self.dev_rows)
        lay.addSpacing(6)
        lay.addWidget(label("Latest", "homeHeading"))
        self.latest = QVBoxLayout()
        self.latest.setSpacing(6)
        lay.addLayout(self.latest)
        return card

    # --- fitting the width
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._lay_out(self.width() >= 1080)

    def _lay_out(self, wide):
        """Wide: the numbers beside the greeting, Storage and Devices in a column on the right. Narrow: the
        numbers on their own line, Storage and Devices side by side under the rest."""
        if wide == self._wide:
            return
        self._wide = wide
        if wide:
            self.below_head.removeWidget(self.numbers)
            self.head.insertWidget(1, self.numbers, 1)
            self.cols.setDirection(QBoxLayout.LeftToRight)
            self.right.setDirection(QBoxLayout.TopToBottom)
            self.side.setFixedWidth(320)
        else:
            self.head.removeWidget(self.numbers)
            self.below_head.addWidget(self.numbers)
            self.cols.setDirection(QBoxLayout.TopToBottom)
            self.right.setDirection(QBoxLayout.LeftToRight)
            self.side.setMinimumWidth(0)
            self.side.setMaximumWidth(16777215)
        self._place_cards()
        self.head_gap.changeSize(0, 0, QSizePolicy.Fixed if wide else QSizePolicy.Expanding, QSizePolicy.Minimum)
        self.head.invalidate()

    # --- data
    def on_show(self):
        self.hello.setText(greeting())
        if self.store.loaded_once:
            self.refresh()

    def set_follower(self, on, main_name):
        self.refresh_attention()

    def refresh(self):
        tracks = list(self.store.tracks)
        lib, opus = SETTINGS.library, SETTINGS.opus

        def work():
            added = self.added.update(tracks, lib)
            try:
                pending = convert.status(lib, opus)["pending"] if lib.is_dir() else []
            except OSError:
                pending = []
            summary = overview.summarize(tracks, added, pending)
            space = overview.storage(lib, opus, summary["size"]) if lib.is_dir() else None
            covers = {}
            for t in summary["recent"][:8]:
                covers[t.path] = _cover_image(t.path, 2 * RecentRow.MAX)
            return summary, space, pending, covers

        self.bg.run(work, self._show)

    def _show(self, res):
        if isinstance(res, Exception):
            return
        self.summary, self.store_info, self.pending, covers = res
        s = self.summary
        self._stat("songs", f"{s['songs']:,}", f"+{s['added_week']} this week" if s["added_week"] else "")
        self._stat("albums", f"{s['albums']:,}")
        self._stat("artists", f"{s['artists']:,}")
        self._stat("hours", f"{s['hours']:,.0f}")
        self._stat("size", human_size(s["size"]))
        sp = self.store_info
        self._stat("copies", human_size(sp["copies"]) if sp else "—")
        for key, (pct, meter, name) in self.meters.items():
            c = s["complete"][key]
            pct.setText(f"{c['pct']}%")
            pct.setProperty("full", c["count"] == c["of"])
            pct.style().unpolish(pct)
            pct.style().polish(pct)
            meter.set(c["count"] / c["of"] if c["of"] else 0)
            missing = c["of"] - c["count"]
            tip = f"{c['count']:,} of {c['of']:,} songs" + (f" · {missing:,} without" if missing else "")
            meter.setToolTip(tip)
            pct.setToolTip(tip)
        self.months.set(s["months"])
        self.month_now.setText(f"+{s['months'][-1][2]} this month" if s["months"] else "")
        artist, genre, q = s["top_artist"], s["top_genre"], s["quality"]
        self.facts["artist"].setText(f"<span style='color:{theme.MUTED}'>Top artist</span>&nbsp; {artist[0]} · {artist[1]}"
                                     if artist else "")
        self.facts["genre"].setText(f"<span style='color:{theme.MUTED}'>Top genre</span>&nbsp; {genre[0]} · {genre[1]}"
                                    if genre else "")
        lossless = q["cd"] + q["hires"]
        if lossless:
            share = ("all CD quality" if not q["hires"] else "all hi-res" if not q["cd"] else
                     f"{round(100 * q['cd'] / lossless)}% CD · {round(100 * q['hires'] / lossless)}% hi-res")
            if q["lossy"]:
                share += f" · {q['lossy']:,} lossy"
            self.facts["quality"].setText(f"<span style='color:{theme.MUTED}'>Quality</span>&nbsp; {share}")
        ly = s["complete"]["lyrics"]
        self.facts["synced"].setText(f"<span style='color:{theme.MUTED}'>Synced lyrics</span>&nbsp; {ly['synced']:,}")
        if covers is not None:                  # None: only the colours changed, the covers stay
            self._covers = {p: QPixmap.fromImage(img) for p, img in covers.items() if img is not None}
        self.recent.set(s["recent"], self._covers)
        self._show_storage()
        self.refresh_attention()

    def _stat(self, key, value, extra=""):
        v, cap, caption, box = self.stats[key]
        v.setText(value)
        cap.setText(f"{caption} <span style='color:{theme.OK}'>{extra}</span>" if extra else caption)
        box.setMinimumWidth(box.layout().sizeHint().width())      # never cut off "+8 this week"

    def _show_storage(self):
        while self.legend.count():
            item = self.legend.takeAt(0)
            if item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()
        sp = self.store_info
        if not sp:
            self.drive.setText("")
            return
        total = sp["total"] or 1
        self.drive.setText(f"{human_size(sp['total'])} drive")
        half = _blend(theme.ACCENT_HI, theme.CARD, 0.5)
        parts = [(sp["library"] / total, theme.ACCENT_HI)]
        rows = [("Library", sp["library"], theme.ACCENT_HI)]
        if sp["copies_here"]:
            parts.append((sp["copies"] / total, half))
            rows.append(("Phone copies", sp["copies"], half))
        parts.append((sp["other"] / total, theme.FAINT))
        rows += [("Other files", sp["other"], theme.FAINT), ("Free", sp["free"], theme.BORDER_HI)]
        self.storage_bar.set(parts)
        for name, size, role in rows:
            row = QHBoxLayout()
            row.setSpacing(8)
            dot = QLabel()
            dot.setFixedSize(9, 9)
            dot.setStyleSheet(f"background:{role}; border-radius:2px;")
            row.addWidget(dot)
            row.addWidget(label(name, "muted"), 1)
            row.addWidget(label(human_size(size)))
            self.legend.addLayout(row)
        low = sp["free"] < 5 * 1024 ** 3 or sp["free"] / total < 0.05
        self.space_warning.setText(f"Only {human_size(sp['free'])} free: new music and phone copies need room.")
        self.space_warning.setVisible(low)

    # --- needs your attention
    def refresh_attention(self):
        items = self._attention_items()
        keys = [k for k, *_ in items]
        for key in list(self.cards):
            if key not in keys and key not in self._handled:
                self.cards.pop(key).deleteLater()
        for key, *spec in items:
            if key not in self.cards:
                self.cards[key] = AttentionCard(*spec)
        self._order = keys + [k for k in self.cards if k not in keys]
        self._place_cards()
        nothing = not self.cards
        self.attn_head.setVisible(not nothing)
        self.all_good.setVisible(nothing and self.summary is not None)
        self._show_devices()
        self.win.sidebar.set_badge(self.win.pages.index(self), str(len(keys)) if keys else "")

    def _place_cards(self):
        n = 2                                   # two a row reads well in both layouts
        for c in range(n):
            self.attn.setColumnStretch(c, 1)
        for i, key in enumerate(getattr(self, "_order", [])):
            if key in self.cards:
                self.attn.addWidget(self.cards[key], i // n, i % n)

    def _attention_items(self):
        """[(key, icon, tone, title, detail, actions)], most urgent first."""
        out = []
        role = SETTINGS["role"]
        server = self._server()
        if role == "follower":
            main = (self.win.follower.main or {}).get("name", "the main PC")
            for c in self.win.follower.conflicts():
                name = Path(c.get("to") or c["path"]).stem
                key = f"conflict:{c['root']}:{c['path']}"
                out.append((key, "convert", "warn", f"“{name}” changed on both computers",
                            c.get("what", "").capitalize() or "Changed here and on the main PC",
                            [("Compare", lambda _=False, c=c, k=key, m=main: self._compare(c, k, m), "soft")]))
        elif server is not None:
            waiting = server.deletions.waiting()
            by_device = {}
            for it in waiting:
                by_device.setdefault(it.get("device_name") or "A device", []).append(it)
            for dev, its in by_device.items():
                names = ", ".join(Path(i["path"]).stem for i in its[:3]) + (" …" if len(its) > 3 else "")
                key = f"removals:{dev}"
                out.append((key, "trash", "err", f"{dev} wants to remove {plural(len(its), 'song')}",
                            f"{names} · nothing is removed until you say so",
                            [("Remove", lambda _=False, i=its, k=key: self._removals(i, True, k), "soft"),
                             ("Keep", lambda _=False, i=its, k=key: self._removals(i, False, k), "ghost")]))
            for _, text in server.warnings()[:2]:
                out.append((f"warn:{text}", "alert", "warn", text.split(":")[0] if ":" in text else "A device",
                            text.split(":", 1)[1].strip().capitalize() if ":" in text else text,
                            [("Open Devices", lambda _=False: self._open_devices(), "soft")]))
        s = self.summary
        if s:
            if self.pending:
                n = len(self.pending)
                out.append(("copies", "phone", "accent", f"{plural(n, 'song')} without a phone copy",
                            "They're made in the background; the phone gets them at its next sync.",
                            [("Make them now", lambda _=False: self._make_copies(), "soft")]))
            from ...core import health
            if shared := health.shared_phone_copies(self.store.tracks):
                names = " and ".join(f"“{t.path.name}”" for t in shared[0][:2])
                out.append(("shared", "alert", "warn",
                            f"{plural(sum(len(g) for g in shared), 'song')} would share one phone copy",
                            f"{names}{' and others' if len(shared) > 1 else ''} · the phone gets only one: "
                            "keep the better copy", [("Show duplicates", lambda _=False: self._duplicates(), "soft")]))
            if s["no_cover"]:
                n = len(s["no_cover"])
                example = s["no_cover"][0].title
                out.append(("covers", "image", "accent", f"{plural(n, 'song')} without a cover",
                            f"“{example}”{' and others' if n > 1 else ''} · looked up online by album",
                            [("Find covers", lambda _=False: self._find_covers(), "soft")]))
        return out

    def _duplicates(self):
        from .health import HealthPage
        page = self.win.go(HealthPage)
        page.remove_duplicates()

    def _server(self):
        from .phone import PhonePage
        try:
            server = self.win.page(PhonePage).app.server
        except (StopIteration, AttributeError):
            return None
        return server if server is not None and server.running else None

    def _mark(self, key, text):
        if key in self.cards:
            self._handled[key] = text
            self.cards[key].done(text)

    def _compare(self, c, key, main):
        name = Path(c.get("to") or c["path"]).stem
        track = next((t for t in self.store.tracks if t.path.stem == name), None)
        dlg = CompareDialog(self, name, track.artist if track else "", c.get("fields") or {}, main)
        if dlg.exec() != QDialog.Accepted or not dlg.choice:
            return
        self.win.follower.resolve(c["root"], c["path"], dlg.choice)
        self._mark(key, "Kept this computer's version" if dlg.choice == "mine" else f"Kept {main}'s version")
        from .phone import PhonePage
        self.win.page(PhonePage).follower_panel.sync(manual=True)

    def _removals(self, items, approve, key):
        server = self._server()
        if server is None:
            return
        from .phone import PhonePage
        self.win.page(PhonePage).app.decide([it["id"] for it in items], approve)
        self._mark(key, f"{plural(len(items), 'song')} moved to the trash" if approve
                   else "Kept · the device gets them back at its next sync")

    def _make_copies(self):
        from .convert import ConvertPage
        page = self.win.page(ConvertPage)
        page.run()
        if self.jobs.busy:
            self._mark("copies", "Making them · see the Activity bar")

    def _find_covers(self):
        from .enhance import EnhancePage
        self.win.page(EnhancePage).fetch()
        if self.jobs.busy:
            self._mark("covers", "Looking them up · see the Activity bar")

    # --- devices card
    def _show_devices(self):
        for lay in (self.dev_rows, self.latest):
            while lay.count():
                item = lay.takeAt(0)
                if item.layout():
                    while item.layout().count():
                        w = item.layout().takeAt(0).widget()
                        if w:
                            w.deleteLater()
                elif item.widget():
                    item.widget().deleteLater()
        rows, entries = [], []
        days = SETTINGS["device_stale_days"] or 7
        if SETTINGS["role"] == "follower":
            main = self.win.follower.main
            last = (self.win.follower.state.get("last") or {}).get("time")
            if main:
                fresh = last and time.time() - last < days * 86400
                rows.append((main["name"] + " (main PC)", f"synced {_ago(last)}" if last else "not synced yet",
                             "OK" if fresh else "WARN"))
            else:
                rows.append(("Main PC", "not paired", "FAINT"))
            entries = self.win.follower.journal.entries(limit=3)
        else:
            server = self._server()
            if server is None:
                rows.append(("Sync server", "off · devices can't sync", "WARN"))
            else:
                devs = sorted(server.registry.devices.values(), key=lambda d: -d.last_seen)
                for d in devs[:4]:
                    fresh = d.last_seen and time.time() - d.last_seen < days * 86400
                    rows.append((d.name, f"synced {_ago(d.last_seen)}" if d.last_seen else "never synced",
                                 "OK" if fresh else "WARN"))
                if not devs:
                    rows.append(("No devices yet", "add one on the Devices page", "FAINT"))
                entries = server.journal.entries(limit=3)
        for name, when, role in rows:
            r = QHBoxLayout()
            r.setSpacing(10)
            dot = QLabel()
            dot.setFixedSize(8, 8)
            dot.setStyleSheet(f"background:{getattr(theme, role)}; border-radius:4px;")
            r.addWidget(dot)
            r.addWidget(label(name), 1)
            r.addWidget(label(when, "muted"))
            self.dev_rows.addLayout(r)
        from .changes import KINDS
        for e in reversed(entries):
            r = QHBoxLayout()
            r.setSpacing(10)
            r.addWidget(label(time.strftime("%H:%M", time.localtime(e.get("time", 0))), "muted"))
            who = e.get("device") or ""
            text = f"{who + ': ' if who and who != 'this computer' else ''}{KINDS.get(e.get('kind'), e.get('kind', ''))} " \
                   f"{Path(e.get('path', '')).stem}"
            lab = label(text)
            lab.setToolTip(e.get("path", ""))
            lab.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            r.addWidget(lab, 1)
            self.latest.addLayout(r)
        if not entries:
            self.latest.addWidget(label("Changes from your devices show up here.", "muted", wrap=True))
        if SETTINGS["role"] == "follower":
            main = (self.win.follower.main or {}).get("name")
            self.where.setText(f"Follows {main}" if main else "Follows another PC (not paired yet)")
        else:
            n = len(server.registry.devices) if (server := self._server()) else 0
            self.where.setText("Main library" + (f" · {plural(n, 'device')}" if n else ""))

    # --- navigation
    def _open_library(self):
        from .library import LibraryPage
        self.win.go(LibraryPage)

    def _open_song(self, track):
        from .library import LibraryPage
        self.win.go(LibraryPage).select_path(track.path)

    def _open_devices(self):
        from .phone import PhonePage
        self.win.go(PhonePage)

    def _busy(self, busy, refresh=True):
        self.update_btn.setEnabled(not busy)
        from ...core import pipeline
        from ..upkeep import Upkeep
        names = dict(pipeline.STEPS)
        steps = [names[k] for k in Upkeep.steps()]
        auto = "Happens by itself when songs are added" if SETTINGS["auto_upkeep"] else "Automatic upkeep is off"
        self.update_btn.setToolTip("Does now:\n• " + "\n• ".join(steps) + f"\n{auto} (Settings › Automation).")
        if not busy and refresh:
            self.refresh_attention()

    def _run_pipeline(self):
        self.win.upkeep.check(manual=True)

    def _add_music(self):
        self.win.adder.menu(self.add_btn)

    def _fix_missing(self):
        from .health import HealthPage
        self.win.go(HealthPage)

    def _restyle(self):
        if self.summary is not None:
            self._show((self.summary, self.store_info, self.pending, None))


def _blend(a, b, t):
    """Colour a at strength t over colour b, as #rrggbb."""
    ca, cb = theme.qcolor(a), theme.qcolor(b)
    mix = [round(x * t + y * (1 - t)) for x, y in zip(ca.getRgb()[:3], cb.getRgb()[:3])]
    return "#%02x%02x%02x" % tuple(mix)


def _cover_image(path, size):
    """The song's cover as a square QImage (cropped to fill), made on a worker thread; None without one."""
    from ...core.tags import get_picture
    pic = get_picture(path)
    if not pic:
        return None
    img = QImage()
    if not img.loadFromData(pic[0]):
        return None
    img = img.scaled(QSize(size, size), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
    x, y = (img.width() - size) // 2, (img.height() - size) // 2
    return img.copy(x, y, size, size)
