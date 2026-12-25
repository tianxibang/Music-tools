"""The change log, as both the main PC and its followers show it: what changed where, and what became of it."""

import time

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QComboBox, QTableWidgetItem

from .. import theme
from ..widgets import button, hbox

KINDS = {"add": "Added", "delete": "Removed", "move": "Moved", "edit": "Tags changed", "replace": "Replaced",
         "conflict": "Conflict"}
STATES = {"here": ("Not sent yet", theme.WARN), "sent": ("Sent", theme.OK), "fetched": ("From the main PC", None),
          "combined": ("Merged", theme.OK), "conflict": ("Needs you", theme.ERR), "decided": ("Decided", None),
          "waiting": ("Waiting for OK", theme.WARN), "done": ("Done", theme.OK), "refused": ("Kept", theme.MUTED)}


def describe(e):
    what = KINDS.get(e.get("kind"), e.get("kind", ""))
    text = e.get("path", "")
    if e.get("to"):
        text += f"  →  {e['to']}"
    if e.get("detail"):
        text += f"  ({e['detail']})"
    return what, text


class ChangeLog:
    """A table of change log entries, newest first, with a filter by device. entries: a function giving them."""

    def __init__(self, entries, show_device=True, limit=500):
        from .devices import _table
        self.entries, self.limit, self.show_device = entries, limit, show_device
        headers = ["When"] + (["Device"] if show_device else []) + ["Change", "Song", "State"]
        widths = [130] + ([140] if show_device else []) + [110, 420]
        self.table = _table(headers, widths)
        self.table.setMinimumHeight(220)
        self.device = QComboBox()
        self.device.addItem("All devices", "")
        self.device.currentIndexChanged.connect(self.refresh)
        self.device.setVisible(show_device)
        self.hide_fetched = QComboBox()
        self.hide_fetched.addItem("Everything", "all")
        self.hide_fetched.addItem("Only changes made on devices", "mine")
        self.hide_fetched.currentIndexChanged.connect(self.refresh)
        refresh = button("", "ghost", "refresh", "Refresh")
        refresh.clicked.connect(self.refresh)
        self.bar = hbox(self.device, self.hide_fetched, None, refresh)
        self._shown = None

    def refresh(self):
        entries = self.entries()[-self.limit * 4:]
        devices = sorted({e.get("device", "") for e in entries} - {""})
        have = [self.device.itemData(i) for i in range(1, self.device.count())]
        if devices != have:
            current = self.device.currentData()
            self.device.blockSignals(True)
            self.device.clear()
            self.device.addItem("All devices", "")
            for d in devices:
                self.device.addItem(d, d)
            self.device.setCurrentIndex(max(0, self.device.findData(current)))
            self.device.blockSignals(False)
        want = self.device.currentData()
        if want:
            entries = [e for e in entries if e.get("device") == want]
        if self.hide_fetched.currentData() == "mine":
            entries = [e for e in entries if e.get("state") != "fetched"]
        entries = entries[-self.limit:][::-1]
        key = [(e.get("time"), e.get("state")) for e in entries]
        if key == self._shown:
            return
        self._shown = key
        self.table.setRowCount(len(entries))
        for r, e in enumerate(entries):
            what, text = describe(e)
            state, color = STATES.get(e.get("state"), (e.get("state", ""), None))
            cells = [time.strftime("%Y-%m-%d %H:%M", time.localtime(e.get("time", 0)))]
            if self.show_device:
                cells.append(e.get("device", ""))
            cells += [what, text, state]
            for c, value in enumerate(cells):
                item = QTableWidgetItem(value)
                if c == len(cells) - 2:
                    item.setToolTip(text)
                if c == len(cells) - 1 and color:
                    item.setForeground(QColor(color))
                item.setData(Qt.UserRole, e)
                self.table.setItem(r, c, item)
