"""Undo in the window: the toast that says what just changed (with Undo), Ctrl+Z, and the list of recent changes in
the Activity panel."""

import time
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QPoint, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import (QFrame, QGraphicsOpacityEffect, QHBoxLayout, QMessageBox, QPushButton, QSizePolicy,
                               QVBoxLayout, QWidget)

from ..core import undo
from ..core.jobs import EXCLUSIVE, Context
from ..core.util import SETTINGS
from .widgets import label

QUICK = 25          # undoing this many files or fewer happens at once; more runs as a job


class Toast(QFrame):
    """A short note at the bottom of the window: what just happened, and Undo. Slides up, fades away after a few
    seconds (not while the mouse is on it)."""

    SHOW_MS = 8000

    def __init__(self, host, above):
        """host: the widget it floats over; above: the widget it sits just above (the Activity bar)."""
        super().__init__(host)
        self.host, self.above = host, above
        self.setObjectName("toast")
        self.setAttribute(Qt.WA_StyledBackground)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(18, 6, 6, 6)
        lay.setSpacing(14)
        self.text = label("", "toastText")
        lay.addWidget(self.text)
        self.action = QPushButton("Undo")
        self.action.setObjectName("toastAction")
        self.action.setCursor(Qt.PointingHandCursor)
        self.action.clicked.connect(self._act)
        lay.addWidget(self.action)
        close = QPushButton("✕")
        close.setObjectName("toastClose")
        close.setCursor(Qt.PointingHandCursor)
        close.setAccessibleName("Close")
        close.clicked.connect(self.dismiss)
        lay.addWidget(close)
        self.setFixedHeight(48)
        self._fade = QGraphicsOpacityEffect(self)
        self._fade.setOpacity(1.0)
        self.setGraphicsEffect(self._fade)
        self._slide = QPropertyAnimation(self, b"pos", self)
        self._slide.setDuration(240)
        self._slide.setEasingCurve(QEasingCurve.OutCubic)
        self._out = QPropertyAnimation(self._fade, b"opacity", self)
        self._out.setDuration(200)
        self._out.setEndValue(0.0)
        self._out.finished.connect(self.hide)
        self.timer = QTimer(self, singleShot=True, interval=self.SHOW_MS, timeout=self.dismiss)
        self.on_action = None
        host.installEventFilter(self)
        self.hide()

    def show_(self, text, action=None, action_text="Undo"):
        self.text.setText(text)
        self.on_action = action
        self.action.setText(action_text)
        self.action.setVisible(action is not None)
        self.adjustSize()
        self.resize(min(self.sizeHint().width(), self.host.width() - 48), 48)
        self._out.stop()
        self._fade.setOpacity(1.0)
        end = self._spot()
        self._slide.stop()
        self._slide.setStartValue(end + QPoint(0, 16))
        self._slide.setEndValue(end)
        self.show()
        self.raise_()
        self._slide.start()
        self.timer.start()

    def _spot(self):
        top = self.above.mapTo(self.host, QPoint(0, 0)).y() if self.above.isVisible() else self.host.height()
        return QPoint(24, top - self.height() - 12)

    def _act(self):
        fn = self.on_action
        self.dismiss(at_once=True)
        if fn:
            fn()

    def dismiss(self, at_once=False):
        self.timer.stop()
        if at_once or not self.isVisible():
            self.hide()
        else:
            self._out.setStartValue(self._fade.opacity())
            self._out.start()

    def enterEvent(self, e):
        self.timer.stop()
        self._out.stop()
        self._fade.setOpacity(1.0)
        super().enterEvent(e)

    def leaveEvent(self, e):
        if self.isVisible():
            self.timer.start(3000)
        super().leaveEvent(e)

    def eventFilter(self, obj, e):
        if obj is self.host and e.type() == QEvent.Resize and self.isVisible():
            self.move(self._spot())
        return False


