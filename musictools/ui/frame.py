"""The app frame around the pages: the sidebar (collapsible), the Ctrl K palette and the Activity bar."""

import time

from PySide6.QtCore import QEasingCurve, QEvent, QObject, QRectF, QSize, Qt, QVariantAnimation, Signal
from PySide6.QtGui import QPainter, QPainterPath
from PySide6.QtWidgets import (QAbstractButton, QButtonGroup, QDialog, QFrame, QGraphicsDropShadowEffect,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QProgressBar, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ..core.util import APP_NAME, SETTINGS
from . import icons, theme
from .widgets import label

WIDE, NARROW = 236, 68


class KeyboardFocusOnly(QObject):
    """Buttons take focus from Tab, not from a click: Qt has no :focus-visible, so otherwise the focus ring
    stays on every button you click."""

    def eventFilter(self, obj, e):
        if e.type() == QEvent.MouseButtonPress and isinstance(obj, QAbstractButton) \
                and obj.focusPolicy() & Qt.ClickFocus:
            obj.setFocusPolicy(Qt.TabFocus)
        return False


# ------------------------------------------------------------------------------------------ sidebar

class NavButton(QAbstractButton):
    """One page in the sidebar: icon, name and an optional count; only the icon when collapsed."""

    def __init__(self, title, icon, parent=None):
        super().__init__(parent)
        self.title, self.icon_name, self.badge, self.collapsed = title, icon, "", False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedHeight(40)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setAccessibleName(title)
        self.setFocusPolicy(Qt.TabFocus)
        self._hover = False

    def set_badge(self, text):
        self.badge = str(text or "")
        self.setAccessibleDescription(f"{self.badge} waiting" if self.badge else "")
        self.update()

    def set_collapsed(self, on):
        self.collapsed = on
        self.setToolTip(self.title + (f" · {self.badge}" if self.badge else "") if on else "")
        self.update()

    def enterEvent(self, e):
        self._hover = True
        self.update()

    def leaveEvent(self, e):
        self._hover = False
        self.update()

    def sizeHint(self):
        return QSize(NARROW - 24, 40)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        on = self.isChecked()
        if on or self._hover or self.hasFocus():
            path = QPainterPath()
            path.addRoundedRect(r, 10, 10)
            p.fillPath(path, theme.qcolor(theme.ACCENT_SOFT if on else theme.HOVER))
            if self.hasFocus() and not on:
                p.setPen(theme.qcolor(theme.ACCENT_HI))
                p.drawPath(path)
        pm = icons.pixmap(self.icon_name, theme.ACCENT_HI if on else theme.MUTED, 18)
        p.drawPixmap(12, (self.height() - 18) // 2, pm)
        if self.badge:
            p.setPen(Qt.NoPen)
            if self.collapsed:                          # a dot on the icon
                p.setBrush(theme.qcolor(theme.ACCENT_HI))
                p.drawEllipse(QRectF(26, 9, 8, 8))
            else:
                f = theme.font("tiny", 600)
                p.setFont(f)
                w = max(20, p.fontMetrics().horizontalAdvance(self.badge) + 12)
                pill = QRectF(self.width() - w - 10, (self.height() - 20) / 2, w, 20)
                p.setBrush(theme.qcolor(theme.ACCENT_SOFT))
                p.drawRoundedRect(pill, 10, 10)
                p.setPen(theme.qcolor(theme.ACCENT_SOFT_TEXT))
                p.drawText(pill, Qt.AlignCenter, self.badge)
        if not self.collapsed:
            p.setFont(theme.font("body", 600 if on else 500))
            p.setPen(theme.qcolor(theme.TEXT if on or self._hover else theme.MUTED))
            p.drawText(QRectF(42, 0, self.width() - 42 - (44 if self.badge else 8), self.height()),
                       Qt.AlignVCenter | Qt.AlignLeft, self.title)


class Sidebar(QWidget):
    pageChosen = Signal(int)
    searchClicked = Signal()

    def __init__(self, sections, settings_page):
        """sections: [(heading or None, [(index, title, icon), …]), …]; settings_page: (index, title, icon)."""
        super().__init__()
        self.setObjectName("sidebar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.collapsed = bool(SETTINGS.get("sidebar_collapsed", False))
        self.setFixedWidth(NARROW if self.collapsed else WIDE)
        col = QVBoxLayout(self)
        col.setContentsMargins(12, 18, 12, 14)
        col.setSpacing(2)

        head = QHBoxLayout()
        head.setContentsMargins(6, 0, 0, 12)
        head.setSpacing(10)
        self.logo = QLabel()
        icons.bind_logo(self.logo, 30)
        self.name = label(APP_NAME, "brand")
        self.fold = QToolButton()
        self.fold.setProperty("kind", "ghost")
        self.fold.setCursor(Qt.PointingHandCursor)
        self.fold.setIconSize(QSize(16, 16))
        icons.bind(self.fold, "sidebar", "MUTED", size=16)
        self.fold.clicked.connect(self.toggle)
        head.addWidget(self.logo)
        head.addWidget(self.name, 1)
        head.addWidget(self.fold)
        col.addLayout(head)

        self.search = QPushButton()
        self.search.setObjectName("searchButton")
        self.search.setCursor(Qt.PointingHandCursor)
        self.search.setIconSize(QSize(16, 16))
        icons.bind(self.search, "search", "MUTED", size=16)
        self.search.clicked.connect(self.searchClicked)
        self.search.setAccessibleName("Search or do anything (Ctrl K)")
        col.addWidget(self.search)
        col.addSpacing(10)

        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons, self.headings = {}, []
        for heading, items in sections:
            if heading:
                h = label(heading.upper(), "navHeading")
                self.headings.append(h)
                col.addSpacing(8)
                col.addWidget(h)
            for idx, title, icon in items:
                col.addWidget(self._button(idx, title, icon))
        col.addStretch(1)
        col.addWidget(self._button(*settings_page))
        self._anim = None
        self._apply_collapsed()

    def _button(self, idx, title, icon):
        b = NavButton(title, icon)
        self.group.addButton(b, idx)
        b.clicked.connect(lambda _=False, i=idx: self.pageChosen.emit(i))
        self.buttons[idx] = b
        return b

    def select(self, idx):
        if idx in self.buttons:
            self.buttons[idx].setChecked(True)

    def set_badge(self, idx, text):
        if idx in self.buttons:
            self.buttons[idx].set_badge(text)
            self.buttons[idx].set_collapsed(self.collapsed)

    def toggle(self):
        self.set_collapsed(not self.collapsed)

    def set_collapsed(self, on, animate=True):
        self.collapsed = on
        SETTINGS["sidebar_collapsed"] = on
        SETTINGS.save()
        if on:
            self._apply_collapsed()             # hide the words first, then shrink
        start, end = self.width(), NARROW if on else WIDE
        if not animate or start == end:
            self.setFixedWidth(end)
            self._apply_collapsed()
            return
        self._anim = QVariantAnimation(self, startValue=start, endValue=end, duration=200,
                                       easingCurve=QEasingCurve.OutCubic)
        self._anim.valueChanged.connect(lambda v: self.setFixedWidth(int(v)))
        self._anim.finished.connect(self._apply_collapsed)
        self._anim.start()

    def _apply_collapsed(self):
        on = self.collapsed
        self.name.setVisible(not on)
        self.logo.setVisible(not on)
        for h in self.headings:
            h.setVisible(not on)
        for b in self.buttons.values():
            b.set_collapsed(on)
        self.search.setText("" if on else "  Search or do…")
        self.search.setToolTip("Search or do anything (Ctrl K)" if on else "")
        self.search.setProperty("collapsed", on)
        self.search.style().unpolish(self.search)
        self.search.style().polish(self.search)
        tip = "Show the sidebar (Ctrl B)" if on else "Collapse the sidebar (Ctrl B)"
        self.fold.setToolTip(tip)
        self.fold.setAccessibleName(tip)


# ------------------------------------------------------------------------------------------ Ctrl K

class CommandPalette(QDialog):
    """Search songs, pages and actions in one box. Entries come from the main window each time it opens."""

    def __init__(self, win):
        super().__init__(win, Qt.Popup | Qt.FramelessWindowHint)
        self.win = win
        self.setObjectName("palette")
        self.setAttribute(Qt.WA_TranslucentBackground)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        card = QFrame()
        card.setObjectName("paletteCard")
        shadow = QGraphicsDropShadowEffect(card)
        shadow.setBlurRadius(48)
        shadow.setOffset(0, 16)
        shadow.setColor(theme.qcolor("rgba(0, 0, 0, 0.45)"))
        card.setGraphicsEffect(shadow)
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.setSpacing(6)
        self.box = QLineEdit()
        self.box.setObjectName("paletteBox")
        self.box.setPlaceholderText("Search songs, pages and actions…")
        icons.bind(self.box.addAction(icons.themed("search"), QLineEdit.LeadingPosition), "search", "MUTED")
        self.box.textChanged.connect(self._fill)
        self.box.installEventFilter(self)
        self.list = QListWidget()
        self.list.setObjectName("paletteList")
        self.list.setIconSize(QSize(16, 16))
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemActivated.connect(self._run)
        self.list.itemClicked.connect(self._run)
        self.hint = label("↑ ↓ to choose · Enter to open · Esc to close", "hint")
        self.hint.setContentsMargins(10, 2, 10, 4)
        lay.addWidget(self.box)
        lay.addWidget(self.list)
        lay.addWidget(self.hint)
        self.entries = []

    def open_(self):
        self.entries = self.win.palette_entries()
        self.box.clear()
        self._fill("")
        w = min(640, self.win.width() - 80)
        self.setFixedWidth(w + 48)
        top = self.win.mapToGlobal(self.win.rect().topLeft())
        self.move(top.x() + (self.win.width() - self.width()) // 2, top.y() + 70)
        self.show()
        self.box.setFocus()

    def _fill(self, text):
        words = text.lower().split()
        self.list.clear()
        shown = {}
        for e in self.entries:
            hay = (e["title"] + " " + e.get("hint", "") + " " + e.get("keywords", "")).lower()
            if words and not all(w in hay for w in words):
                continue
            group = e["group"]
            if shown.get(group, 0) >= (6 if group == "Songs" else 8) or (group == "Songs" and not words):
                continue
            if group not in shown:
                head = QListWidgetItem(group)
                head.setFlags(Qt.NoItemFlags)
                head.setData(Qt.UserRole + 1, "head")
                head.setForeground(theme.qcolor(theme.MUTED))
                head.setFont(theme.font("tiny", 600))
                self.list.addItem(head)
                shown[group] = 0
            item = QListWidgetItem(icons.themed(e.get("icon", "chev_right"), "MUTED", size=16), e["title"])
            if e.get("hint"):
                item.setText(f"{e['title']}    ·    {e['hint']}")
            item.setData(Qt.UserRole, e["run"])
            item.setSizeHint(QSize(0, 38))
            self.list.addItem(item)
            shown[group] += 1
        if not shown:
            none = QListWidgetItem("Nothing found")
            none.setFlags(Qt.NoItemFlags)
            self.list.addItem(none)
        self._move(0, first=True)
        rows = sum(self.list.sizeHintForRow(r) if self.list.item(r).sizeHint().height() <= 0
                   else self.list.item(r).sizeHint().height() for r in range(self.list.count()))
        self.list.setFixedHeight(min(rows + 8, 360))
        self.adjustSize()

    def _move(self, step, first=False):
        n = self.list.count()
        row = -1 if first else self.list.currentRow()
        for _ in range(n):
            row = (row + (1 if first or step > 0 else -1)) % n if n else -1
            it = self.list.item(row)
            if it is not None and it.flags() & Qt.ItemIsEnabled:
                self.list.setCurrentRow(row)
                return

    def eventFilter(self, obj, e):
        if obj is self.box and e.type() == e.Type.KeyPress:
            k = e.key()
            if k in (Qt.Key_Down, Qt.Key_Up):
                self._move(1 if k == Qt.Key_Down else -1)
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
            if k == Qt.Key_Escape:
                self.close()
                return True
        return super().eventFilter(obj, e)

    def _run(self, item):
        if item is None or not item.flags() & Qt.ItemIsEnabled:
            return
        run = item.data(Qt.UserRole)
        self.close()
        if callable(run):
            run()


# ------------------------------------------------------------------------------------------ Activity

class ActivityPanel(QFrame):
    """What is running, what ran today (most recent first) and the full log of the last job."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("activityPanel")
        self.setAttribute(Qt.WA_StyledBackground)
        shadow = QGraphicsDropShadowEffect(self)
        shadow.setBlurRadius(44)
        shadow.setOffset(0, 12)
        shadow.setColor(theme.qcolor("rgba(0, 0, 0, 0.4)"))
        self.setGraphicsEffect(shadow)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 16, 18, 16)
        lay.setSpacing(8)
        self.now_head = label("Now", "sectionLabel")
        self.now = label("Nothing is running.", "muted", wrap=True)
        self.hist_head = label("Earlier", "sectionLabel")
        self.history = QListWidget()
        self.history.setObjectName("activityList")
        self.history.setFocusPolicy(Qt.NoFocus)
        self.history.setIconSize(QSize(16, 16))
        self.empty = label("Finished jobs show up here, with what they did.", "muted")
        self.details_btn = QPushButton("Show details")
        self.details_btn.setProperty("kind", "ghost")
        self.details_btn.setCheckable(True)
        self.details_btn.toggled.connect(self._details)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        self.log.setFont(theme.mono_font())
        self.log.setMaximumBlockCount(5000)
        self.log.setLineWrapMode(QPlainTextEdit.NoWrap)
        self.log.setPlaceholderText("The last job's full output shows here.")
        self.log.hide()
        for w in (self.now_head, self.now, self.hist_head, self.history, self.empty):
            lay.addWidget(w)
        foot = QHBoxLayout()
        foot.addWidget(self.details_btn)
        foot.addStretch(1)
        lay.addLayout(foot)
        lay.addWidget(self.log, 1)
        self.hide()

    def add_changes(self, widget):
        """The list of recent changes (with Undo), above what ran."""
        lay = self.layout()
        i = lay.indexOf(self.hist_head)
        lay.insertWidget(i, label("Changes", "sectionLabel"))
        lay.insertWidget(i + 1, widget)

    def _details(self, on):
        self.log.setVisible(on)
        self.details_btn.setText("Hide details" if on else "Show details")
        self.place_panel()


class ActivityBar(QWidget):
    """The strip under every page: the running job with its progress, and a button for the Activity panel."""

    def __init__(self, jobs, overlay_parent):
        super().__init__()
        self.jobs = jobs
        self.setObjectName("activityBar")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedHeight(52)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(24, 0, 16, 0)
        lay.setSpacing(12)
        self.icon = QLabel()
        self.icon.setFixedSize(18, 18)
        self.title = label("", "activityTitle")
        self.text = label("", "muted")
        self.text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.bar = QProgressBar()
        self.bar.setTextVisible(False)
        self.bar.setFixedWidth(220)
        self.cancel = QPushButton("Cancel")
        self.cancel.setProperty("kind", "ghost")
        self.cancel.clicked.connect(jobs.cancel)
        self.toggle_btn = QPushButton("Activity")
        self.toggle_btn.setProperty("kind", "ghost")
        self.toggle_btn.setCheckable(True)
        self.toggle_btn.setCursor(Qt.PointingHandCursor)
        self.toggle_btn.setAccessibleName("Activity: what is running and what ran")
        icons.bind(self.toggle_btn, "chev_up", "MUTED", size=14)
        self.toggle_btn.setLayoutDirection(Qt.RightToLeft)
        self.toggle_btn.toggled.connect(self.show_panel)
        for w in (self.icon, self.title):
            lay.addWidget(w)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.bar)
        lay.addWidget(self.cancel)
        lay.addWidget(self.toggle_btn)
        self.panel = ActivityPanel(overlay_parent)
        self.panel.place_panel = self.place_panel
        overlay_parent.place_panel = self.place_panel
        self.overlay_parent = overlay_parent
        self.entries = []
        self._idle()
        jobs.busyChanged.connect(self._busy)
        jobs.progressed.connect(self._progress)
        jobs.logged.connect(self._logged)
        jobs.finished.connect(self._finished)
        jobs.cancelling.connect(self._cancelling)

    # --- states
    def _idle(self):
        self.bar.hide()
        self.cancel.hide()
        self.title.setText("")
        last = self.entries[0] if self.entries else None
        if last:
            self.text.setText(f"{last['when']} · {last['name']}: {last['summary'] or self._outcome_word(last)}")
            icons.bind(self.icon, *self._outcome_icon(last["outcome"]), size=16, as_pixmap=True)
        else:
            self.text.setText("Ready")
            icons.bind(self.icon, "check", "FAINT", size=16, as_pixmap=True)

    def _busy(self, busy):
        if busy:
            self.title.setText(self.jobs.name)
            self.text.setText("Working…")
            self.bar.setRange(0, 0)
            self.bar.show()
            self.cancel.setEnabled(True)
            self.cancel.setText("Cancel")
            self.cancel.show()
            icons.bind(self.icon, "refresh", "ACCENT_HI", size=16, as_pixmap=True)
            self.panel.log.clear()
            self.panel.now.setText(f"{self.jobs.name} · working…")
        else:
            self.panel.now.setText("Nothing is running.")
            self._idle()

    def _cancelling(self):
        self.cancel.setEnabled(False)
        self.cancel.setText("Stopping…")
        self.text.setText("Stopping…")
        self.panel.now.setText(f"{self.jobs.name} · stopping…")

    def _progress(self, done, total, text):
        if self.jobs.ctx is not None and self.jobs.ctx.cancelled:
            return                              # keep saying "Stopping…"
        self.bar.setRange(0, max(total, 1))
        self.bar.setValue(done)
        msg = text or f"{done} of {total}"
        self.text.setText(msg)
        self.panel.now.setText(f"{self.jobs.name} · {msg}")

    def _logged(self, msg, level):
        import html
        color = theme.LEVEL_COLORS.get(level, theme.TEXT)
        weight = "font-weight:600;" if level == "head" else ""
        text = html.escape(msg).replace(" ", "&nbsp;") or "&nbsp;"
        self.panel.log.appendHtml(f'<span style="color:{color};{weight}">{text}</span>')

    def _finished(self, name, outcome, summary):
        entry = {"name": name, "outcome": outcome, "summary": summary, "when": time.strftime("%H:%M")}
        self.entries.insert(0, entry)
        del self.entries[50:]
        item = QListWidgetItem(f"{entry['when']}   {name}: {summary or self._outcome_word(entry)}")
        icons.bind(item, *self._outcome_icon(outcome), size=16)
        item.setToolTip(summary)
        item.setSizeHint(QSize(0, 34))
        self.panel.history.insertItem(0, item)
        self.panel.empty.hide()
        self._idle()

    @staticmethod
    def _outcome_word(e):
        return {"ok": "done", "error": "failed", "cancelled": "cancelled"}[e["outcome"]]

    @staticmethod
    def _outcome_icon(outcome):
        return {"ok": ("check", "OK"), "error": ("alert", "ERR"), "cancelled": ("stop", "WARN")}[outcome]

    # --- the panel
    def show_panel(self, on):
        self.panel.setVisible(on)
        if on:
            self.place_panel()
            self.panel.raise_()

    def place_panel(self):
        host = self.overlay_parent
        w = min(620, host.width() - 32)
        h = min(host.height() - 40, 640 if self.panel.log.isVisible() else 480)
        pos = self.mapTo(host, self.rect().topRight())
        self.panel.setGeometry(pos.x() - w - 12, pos.y() - h - 8, w, h)
