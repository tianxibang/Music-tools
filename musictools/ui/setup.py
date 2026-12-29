"""First-run setup: a few questions, one per screen, so a new install works the way you want from the start.

It shows on the very first start (people who already have settings never see it) and from Settings › Run setup
again. Every answer is an ordinary setting, so all of it can be changed later on the Settings page.
"""

import os
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QObject, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (QButtonGroup, QDialog, QFileDialog, QFrame, QGraphicsOpacityEffect, QGridLayout,
                               QHBoxLayout, QLabel, QProgressBar, QPushButton, QScrollArea, QStackedWidget,
                               QVBoxLayout, QWidget)

from ..core.util import AUDIO_EXTS, SETTINGS, find_tool, plural
from . import icons, theme
from .widgets import PathPicker, Toggle, button, label

STEPS = ["Welcome", "Look", "This computer", "Folders", "Phone copies", "Phone", "Automation", "Tools", "Done"]

ROLES = [("main", "Main library", "Your music lives here. Your phone and other computers sync with it.", "disk"),
         ("follower", "Follows another PC", "Keeps its own copy of the main PC's library and merges changes "
          "both ways.", "link"),
         ("solo", "On its own", "Just this computer. You can connect devices later.", "home")]
THEMES = [("system", "Same as the system", "Dark or light, following your desktop."),
          ("dark", "Dark", "Easy on the eyes, made for album covers."),
          ("light", "Light", "Bright and crisp.")]
QUALITY = [(96, "Small", "96 kbps · fits the most songs on the phone"),
           (128, "Recommended", "128 kbps · sounds like the original to most people"),
           (160, "High", "160 kbps · for good headphones"),
           (192, "Highest", "192 kbps · the largest copies")]
PHONE = [("app", "With the Music Tools app", "Syncs over Wi-Fi by itself, and sends new music and edits back."),
         ("adb", "Over a cable, without the app", "Copies the songs with Android's developer tools when you "
          "sync."),
         ("later", "No phone, or later", "You can add one any time on the Devices page.")]
GETS = [("flac", "The songs", "The full-quality library, like the main PC."),
        ("opus", "The phone copies", "Small copies only: saves space on a laptop."),
        ("both", "Both", "The songs and the phone copies.")]
NEW_MUSIC = [("auto", "Add it at once", "With an Undo, in case it wasn't what you wanted."),
             ("ask", "Show me first", "See what would be added, and tick what to keep.")]
CONFLICTS = [("ask", "Ask me", "You pick the version, field by field."),
             ("main", "The main PC wins", "Changes made here give way."),
             ("newest", "The newest wins", "Whichever change was made last.")]
TOOLS = [("ffmpeg", "ffmpeg", "Needed: makes the phone copies, measures the volume, checks songs."),
         ("opusenc", "opusenc", "Optional: makes slightly better phone copies than ffmpeg."),
         ("adb", "adb", "For syncing a phone over a cable.")]


def _count(folder):
    """How many songs are in a folder (stops counting at 100 000)."""
    n = 0
    try:
        for _root, _dirs, files in os.walk(folder):
            n += sum(1 for f in files if os.path.splitext(f)[1].lower() in AUDIO_EXTS)
            if n > 100_000:
                break
    except OSError:
        pass
    return n


class _Counted(QObject):
    done = Signal(str, int)


class Tile(QPushButton):
    """One answer to pick: a title, a line about it, and an optional icon."""

    def __init__(self, title, text, icon=None):
        super().__init__()
        self.setObjectName("choice")
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(20, 18, 20, 18)
        lay.setSpacing(8)
        if icon:
            badge = QLabel()
            badge.setObjectName("setupBadge")
            badge.setFixedSize(44, 44)
            badge.setAlignment(Qt.AlignCenter)
            icons.bind(badge, icon, "ACCENT_HI", size=22, as_pixmap=True)
            lay.addWidget(badge)
        lay.addWidget(label(title, "choiceValue"))
        lay.addWidget(label(text, "muted", wrap=True))
        lay.addStretch(1)
        self.setMinimumHeight(196 if icon else 112)
        self.setAccessibleName(f"{title}. {text}")


