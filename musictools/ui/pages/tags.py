"""The rename and "tags from file names" dialogs (the Library page uses them)."""

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHeaderView, QRadioButton,
                               QTableWidget, QTableWidgetItem, QVBoxLayout)

from ...core import organize, tags
from ...core.util import SETTINGS, plural
from ..widgets import FormGrid, hbox, label

RENAME_PRESETS = ["{artist} - {title}", "{title} - {artist}", "{track:02} - {title}", "{track:02} {artist} - {title}",
                  "{albumartist}/{album}/{track:02} - {title}"]
PARSE_PRESETS = ["{artist} - {title}", "{title} - {artist}", "{track} - {title}", "{track}. {artist} - {title}",
                 "{track} {title}"]
MULTI = "(multiple values)"


def preview_table(headers):
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setShowGrid(False)
    t.setAlternatingRowColors(True)
    t.setEditTriggers(QAbstractItemView.NoEditTriggers)
    t.setSelectionMode(QAbstractItemView.NoSelection)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
    t.verticalHeader().setDefaultSectionSize(28)
    return t


class TemplateDialog(QDialog):
    """Shared shell for the rename and parse dialogs: template box, scope, live preview."""

    def __init__(self, parent, title, intro, presets, current, headers, n_selected):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(860, 560)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 20, 22, 18)
        lay.setSpacing(12)
        lay.addWidget(label(title, "cardTitle"))
        lay.addWidget(label(intro, "muted", wrap=True))
        self.template = QComboBox()
        self.template.setEditable(True)
        self.template.addItems(presets)
        self.template.setCurrentText(current)
        self.only_sel = QRadioButton(f"Selected tracks ({n_selected})")
        self.all = QRadioButton("All tracks in the library")
        (self.only_sel if n_selected > 1 else self.all).setChecked(True)
        self.only_sel.setEnabled(n_selected > 0)
        form = FormGrid()
        form.add("Pattern", self.template, tags.TEMPLATE_HELP)
        form.add("Apply to", hbox(self.only_sel, self.all, None, spacing=18))
        lay.addWidget(form)
        self.summary = label("", "muted")
        lay.addWidget(self.summary)
        self.table = preview_table(headers)
        lay.addWidget(self.table, 1)
        btns = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.ok = btns.button(QDialogButtonBox.Ok)
        self.ok.setText("Apply")
        self.ok.setProperty("kind", "primary")
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._timer = QTimer(self, singleShot=True, interval=200, timeout=self.update_preview)
        self.template.currentTextChanged.connect(lambda _: self._timer.start())
        self.only_sel.toggled.connect(lambda _: self._timer.start())

    def fill(self, rows, summary):
        self.table.setRowCount(0)
        self.table.setRowCount(min(len(rows), 1000))
        for r, row in enumerate(rows[:1000]):
            for c, val in enumerate(row):
                item = QTableWidgetItem(str(val))
                if c == 0:
                    item.setForeground(Qt.gray)
                self.table.setItem(r, c, item)
        self.summary.setText(summary)


class RenameDialog(TemplateDialog):
    def __init__(self, parent, selected, all_tracks):
        super().__init__(parent, "Rename files from tags",
                         "Builds each file name from its tags. Files stay in their folder unless the pattern "
                         "contains “/”. Phone copies and playlists are renamed to match.",
                         RENAME_PRESETS, SETTINGS["rename_template"], ["Current name", "New name"], len(selected))
        self.selected, self.all_tracks = selected, all_tracks
        self.moves = []
        self.update_preview()

    def tracks(self):
        return self.selected if self.only_sel.isChecked() else self.all_tracks

    def update_preview(self):
        tpl = self.template.currentText()
        try:
            root = SETTINGS.library if "/" in tpl else None
            self.moves = organize.plan_moves(self.tracks(), root, tpl)
        except (ValueError, KeyError, IndexError) as e:
            self.moves = []
            self.fill([], f"Pattern error: {e}")
            self.ok.setEnabled(False)
            return
        rows = []
        for src, dst in self.moves:
            try:
                new = dst.relative_to(SETTINGS.library).as_posix()
            except ValueError:
                new = dst.name
            rows.append((src.name, new))
        self.fill(rows, f"{len(self.moves)} of {plural(len(self.tracks()), 'file')} would be renamed.")
        self.ok.setEnabled(bool(self.moves))


class ParseDialog(TemplateDialog):
    def __init__(self, parent, selected, all_tracks):
        super().__init__(parent, "Tags from file names",
                         "Reads tags out of each file name using the pattern. Files that don't match are skipped.",
                         PARSE_PRESETS, PARSE_PRESETS[0], ["File", "Artist", "Title", "Other"], len(selected))
        self.selected, self.all_tracks = selected, all_tracks
        self.changes = []
        self.update_preview()

    def update_preview(self):
        tracks = self.selected if self.only_sel.isChecked() else self.all_tracks
        pat = self.template.currentText()
        self.changes, rows = [], []
        try:
            for t in tracks:
                parsed = tags.parse_filename(t.path.stem, pat)
                if not parsed:
                    continue
                diff = {k: v for k, v in parsed.items() if t.tag(k) != v}
                if diff:
                    self.changes.append((t, diff))
                    other = ", ".join(f"{k}={v}" for k, v in diff.items() if k not in ("artist", "title"))
                    rows.append((t.path.name, diff.get("artist", "·"), diff.get("title", "·"), other))
        except Exception as e:
            self.fill([], f"Pattern error: {e}")
            self.ok.setEnabled(False)
            return
        self.fill(rows, f"{len(self.changes)} of {plural(len(tracks), 'file')} would change (“·” = unchanged).")
        self.ok.setEnabled(bool(self.changes))
