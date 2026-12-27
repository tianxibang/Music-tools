"""The Devices page's pieces: a card for each paired device, and the Add a device wizard."""

import time

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QDialog, QFrame, QGraphicsOpacityEffect, QHBoxLayout, QLabel, QMenu, QPushButton,
                               QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from ...core.netsync import security
from ...core.netsync.server import local_addresses
from ...core.util import plural
from .. import icons, theme
from ..widgets import button, label

LOCAL = ("127.0.0.1", "::1")


def ago(ts):
    """'12 min', '3 h', '2 days', 'never': short enough for a stat tile."""
    if not ts:
        return "never"
    secs = time.time() - ts
    if secs < 60:
        return "just now"
    for unit, size in (("day", 86400), ("h", 3600), ("min", 60)):
        if secs >= size:
            n = int(secs // size)
            return f"{n} {unit}{'s' if unit == 'day' and n > 1 else ''}"
    return "just now"


def status_of(device, report, removals, wants_full, stale_days):
    """What a device's card says about it, and in which colour: (text, colour role)."""
    if removals:
        return "Waits for you", "WARN"
    if report and (report.get("missing_count") or report.get("damaged_count")):
        return "Needs a look", "ERR"
    if not device.last_seen:
        return "Not synced yet", "FAINT"
    days = (time.time() - device.last_seen) / 86400
    if stale_days and days > stale_days:
        return f"Not seen for {int(days)} days", "WARN"
    if wants_full:
        return "Checks every file next time", "ACCENT_HI"
    return "Up to date", "OK"


def _song(path):
    """'Hozier/Unreal Unearth/07 American Girls.opus' → 'American Girls'."""
    import re
    stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
    return re.sub(r"^\d{1,3}[\s.\-_]+", "", stem) or stem


def settle(widget):
    """Make the page around a widget that just grew or shrank (rows added to a card) measure it again. Without
    this a scroll area sometimes keeps the old height and the card is cut off."""
    from PySide6.QtWidgets import QScrollArea
    w = widget
    while w is not None and not isinstance(w, QScrollArea):
        if w.layout():
            w.layout().invalidate()
        w.updateGeometry()
        w = w.parentWidget()
    if w is not None and w.widget() is not None:
        w.widget().layout().activate()
        w.setWidgetResizable(True)          # measures the content again


class Dot(QLabel):
    def __init__(self):
        super().__init__()
        self.setFixedSize(8, 8)
        self.role = "FAINT"

    def set(self, role):
        self.role = role
        self.setStyleSheet(f"background:{getattr(theme, role)}; border-radius:4px;")


class DeviceCard(QFrame):
    """One paired phone or computer: how it's doing, what it asks for, and what you can do with it."""
    check = Signal(str)             # device id: check every file at the next sync
    unpair = Signal(str)
    history = Signal(str)           # device name: show its changes
    decide = Signal(list, bool)     # removal request ids, approve

    def __init__(self, device):
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground)
        self.device = device
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 20)
        lay.setSpacing(16)

        top = QHBoxLayout()
        top.setSpacing(14)
        badge = QLabel()
        badge.setObjectName("deviceIcon")
        badge.setFixedSize(48, 48)
        badge.setAlignment(Qt.AlignCenter)
        icons.bind(badge, "phone" if device.kind == "phone" else "disk", "ACCENT_HI", size=22, as_pixmap=True)
        top.addWidget(badge)
        names = QVBoxLayout()
        names.setSpacing(2)
        self.name = label(device.name, "deviceName")
        self.sub = label("", "muted")
        names.addWidget(self.name)
        names.addWidget(self.sub)
        top.addLayout(names, 1)
        self.dot = Dot()
        self.state = label("", "deviceState")
        top.addWidget(self.dot)
        top.addWidget(self.state)
        lay.addLayout(top)

        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stats = []
        for caption in ("songs", "last sync", "last check"):
            tile = QFrame()
            tile.setObjectName("deviceStat")
            tl = QVBoxLayout(tile)
            tl.setContentsMargins(12, 10, 12, 10)
            tl.setSpacing(2)
            value = label("", "deviceStatValue")
            tl.addWidget(value)
            tl.addWidget(label(caption, "statCaption"))
            stats.addWidget(tile, 1)
            self.stats.append(value)
        lay.addLayout(stats)

        self.note = label("", "deviceNote", wrap=True)
        lay.addWidget(self.note)

        self.removals = QWidget()
        rl = QVBoxLayout(self.removals)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(10)
        self.removal_title = label("", "attnTitle")
        rl.addWidget(self.removal_title)
        self.removal_list = QFrame()
        self.removal_list.setObjectName("deviceStat")
        self.removal_rows = QVBoxLayout(self.removal_list)
        self.removal_rows.setContentsMargins(14, 4, 14, 4)
        self.removal_rows.setSpacing(0)
        rl.addWidget(self.removal_list)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.remove_btn = button("Remove them", "primary")
        self.keep_btn = button("Keep them", "soft")
        self.remove_btn.clicked.connect(lambda: self.decide.emit(self._ids, True))
        self.keep_btn.clicked.connect(lambda: self.decide.emit(self._ids, False))
        row.addWidget(self.remove_btn)
        row.addWidget(self.keep_btn)
        row.addStretch(1)
        rl.addLayout(row)
        rl.addWidget(label("Removed songs go to the trash, with their phone copies, and every device follows. "
                           "Kept songs go back to this device.", "hint", wrap=True))
        lay.addWidget(self.removals)
        self._ids, self._shown_ids = [], None

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.check_btn = button("Check every file", "soft",
                                tip="At its next sync, the device compares every file it has with this PC's "
                                    "checksums and fixes what's damaged or missing")
        self.check_btn.clicked.connect(lambda: self.check.emit(self.device.id))
        changes = button("See changes", "ghost")
        changes.clicked.connect(lambda: self.history.emit(self.device.name))
        more = button("More…", "ghost")
        menu = QMenu(more)
        menu.addAction("Unpair…", lambda: self.unpair.emit(self.device.id))
        more.setMenu(menu)
        actions.addWidget(self.check_btn)
        actions.addWidget(changes)
        actions.addWidget(more)
        actions.addStretch(1)
        lay.addLayout(actions)
        lay.addStretch(1)

    def set(self, device, report, removals, wants_full, stale_days):
        self.device = device
        self.name.setText(device.name)
        if device.kind == "phone":
            how = "over a USB cable" if device.last_ip in LOCAL else "over Wi-Fi"
            self.sub.setText(f"Music Tools app · {how}")
        else:
            self.sub.setText("Works on its own · merges back")
        text, role = status_of(device, report, removals, wants_full, stale_days)
        self.state.setText(text)
        self.state.setStyleSheet(f"color:{getattr(theme, role)};")
        self.dot.set(role)
        self.stats[0].setText(f"{report['songs']:,}" if report and "songs" in report else "–")
        self.stats[1].setText(ago(device.last_seen))
        self.stats[2].setText(ago(report["time"]) if report and report.get("time") else "never")
        self.stats[2].parentWidget().setToolTip(self._report_tip(report))

        note, tone = "", ""
        if report and (report.get("missing_count") or report.get("damaged_count")):
            parts = []
            for key, what in (("damaged", "damaged on the device"), ("missing", "couldn't be downloaded")):
                n = report.get(key + "_count", 0)
                if n:
                    names = [_song(x) for x in (report.get(key) or [])[:2]]
                    shown = ", ".join(f"“{x}”" for x in names) + (f" and {n - len(names)} more" if n > len(names)
                                                                     else "")
                    parts.append(f"{shown or plural(n, 'song')} {'was' if n == 1 else 'were'} {what}")
            note, tone = "; ".join(parts) + ". It gets a fresh copy at the next sync.", "err"
        elif report and report.get("repaired_count"):
            note, tone = (f"{plural(report['repaired_count'], 'damaged file')} on the device got a fresh copy at "
                          f"the last sync."), "ok"
        elif wants_full:
            note, tone = "It checks every file the next time it syncs.", "accent"
        elif not device.last_seen:
            note, tone = "Paired. The first sync starts when the device next connects.", "accent"
        self.note.setText(note)
        self.note.setProperty("tone", tone)
        self.note.style().unpolish(self.note)
        self.note.style().polish(self.note)
        self.note.setVisible(bool(note))
        self.check_btn.setEnabled(not wants_full)

        self._ids = [r["id"] for r in removals]
        changed = self._ids != self._shown_ids
        if changed:
            self._shown_ids = list(self._ids)
            while self.removal_rows.count():
                w = self.removal_rows.takeAt(0).widget()
                if w:
                    w.deleteLater()
            self.removal_title.setText(f"Wants to remove {plural(len(removals), 'song')}")
            for r in removals[:5]:
                path = r["path"]
                name = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
                artist = path.split("/", 1)[0] if "/" in path else ""
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 9, 0, 9)
                song = label(name + ("  (phone copy)" if r.get("root") != "library" else ""))
                song.setToolTip(path)
                song.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
                where = label(artist, "muted")
                where.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
                rl.addWidget(song, 1)
                rl.addWidget(where)
                self.removal_rows.addWidget(row)
            if len(removals) > 5:
                self.removal_rows.addWidget(label(f"… and {len(removals) - 5} more", "muted"))
        self.removals.setVisible(bool(removals))
        if changed:
            QTimer.singleShot(0, self, lambda: settle(self))

    @staticmethod
    def _report_tip(r):
        if not r:
            return "This device hasn't sent a check yet (it needs Music Tools 4.3)."
        tip = [f"Checked {ago(r['time'])} ago: {r['ok']:,} of {r['songs']:,} songs OK, {r['new']:,} new this "
               f"time, {r['checked']:,} files read" + (" (every file)" if r.get("full") else "")]
        for key, title in (("missing", "Missing (couldn't download)"), ("damaged", "Damaged, not fixed yet"),
                           ("repaired", "Damaged, downloaded again"), ("restored", "Sent back to repair this PC")):
            if r.get(key):
                shown = r[key][:15]
                more = r[key + "_count"] - len(shown)
                tip.append(f"{title}:\n  " + "\n  ".join(shown) + (f"\n  … and {more} more" if more > 0 else ""))
        return "\n\n".join(tip)


