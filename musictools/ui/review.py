"""The Review sheet: what a change to your files will do, row by row, before it happens. Untick what shouldn't
change; the button says exactly what happens. Replaces the old "dry run" switches: and afterwards, Undo."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QTableWidget, QTableWidgetItem,
                               QVBoxLayout)

from ..core.util import plural
from .widgets import button, label

LIMIT = 5000        # rows shown; more are still done, the sheet says so


class ReviewSheet(QDialog):
    def __init__(self, parent, title, text, headers, rows, action, noun=("file", "files"), note=None,
                 danger=False, undoable=True):
        """rows: [(cells, payload)]; action: the button's verb ("Move", "Move to the trash"); noun: what the rows
        are, singular and plural. chosen() gives the payloads of the ticked rows."""
        super().__init__(parent)
        self.setWindowTitle(title)
        self.rows, self.action, self.noun = rows, action, noun
        lay = QVBoxLayout(self)
        lay.setContentsMargins(26, 24, 26, 20)
        lay.setSpacing(14)
        lay.addWidget(label(title, "dialogTitle"))
        lay.addWidget(label(text, "muted", wrap=True))
        self.table = QTableWidget(min(len(rows), LIMIT), len(headers))
        self.table.setObjectName("reviewTable")
        self.table.setHorizontalHeaderLabels(headers)
        self.table.verticalHeader().hide()
        self.table.setShowGrid(False)
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionMode(QAbstractItemView.NoSelection)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.verticalHeader().setDefaultSectionSize(30)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setWordWrap(False)
        self.table.setTextElideMode(Qt.ElideMiddle)
        for r, (cells, _payload) in enumerate(rows[:LIMIT]):
            for c, value in enumerate(cells):
                item = QTableWidgetItem(str(value))
                item.setToolTip(str(value))
                if c == 0:
                    item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
                    item.setCheckState(Qt.Checked)
                self.table.setItem(r, c, item)
        self.table.itemChanged.connect(self._count)
        lay.addWidget(self.table, 1)
        if len(rows) > LIMIT:
            lay.addWidget(label(f"Showing the first {LIMIT:,}; the other {len(rows) - LIMIT:,} are included too.",
                                "hint"))
        foot = QHBoxLayout()
        foot.setSpacing(10)
        all_ = button("All", "ghost")
        none = button("None", "ghost")
        all_.clicked.connect(lambda: self._tick_all(True))
        none.clicked.connect(lambda: self._tick_all(False))
        foot.addWidget(all_)
        foot.addWidget(none)
        hint = note or ("You can undo this afterwards (Ctrl+Z, or in Activity)." if undoable else "")
        if hint:
            foot.addWidget(label(hint, "hint", wrap=True), 1)
        else:
            foot.addStretch(1)
        cancel = button("Cancel", "ghost")
        cancel.clicked.connect(self.reject)
        self.go = button("", "danger" if danger else "primary")
        self.go.clicked.connect(self.accept)
        self.go.setDefault(True)
        foot.addWidget(cancel)
        foot.addWidget(self.go)
        lay.addLayout(foot)
        self.resize(900, 600)
        self._count()

    def _tick_all(self, on):
        self.table.blockSignals(True)
        for r in range(self.table.rowCount()):
            self.table.item(r, 0).setCheckState(Qt.Checked if on else Qt.Unchecked)
        self.table.blockSignals(False)
        self._count()

    def _ticked(self):
        shown = [self.table.item(r, 0).checkState() == Qt.Checked for r in range(self.table.rowCount())]
        return shown + [True] * (len(self.rows) - len(shown))

    def _count(self, *_):
        n = sum(self._ticked())
        self.go.setText(f"{self.action} {plural(n, *self.noun)}")
        self.go.setEnabled(n > 0)

    def chosen(self):
        return [payload for (_, payload), on in zip(self.rows, self._ticked()) if on]


def review(parent, *args, **kwargs):
    """Show the sheet; the chosen payloads, or None when cancelled."""
    sheet = ReviewSheet(parent, *args, **kwargs)
    return sheet.chosen() if sheet.exec() == QDialog.Accepted else None