class Choices(QWidget):
    """Tiles in a row (or a grid), of which one is picked."""
    picked = Signal(object)

    def __init__(self, options, value, columns=None, icons_=False):
        super().__init__()
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.values = []
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(14)
        columns = columns or len(options)
        for i, opt in enumerate(options):
            key, title, text = opt[:3]
            tile = Tile(title, text, opt[3] if icons_ and len(opt) > 3 else None)
            self.group.addButton(tile, i)
            self.values.append(key)
            grid.addWidget(tile, i // columns, i % columns)
        for c in range(columns):
            grid.setColumnStretch(c, 1)
        self.set(value)
        self.group.idClicked.connect(lambda i: self.picked.emit(self.values[i]))

    def set(self, value):
        if value in self.values:
            self.group.button(self.values.index(value)).setChecked(True)

    def value(self):
        i = self.group.checkedId()
        return self.values[i] if i >= 0 else self.values[0]


class Swatch(QPushButton):
    def __init__(self, name):
        super().__init__()
        self.name = name
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFixedSize(44, 44)
        self.setAccessibleName(f"{name.title()} accent")
        self.setToolTip(name.title())

    def restyle(self):
        c = theme.ACCENTS[self.name][theme.MODE]["ACCENT"]
        self.setStyleSheet(f"QPushButton {{ background: {c}; border-radius: 22px; border: 3px solid {theme.BG}; }}"
                           f"QPushButton:checked {{ border: 3px solid {theme.TEXT}; }}"
                           f"QPushButton:focus {{ border: 3px solid {theme.ACCENT_HI}; }}")


class SetupWizard(QDialog):
    """The questions, one screen each. values() gives the answers as settings (only after it's accepted)."""

    def __init__(self, parent=None, first_run=True):
        super().__init__(parent)
        self.first_run = first_run
        self.setWindowTitle("Set up Music Tools")
        self.setObjectName("setup")
        self.resize(1180, 760)
        self.setMinimumSize(980, 660)
        self.counts = {}
        self._counted = _Counted()
        self._counted.done.connect(self._show_count)
        self._start = (SETTINGS["theme"], SETTINGS["accent"])
        self.skipped = False

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addWidget(self._rail())
        main = QVBoxLayout()
        main.setContentsMargins(0, 0, 0, 0)
        main.setSpacing(0)
        self.bar = QProgressBar()
        self.bar.setObjectName("setupProgress")
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(4)
        main.addWidget(self.bar)
        self.bar_anim = QPropertyAnimation(self.bar, b"value", self)
        self.bar_anim.setDuration(400)
        self.bar_anim.setEasingCurve(QEasingCurve.OutCubic)
        self.pages = QStackedWidget()
        main.addWidget(self.pages, 1)
        main.addWidget(self._footer())
        root.addLayout(main, 1)

        for build in (self._welcome, self._look, self._computer, self._folders, self._quality, self._phone,
                      self._automation, self._tools, self._done):
            page = build()
            scroll = QScrollArea()
            scroll.setObjectName("setupScroll")
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setWidget(page)
            self.pages.addWidget(scroll)
        self.fade = QGraphicsOpacityEffect(self.pages)
        self.fade.setOpacity(1.0)
        self.pages.setGraphicsEffect(self.fade)
        self.fade_anim = QPropertyAnimation(self.fade, b"opacity", self)
        self.fade_anim.setDuration(260)
        self.fade_anim.setEasingCurve(QEasingCurve.OutCubic)
        theme._notifier().changed.connect(self._restyle)
        self._restyle()
        self.go(0, animate=False)

    # --- frame

    def _rail(self):
        rail = QFrame()
        rail.setObjectName("setupRail")
        rail.setFixedWidth(280)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(26, 36, 26, 28)
        lay.setSpacing(4)
        head = QHBoxLayout()
        head.setSpacing(10)
        logo = QLabel()
        logo.setObjectName("setupLogo")
        logo.setFixedSize(32, 32)
        logo.setAlignment(Qt.AlignCenter)
        icons.bind_logo(logo, 32)
        head.addWidget(logo)
        head.addWidget(label("Set up Music Tools", "choiceValue"))
        head.addStretch(1)
        lay.addLayout(head)
        lay.addSpacing(24)
        self.rail_rows = []
        for i, name in enumerate(STEPS):
            row = QFrame()
            row.setObjectName("setupStep")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 8, 12, 8)
            rl.setSpacing(12)
            dot = QLabel(str(i + 1))
            dot.setObjectName("setupDot")
            dot.setFixedSize(24, 24)
            dot.setAlignment(Qt.AlignCenter)
            text = QLabel(name)
            text.setObjectName("setupStepName")
            rl.addWidget(dot)
            rl.addWidget(text, 1)
            lay.addWidget(row)
            self.rail_rows.append((row, dot, text))
        lay.addStretch(1)
        lay.addWidget(label("Everything here can be changed later in Settings.", "hint", wrap=True))
        return rail

    def _footer(self):
        foot = QWidget()
        lay = QHBoxLayout(foot)
        lay.setContentsMargins(72, 16, 72, 28)
        lay.setSpacing(12)
        self.back_btn = button("Back", "ghost")
        self.back_btn.clicked.connect(lambda: self.go(self.pages.currentIndex() - 1))
        self.skip_btn = button("Skip setup" if self.first_run else "Cancel", "ghost")
        self.skip_btn.setToolTip("Start with the usual settings: you can change everything in Settings"
                                 if self.first_run else "Keep the settings as they were")
        self.skip_btn.clicked.connect(self.skip)
        self.step_text = label("", "muted")
        self.next_btn = button("Get started", "primary")
        self.next_btn.setObjectName("setupNext")
        self.next_btn.setDefault(True)
        self.next_btn.clicked.connect(self.next)
        lay.addWidget(self.back_btn)
        lay.addWidget(self.skip_btn)
        lay.addStretch(1)
        lay.addWidget(self.step_text)
        lay.addWidget(self.next_btn)
        return foot

    def _page(self, title, text=None):
        page = QWidget()
        page.setObjectName("setupPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(72, 56, 72, 24)
        lay.setSpacing(26)
        head = QVBoxLayout()
        head.setSpacing(8)
        head.addWidget(label(title, "setupTitle", wrap=True))
        if text is not None:
            head.addWidget(label(text, "setupLead", wrap=True))
        lay.addLayout(head)
        return page, lay

    # --- the screens

    def _welcome(self):
        page = QWidget()
        page.setObjectName("setupPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(72, 96, 72, 24)
        lay.setSpacing(22)
        self.hero = QLabel()
        self.hero.setObjectName("setupHero")
        self.hero.setFixedSize(88, 88)
        self.hero.setAlignment(Qt.AlignCenter)
        icons.bind_logo(self.hero, 88)
        lay.addWidget(self.hero)
        lay.addWidget(label("Welcome to Music Tools" if self.first_run else "Set up Music Tools again",
                            "setupBig", wrap=True))
        lead = label("Your lossless library, small copies for the phone, and every device in step. Let's set "
                     "it up the way you like: it takes about a minute." if self.first_run else
                     "Go through the questions again. Your answers from last time are already picked.",
                     "setupLead", wrap=True)
        lead.setMaximumWidth(640)
        lay.addWidget(lead)
        lay.addStretch(1)
        return page

    def _look(self):
        page, lay = self._page("How should it look?", "You can see it change right away.")
        self.theme_pick = Choices(THEMES, SETTINGS["theme"])
        self.theme_pick.picked.connect(lambda _: self._preview())
        lay.addWidget(self.theme_pick)
        lay.addWidget(label("Accent colour", "choiceValue"))
        row = QHBoxLayout()
        row.setSpacing(14)
        self.swatches = QButtonGroup(self)
        for name in theme.ACCENTS:
            s = Swatch(name)
            self.swatches.addButton(s)
            s.setChecked(name == SETTINGS["accent"])
            row.addWidget(s)
        row.addStretch(1)
        self.swatches.buttonClicked.connect(lambda _: self._preview())
        lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _computer(self):
        page, lay = self._page("What is this computer?", "This decides where your library lives and how your "
                                                         "devices sync.")
        now = "follower" if SETTINGS["role"] == "follower" else "main" if SETTINGS["net_enabled"] or \
            self.first_run else "solo"
        self.role_pick = Choices(ROLES, now, icons_=True)
        self.role_pick.picked.connect(lambda _: self._role_changed())
        lay.addWidget(self.role_pick)
        lay.addStretch(1)
        return page

    def _folders(self):
        page, lay = self._page("Where is your music?", "")
        self.folders_lead = page.findChildren(QLabel, "setupLead")[0]
        self.lib_pick, self.lib_note = self._folder_card(lay, "Your songs", SETTINGS["library"], "library")
        self.opus_pick, self.opus_note = self._folder_card(lay, "Copies for the phone", SETTINGS["opus"], "opus")
        self.gets_box = QWidget()
        gl = QVBoxLayout(self.gets_box)
        gl.setContentsMargins(0, 6, 0, 0)
        gl.setSpacing(12)
        gl.addWidget(label("What this computer keeps", "choiceValue"))
        self.gets_pick = Choices(GETS, SETTINGS["follow_get"])
        gl.addWidget(self.gets_pick)
        lay.addWidget(self.gets_box)
        lay.addStretch(1)
        return page

    def _folder_card(self, lay, title, value, key):
        card = QFrame()
        card.setObjectName("card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(22, 18, 22, 18)
        cl.setSpacing(10)
        cl.addWidget(label(title, "choiceValue"))
        pick = PathPicker(value)
        pick.edit.textChanged.connect(lambda t, k=key: self._recount(k, t))
        cl.addWidget(pick)
        note = label("", "hint", wrap=True)
        cl.addWidget(note)
        lay.addWidget(card)
        self._recount(key, value)
        return pick, note

    def _quality(self):
        page, lay = self._page("How good should the phone copies be?",
                               "Your songs stay as they are. These are the small copies that go on the phone.")
        value = SETTINGS["bitrate"] if SETTINGS["bitrate"] in [q[0] for q in QUALITY] else 128
        self.quality_pick = Choices(QUALITY, value, columns=2)
        lay.addWidget(self.quality_pick)
        lay.addStretch(1)
        return page

    def _phone(self):
        page, lay = self._page("How does your phone get the music?")
        now = "adb" if SETTINGS["phone_mode"] == "adb" else "app" if not self.first_run else "app"
        self.phone_pick = Choices(PHONE, now)
        self.phone_pick.picked.connect(lambda _: self._update_tools())
        lay.addWidget(self.phone_pick)
        self.phone_note = label("", "hint", wrap=True)
        lay.addWidget(self.phone_note)
        lay.addStretch(1)
        return page

    def _automation(self):
        page, lay = self._page("How much should happen by itself?")
        self.auto_upkeep = Toggle("Keep everything up to date by itself", SETTINGS["auto_upkeep"])
        lay.addWidget(self.auto_upkeep)
        lay.addWidget(label("When songs are added or change: make their phone copies, copy the covers in, level "
                            "the volume and update the playlists.", "hint", wrap=True))
        lay.addWidget(label("Music you drop on the window or add", "choiceValue"))
        self.new_music_pick = Choices(NEW_MUSIC, SETTINGS["new_music"])
        lay.addWidget(self.new_music_pick)
        self.conflict_box = QWidget()
        cl = QVBoxLayout(self.conflict_box)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(12)
        cl.addWidget(label("When a song was changed here and on the main PC", "choiceValue"))
        self.conflict_pick = Choices(CONFLICTS, SETTINGS["follow_conflicts"])
        cl.addWidget(self.conflict_pick)
        self.send_auto = Toggle("Send changes made here by themselves", SETTINGS["follow_send_auto"])
        cl.addWidget(self.send_auto)
        lay.addWidget(self.conflict_box)
        self.update_check = Toggle("Tell me when there's a new version", SETTINGS["update_check"])
        lay.addWidget(self.update_check)
        lay.addStretch(1)
        return page

    def _tools(self):
        page, lay = self._page("Checking the helper programs", "Music Tools uses a few free programs for the "
                                                                "heavy lifting.")
        self.tool_rows = {}
        for key, name, text in TOOLS:
            card = QFrame()
            card.setObjectName("card")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(22, 16, 22, 16)
            cl.setSpacing(14)
            mark = QLabel()
            mark.setFixedSize(22, 22)
            words = QVBoxLayout()
            words.setSpacing(4)
            words.addWidget(label(name, "choiceValue"))
            status = label("", "hint", wrap=True)
            words.addWidget(label(text, "muted", wrap=True))
            words.addWidget(status)
            choose = button("Choose…", "ghost")
            choose.setToolTip(f"Point to {name} if it's installed somewhere Music Tools doesn't look")
            choose.clicked.connect(lambda _=False, k=key: self._choose_tool(k))
            cl.addWidget(mark, 0, Qt.AlignTop)
            cl.addLayout(words, 1)
            cl.addWidget(choose, 0, Qt.AlignVCenter)
            lay.addWidget(card)
            self.tool_rows[key] = (card, mark, status)
        self.tool_paths = {k: SETTINGS[f"tool_{k}"] for k, _, _ in TOOLS}
        from .pages.settings import INSTALL_HINTS
        self.install_hint = label(INSTALL_HINTS["win32" if sys.platform == "win32" else "linux"], "hint", wrap=True)
        self.install_hint.setTextInteractionFlags(Qt.TextSelectableByMouse)
        lay.addWidget(self.install_hint)
        lay.addStretch(1)
        return page

    def _done(self):
        page = QWidget()
        page.setObjectName("setupPage")
        lay = QVBoxLayout(page)
        lay.setContentsMargins(72, 64, 72, 24)
        lay.setSpacing(22)
        self.done_mark = QLabel()
        self.done_mark.setObjectName("setupDoneMark")
        self.done_mark.setFixedSize(72, 72)
        self.done_mark.setAlignment(Qt.AlignCenter)
        icons.bind(self.done_mark, "check", "OK", size=34, as_pixmap=True)
        lay.addWidget(self.done_mark)
        lay.addWidget(label("You're all set", "setupBig"))
        card = QFrame()
        card.setObjectName("card")
        self.summary = QGridLayout(card)
        self.summary.setContentsMargins(22, 12, 22, 12)
        self.summary.setHorizontalSpacing(24)
        self.summary.setVerticalSpacing(12)
        self.summary.setColumnStretch(1, 1)
        lay.addWidget(card)
        self.next_hint = label("", "setupLead", wrap=True)
        lay.addWidget(self.next_hint)
        lay.addStretch(1)
        return page

    # --- behaviour

    def go(self, i, animate=True):
        i = max(0, min(len(STEPS) - 1, i))
        if i == STEPS.index("Folders"):
            self._role_changed()
        if i == STEPS.index("Automation"):
            self.conflict_box.setVisible(self.role_pick.value() == "follower")
        if i == STEPS.index("Phone"):
            self.phone_note.setText("On a computer that follows another PC, the phone usually syncs with the main "
                                    "PC." if self.role_pick.value() == "follower" else "")
        if i == STEPS.index("Tools"):
            self._update_tools()
        if i == STEPS.index("Done"):
            self._fill_summary()
        self.pages.setCurrentIndex(i)
        last = i == len(STEPS) - 1
        self.back_btn.setVisible(0 < i)
        self.skip_btn.setVisible(i == 0 or not self.first_run)
        self.step_text.setText("" if i in (0, len(STEPS) - 1) else f"Step {i} of {len(STEPS) - 2}")
        self.next_btn.setText("Get started" if i == 0 else
                              ("Open Music Tools" if self.first_run else "Save") if last else "Continue")
        for n, (row, dot, text) in enumerate(self.rail_rows):
            state = "done" if n < i else "now" if n == i else "later"
            row.setProperty("state", state)
            dot.setProperty("state", state)
            text.setProperty("state", state)
            dot.setText("✓" if n < i else str(n + 1))
            for w in (row, dot, text):
                w.style().unpolish(w)
                w.style().polish(w)
        target = round(1000 * i / (len(STEPS) - 1))
        if animate:
            self.bar_anim.stop()
            self.bar_anim.setStartValue(self.bar.value())
            self.bar_anim.setEndValue(target)
            self.bar_anim.start()
            self.fade_anim.stop()
            self.fade_anim.setStartValue(0.0)
            self.fade_anim.setEndValue(1.0)
            self.fade_anim.start()
        else:
            self.bar.setValue(target)
        self.next_btn.setFocus()

    def next(self):
        i = self.pages.currentIndex()
        if i == STEPS.index("Folders") and not self._folders_ok():
            return
        if i == len(STEPS) - 1:
            self.accept()
        else:
            self.go(i + 1)

    def skip(self):
        """First run: start with the usual settings. Again from Settings: change nothing."""
        self.skipped = True
        self._preview(*self._start)
        if self.first_run:
            self.accept()
        else:
            self.reject()

    def reject(self):
        self._preview(*self._start)
        super().reject()

    def done(self, result):
        for signal, slot in ((theme._notifier().changed, self._restyle), (self._counted.done, self._show_count)):
            try:                            # closed: no more restyling or folder counts for this window
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        for anim in (self.bar_anim, self.fade_anim):
            anim.stop()
        super().done(result)

    def _preview(self, mode=None, accent=None):
        mode = mode or self.theme_pick.value()
        accent = accent or self._accent()
        theme.apply(mode=mode, accent=accent)

    def _accent(self):
        b = self.swatches.checkedButton()
        return b.name if b else "violet"

    def _restyle(self):
        for s in self.swatches.buttons():
            s.restyle()

    def _role_changed(self):
        follower = self.role_pick.value() == "follower"
        self.gets_box.setVisible(follower)
        self.folders_lead.setText("The main PC's library is copied into these folders." if follower else
                                  "Change either one if your music is somewhere else.")

    def _recount(self, key, path):
        self.counts[key] = None
        note = getattr(self, f"{'lib' if key == 'library' else 'opus'}_note", None)
        if note is not None:
            note.setText("Looking…")
        p = Path(path.strip()) if path.strip() else None

        def work():
            n = _count(p) if p and p.is_dir() else -1
            self._counted.done.emit(f"{key}\0{path}", n)

        threading.Thread(target=work, daemon=True).start()

    def _show_count(self, key_path, n):
        key, path = key_path.split("\0", 1)
        pick = self.lib_pick if key == "library" else getattr(self, "opus_pick", None)
        if pick is None or pick.text() != path.strip():
            return              # the folder was changed again since
        self.counts[key] = n
        note = self.lib_note if key == "library" else self.opus_note
        if n < 0:
            note.setText("This folder doesn't exist yet: it's made when you finish.")
            note.setProperty("tone", "")
        elif key == "library":
            note.setText(f"Found {plural(n, 'song')}." if n else "No songs here yet: add some later by dropping "
                                                                  "them on the window.")
            note.setProperty("tone", "ok" if n else "")
        else:
            note.setText(f"Found {plural(n, 'phone copy', 'phone copies')}." if n else
                         "Empty: the phone copies are made here by themselves.")
            note.setProperty("tone", "ok" if n else "")
        note.style().unpolish(note)
        note.style().polish(note)

    def _folders_ok(self):
        lib, opus = self.lib_pick.text(), self.opus_pick.text()
        if not lib or not opus:
            self._shake("Choose both folders.")
            return False
        if os.path.abspath(lib) == os.path.abspath(opus):
            self._shake("The songs and the phone copies need different folders.")
            return False
        if Path(opus).resolve().is_relative_to(Path(lib).resolve()):
            self._shake("Put the phone copies outside your songs' folder, or they'd count as songs.")
            return False
        return True

    def _shake(self, text):
        self.opus_note.setText(text)
        self.opus_note.setProperty("tone", "error")
        self.opus_note.style().unpolish(self.opus_note)
        self.opus_note.style().polish(self.opus_note)

    def _choose_tool(self, key):
        path, _ = QFileDialog.getOpenFileName(self, f"Where is {key}?", str(Path.home()))
        if path:
            self.tool_paths[key] = path
            self._update_tools()

    def _update_tools(self):
        if not hasattr(self, "tool_rows"):
            return
        for key, (card, mark, status) in self.tool_rows.items():
            card.setVisible(key != "adb" or self.phone_pick.value() == "adb")
            chosen = self.tool_paths.get(key)
            found = chosen if chosen and Path(chosen).is_file() else find_tool(key)
            if found:
                status.setText(f"Found: {found}")
                icons.bind(mark, "check", "OK", size=20, as_pixmap=True)
            else:
                status.setText("Not found. Install it (see below), then come back to this step, or choose where "
                               "it is." if key == "ffmpeg" else "Not found. Fine without it." if key == "opusenc"
                               else "Not found. Needed for syncing over a cable.")
                icons.bind(mark, "alert", "WARN" if key != "opusenc" else "MUTED", size=20, as_pixmap=True)
        missing = not find_tool("ffmpeg") and not self.tool_paths.get("ffmpeg")
        self.install_hint.setVisible(True)
        self.install_hint.setProperty("tone", "warn" if missing else "")

    def _fill_summary(self):
        while self.summary.count():
            w = self.summary.takeAt(0).widget()
            if w:
                w.deleteLater()
        v = self.values()
        role = self.role_pick.value()
        rows = [("This computer", dict((r[0], r[1]) for r in ROLES)[role]),
                ("Your songs", v["library"]),
                ("Phone copies", f"{v['opus']} · {v['bitrate']} kbps"),
                ("Phone", dict((p[0], p[1]) for p in PHONE)[self.phone_pick.value()]),
                ("Kept up to date by itself", "Yes" if v["auto_upkeep"] else "No: from Home when you like"),
                ("New music", dict((n[0], n[1]) for n in NEW_MUSIC)[v["new_music"]])]
        if role == "follower":
            rows.insert(1, ("Keeps", dict((g[0], g[1]) for g in GETS)[v["follow_get"]]))
            rows.append(("Changed on both computers", dict((c[0], c[1]) for c in CONFLICTS)[v["follow_conflicts"]]))
        rows.append(("Look", f"{dict((t[0], t[1]) for t in THEMES)[v['theme']]}, {v['accent'].title()}"))
        for r, (k, val) in enumerate(rows):
            key = label(k, "muted")
            value = label(str(val), None, wrap=True)
            value.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.summary.addWidget(key, r, 0)
            self.summary.addWidget(value, r, 1)
        self.next_hint.setText("Next: pair this computer with the main PC. That opens as soon as you continue."
                               if role == "follower" else "")
        self.next_hint.setVisible(role == "follower")

    def values(self):
        """The answers, as settings."""
        role = self.role_pick.value()
        phone = self.phone_pick.value()
        out = {
            "theme": self.theme_pick.value(),
            "accent": self._accent(),
            "role": "follower" if role == "follower" else "main",
            "library": self.lib_pick.text(),
            "opus": self.opus_pick.text(),
            "bitrate": self.quality_pick.value(),
            "phone_mode": "adb" if phone == "adb" else "app",
            "auto_upkeep": self.auto_upkeep.isChecked(),
            "new_music": self.new_music_pick.value(),
            "update_check": self.update_check.isChecked(),
            "setup_done": True,
        }
        if role == "main":
            out["net_enabled"] = True       # so the phone and other computers can find it
        elif role == "solo":
            out["net_enabled"] = phone == "app"
        if role == "follower":
            out.update(follow_get=self.gets_pick.value(), follow_conflicts=self.conflict_pick.value(),
                       follow_send_auto=self.send_auto.isChecked())
        for key, path in self.tool_paths.items():
            if path and Path(path).is_file():
                out[f"tool_{key}"] = path
        return out


def run_first(app=None):
    """The first start: ask, then save. Returns the answers ({} after Skip), or None when the window was closed
    (then it shows again on the next start)."""
    wiz = SetupWizard(None, first_run=True)
    if wiz.exec() != QDialog.Accepted:
        return None
    values = {"setup_done": True} if wiz.skipped else wiz.values()
    save(values)
    return values


def save(values):
    SETTINGS.update(values)
    SETTINGS.validate()
    for key in ("library", "opus"):
        try:
            Path(SETTINGS[key]).mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
    SETTINGS.save()
    theme.apply()


def after_setup(win, values):
    """Once the main window is open: a follower goes straight on to pairing with the main PC."""
    if values and values.get("role") == "follower":
        from .pages.phone import PhonePage

        def pair():
            page = win.go(PhonePage)
            page.follower_panel.pair_btn.click()
        QTimer.singleShot(600, pair)