class RecentChanges(QWidget):
    """The Activity panel's list of recent changes, each with Undo."""

    SHOWN = 6

    def __init__(self, undoer):
        super().__init__()
        self.undoer = undoer
        self.rows = QVBoxLayout(self)
        self.rows.setContentsMargins(0, 0, 0, 0)
        self.rows.setSpacing(2)
        self.refresh()

    def refresh(self):
        while self.rows.count():
            w = self.rows.takeAt(0).widget()
            if w:
                w.deleteLater()
        entries = undo.log().recent(self.SHOWN)
        if not entries:
            self.rows.addWidget(label("Changes you make show up here, so you can undo them.", "muted", wrap=True))
            return
        for e in entries:
            row = QWidget()
            rl = QHBoxLayout(row)
            rl.setContentsMargins(4, 2, 0, 2)
            rl.setSpacing(10)
            when = label(time.strftime("%H:%M", time.localtime(e["time"])), "muted")
            if time.time() - e["time"] > 86400:
                when.setText(time.strftime("%d %b", time.localtime(e["time"])).lstrip("0"))
            rl.addWidget(when)
            title = label(e["title"], "muted" if e["state"] != "done" else None)
            title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            title.setToolTip(e["title"])
            rl.addWidget(title, 1)
            if e["state"] == "done":
                b = QPushButton("Undo")
                b.setProperty("kind", "ghost")
                b.setCursor(Qt.PointingHandCursor)
                b.clicked.connect(lambda _=False, i=e["id"]: self.undoer.undo(i))
                rl.addWidget(b)
            else:
                rl.addWidget(label("Undone", "muted"))
            self.rows.addWidget(row)


class Undoer(QObject):
    """Notes changes (with a toast offering Undo) and takes them back: the last one with Ctrl+Z, any recent one
    from the Activity panel."""

    def __init__(self, win, host, above):
        super().__init__(win)
        self.win = win
        self.toast = Toast(host, above)
        self.recent = RecentChanges(self)
        self.after = {}             # kind of follow-up ("reopen") → fn(values): what an undo needs besides files

    def changed(self, entry, text=None):
        """A change was made (entry from the undo log, or None when nothing can be undone)."""
        self.recent.refresh()
        if entry is None:
            if text:
                self.toast.show_(text)
            return
        self.toast.show_(text or entry["title"], lambda i=entry["id"]: self.undo(i))

    def say(self, text):
        self.toast.show_(text)

    def undo(self, entry_id=None):
        log = undo.log()
        entry = log.get(entry_id) if entry_id else log.latest()
        if entry is None or entry["state"] != "done":
            self.say("Nothing to undo" if entry is None else "That change was already undone")
            return
        on_tags = None
        if SETTINGS["role"] == "follower":
            on_tags = self.win.follower.record_tag_edit

        def work(ctx):
            return log.undo(ctx, entry["id"], SETTINGS.library, SETTINGS.opus, on_tags)

        def done(res):
            if not res:
                return
            ok, problems = res
            self._refresh(entry)
            for key, fn in self.after.items():
                if entry.get(key):
                    fn(entry[key])
            self.recent.refresh()
            text = undo.describe(entry, ok, problems)
            if len(problems) > 1:
                QMessageBox.information(self.win, "Undo", text + "\n\n" + "\n".join(problems[:15]))
            self.say(text)

        if len(entry["items"]) <= QUICK and not self.win.jobs.busy:
            if not EXCLUSIVE.acquire(blocking=False):
                self.say("A job is running: undo when it's finished")
                return
            try:
                res = work(Context())
            except Exception as e:
                res = (0, [str(e)])
            finally:
                EXCLUSIVE.release()
            done(res)
        else:
            self.win.jobs.start(f"Undoing: {entry['title']}", work, on_done=done)

    def _refresh(self, entry):
        if entry["kind"] in ("moves", "trash"):
            self.win.store.reload()
        else:
            self.win.store.reread([Path(i["path"]) for i in entry["items"] if isinstance(i, dict)])
        for p in self.win.pages:
            if hasattr(p, "after_undo"):
                p.after_undo(entry)