class EmptyCard(QFrame):
    """No devices yet: what a device gets, and the button to add one."""

    def __init__(self, on_add):
        super().__init__()
        self.setObjectName("card")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 26, 28, 26)
        lay.setSpacing(10)
        lay.addWidget(label("No devices yet", "deviceName"))
        lay.addWidget(label("Add your phone to carry the whole library with you, or another computer to work on "
                            "the music there too. New music they get comes back to this PC.", "muted", wrap=True))
        add = button("Add a device", "primary", "plus")
        add.clicked.connect(on_add)
        lay.addWidget(add, 0, Qt.AlignLeft)


class _Choice(QPushButton):
    def __init__(self, title, text):
        super().__init__()
        self.setObjectName("choice")
        self.setCursor(Qt.PointingHandCursor)
        inner = QVBoxLayout(self)
        inner.setContentsMargins(18, 16, 18, 16)
        inner.setSpacing(6)
        inner.addWidget(label(title, "choiceValue"))
        inner.addWidget(label(text, "muted", wrap=True))
        inner.addStretch(1)
        self.setMinimumHeight(110)
        self.setAccessibleName(f"{title}. {text}")


class AddDeviceDialog(QDialog):
    """Add a device in three steps: what it is, the code to type (or scan) on it, connected."""
    adb_chosen = Signal()

    def __init__(self, parent, server, start_server):
        """start_server: turns the sync server on; returns whether it runs."""
        super().__init__(parent)
        self.setWindowTitle("Add a device")
        self.server, self.start_server = server, start_server
        self.session, self.kind, self.known = None, None, set(server.registry.devices)
        self.new_device = None
        self.setMinimumWidth(620)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 22)
        lay.setSpacing(18)
        self.step = label("", "muted")
        lay.addWidget(self.step)
        self.pages = QStackedWidget()
        lay.addWidget(self.pages, 1)

        # 1: what is it
        kind = QWidget()
        kl = QVBoxLayout(kind)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.setSpacing(16)
        kl.addWidget(label("What are you adding?", "dialogTitle"))
        row = QHBoxLayout()
        row.setSpacing(14)
        phone = _Choice("A phone", "With the Music Tools app. Gets the phone copies and sends new music back.")
        pc = _Choice("Another computer", "Keeps its own copy of the library and merges its changes back.")
        phone.clicked.connect(lambda: self._code("phone"))
        pc.clicked.connect(lambda: self._code("pc"))
        row.addWidget(phone, 1)
        row.addWidget(pc, 1)
        kl.addLayout(row)
        no_app = button("A phone without the app, over a USB cable…", "link")
        no_app.clicked.connect(self._adb)
        kl.addWidget(no_app, 0, Qt.AlignLeft)
        kl.addStretch(1)
        self.pages.addWidget(kind)

        # 2: the code
        code = QWidget()
        cl = QVBoxLayout(code)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(14)
        self.code_title = label("", "dialogTitle", wrap=True)
        self.code_how = label("", "muted", wrap=True)
        cl.addWidget(self.code_title)
        cl.addWidget(self.code_how)
        middle = QHBoxLayout()
        middle.setSpacing(24)
        self.qr = QLabel()
        self.qr.setFixedSize(180, 180)
        self.qr.setScaledContents(True)
        middle.addWidget(self.qr)
        right = QVBoxLayout()
        right.setSpacing(10)
        right.addStretch(1)
        right.addWidget(label("Pairing code", "muted"))
        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        self.tiles = []
        for _ in range(3):
            t = QLabel()
            t.setObjectName("codeTile")
            t.setAlignment(Qt.AlignCenter)
            t.setTextInteractionFlags(Qt.TextSelectableByMouse)
            f = theme.mono_font()
            f.setPointSizeF(19)
            f.setWeight(QFont.DemiBold)
            t.setFont(f)
            tiles.addWidget(t)
            self.tiles.append(t)
        tiles.addStretch(1)
        right.addLayout(tiles)
        self.countdown = label("", "hint")
        right.addWidget(self.countdown)
        right.addStretch(1)
        middle.addLayout(right, 1)
        cl.addLayout(middle)
        self.waiting = label("Waiting for the device…", "waitingText")
        self.waiting.setAlignment(Qt.AlignCenter)
        fade = QGraphicsOpacityEffect(self.waiting)
        self.waiting.setGraphicsEffect(fade)
        self.pulse = QPropertyAnimation(fade, b"opacity", self)
        self.pulse.setDuration(1400)
        self.pulse.setKeyValueAt(0, 0.35)
        self.pulse.setKeyValueAt(0.5, 1.0)
        self.pulse.setKeyValueAt(1, 0.35)
        self.pulse.setEasingCurve(QEasingCurve.InOutSine)
        self.pulse.setLoopCount(-1)
        cl.addWidget(self.waiting)
        self.address = label("", "hint", wrap=True)
        cl.addWidget(self.address)
        cl.addStretch(1)
        self.pages.addWidget(code)

        # 3: connected
        done = QWidget()
        dl = QVBoxLayout(done)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(12)
        ok = QLabel()
        ok.setObjectName("tone_ok")
        ok.setFixedSize(48, 48)
        ok.setAlignment(Qt.AlignCenter)
        ok.setPixmap(icons.themed("check", "OK", None, 24).pixmap(24, 24))
        dl.addWidget(ok)
        self.done_title = label("Connected", "dialogTitle")
        self.done_text = label("", "muted", wrap=True)
        dl.addWidget(self.done_title)
        dl.addWidget(self.done_text)
        dl.addStretch(1)
        self.pages.addWidget(done)

        foot = QHBoxLayout()
        foot.setSpacing(10)
        self.back = button("Back", "ghost")
        self.back.clicked.connect(self._back)
        foot.addWidget(self.back)
        foot.addStretch(1)
        self.close_btn = button("Cancel", "ghost")
        self.close_btn.clicked.connect(self.reject)
        foot.addWidget(self.close_btn)
        lay.addLayout(foot)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self._show(0)

    def _show(self, i):
        self.pages.setCurrentIndex(i)
        self.step.setText(f"Add a device · {i + 1} of 3")
        self.back.setVisible(i == 1)
        self.close_btn.setText("Done" if i == 2 else "Cancel")
        self.close_btn.setProperty("kind", "primary" if i == 2 else "ghost")
        self.close_btn.style().unpolish(self.close_btn)
        self.close_btn.style().polish(self.close_btn)

    def _adb(self):
        self.adb_chosen.emit()
        self.reject()

    def _code(self, kind):
        if not self.start_server():
            self.code_title.setText("The sync server couldn't start")
            return
        self.kind = kind
        self.session = self.server.start_pairing()
        from .devices import qr_pixmap
        if kind == "phone":
            self.code_title.setText("Open Music Tools on the phone")
            self.code_how.setText("It finds this PC by itself: scan the code on the left, or tap this PC and type "
                                  "the pairing code.")
            self.qr.setPixmap(qr_pixmap(self.server.pairing_uri(), 360))
            self.qr.show()
        else:
            self.code_title.setText("Open Music Tools on the other computer")
            self.code_how.setText("Go to Devices › Connection, choose “Follows another PC”, then “Pair with the "
                                  "main PC”. It finds this PC by itself; type the pairing code there.")
            self.qr.hide()
        for t, part in zip(self.tiles, security.format_code(self.session.code).split("-")):
            t.setText(part)
        addrs = local_addresses()
        fp = self.server.identity.fingerprint
        self.address.setText(f"This PC: {self.server.identity.name} · {', '.join(addrs) or 'no network address'} · "
                             f"certificate {fp[:4].upper()}…{fp[-4:].upper()}")
        self._show(1)
        self.pulse.start()
        self.timer.start(500)
        self._tick()

    def _back(self):
        self._close_session()
        self._show(0)

    def _tick(self):
        s = self.session
        if s is None:
            return
        if s.used:
            self.timer.stop()
            self.pulse.stop()
            new = [d for i, d in self.server.registry.devices.items() if i not in self.known]
            self.new_device = max(new, key=lambda d: d.paired) if new else None
            name = self.new_device.name if self.new_device else "The device"
            self.done_title.setText(f"{name} is connected")
            self.done_text.setText("The first sync starts on its own and carries on in the background; you can "
                                   "close this. Its card on the Devices page shows how it's doing."
                                   if self.kind == "phone" else
                                   "It downloads the library now and merges its changes back from then on. Its card "
                                   "on the Devices page shows how it's doing.")
            self._show(2)
            return
        if not s.active:
            self.timer.stop()
            self.pulse.stop()
            self.waiting.setText("This code has expired or was typed wrong too often. Go back to get a new one.")
            self.countdown.setText("")
            return
        left = max(0, int(s.expires - time.time()))
        self.countdown.setText(f"The code works for {left // 60}:{left % 60:02d} more")

    def _close_session(self):
        self.timer.stop()
        self.pulse.stop()
        self.waiting.setText("Waiting for the device…")
        if self.session is not None and self.server.pairing is self.session:
            self.server.pairing = None      # a closed dialog shouldn't leave a code usable
        self.session = None

    def done(self, r):
        self._close_session()
        super().done(r)
