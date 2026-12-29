"""About: what this is, which version, where its settings live, and what it's built with."""

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame, QGridLayout, QHBoxLayout, QLabel, QVBoxLayout

from ...core import update
from ...core.util import APP_NAME, APP_VERSION, SETTINGS
from .. import icons
from ..main_window import Page
from ..update_dialog import KIND_NAMES, check_now
from ..widgets import Card, button, label

SITE = f"https://github.com/{update.REPO}"
LINKS = [("What's new", f"{SITE}/releases", "sparkle"), ("Source code", SITE, "link"),
         ("Report a problem", f"{SITE}/issues", "alert")]
# (name, what it does here, licence, address)
CREDITS = [
    ("Qt for Python", "the window and everything in it", "LGPL-3.0", "https://doc.qt.io/qtforpython-6/"),
    ("FFmpeg", "phone copies, volume levelling and song checks", "LGPL/GPL", "https://ffmpeg.org"),
    ("opus-tools", "the best-sounding phone copies", "BSD", "https://opus-codec.org"),
    ("Mutagen", "reading and writing tags", "GPL-2.0+", "https://mutagen.readthedocs.io"),
    ("LRCLIB", "lyrics found online", "free service", "https://lrclib.net"),
    ("python-zeroconf", "finding your devices on the network", "LGPL-2.1", "https://github.com/python-zeroconf"),
    ("cryptography", "keeping syncs between your devices private", "Apache-2.0 / BSD",
     "https://cryptography.io"),
    ("Segno", "the pairing QR code", "BSD", "https://github.com/heuer/segno"),
    ("NumPy", "the waveforms", "BSD", "https://numpy.org"),
    ("Inter", "the typeface", "OFL-1.1", "https://rsms.me/inter/"),
]


def _open(url):
    QDesktopServices.openUrl(QUrl(url))


class AboutPage(Page):
    title = "About"
    subtitle = ""
    icon = "music"

    def __init__(self, win):
        super().__init__(win)
        header = self.body.itemAt(0).widget()          # the big mark says it: no page title above it
        self.body.removeWidget(header)
        header.deleteLater()

        hero = QHBoxLayout()
        hero.setSpacing(24)
        mark = QLabel()
        mark.setFixedSize(104, 104)
        icons.bind_logo(mark, 104)
        hero.addWidget(mark, 0, Qt.AlignTop)
        words = QVBoxLayout()
        words.setSpacing(6)
        words.addWidget(label(APP_NAME, "setupBig"))
        self.version = label(f"Version {APP_VERSION} · {KIND_NAMES[update.install_kind()]}", "setupLead")
        words.addWidget(self.version)
        words.addWidget(label("Your lossless library, small copies for the phone, and every device in step.",
                              "muted", wrap=True))
        row = QHBoxLayout()
        row.setSpacing(10)
        self.check_btn = button("Check for updates", "primary", "refresh")
        self.check_btn.clicked.connect(self.check_updates)
        row.addWidget(self.check_btn)
        for text, url, icon in LINKS:
            b = button(text, "ghost", icon, url)
            b.clicked.connect(lambda _=False, u=url: _open(u))
            row.addWidget(b)
        row.addStretch(1)
        words.addSpacing(8)
        words.addLayout(row)
        hero.addLayout(words, 1)
        self.add(hero)

        this = Card("This copy", icon="settings")
        this.add(label(f"Settings: {SETTINGS.path}", "muted", wrap=True))
        this.add(label(f"Library: {SETTINGS['library']}   ·   Phone copies: {SETTINGS['opus']}", "muted",
                       wrap=True))
        folder = button("Open the settings folder", icon="folder")
        folder.clicked.connect(lambda: _open(QUrl.fromLocalFile(str(SETTINGS.path.parent)).toString()))
        settings = button("Settings", "ghost", "settings")
        settings.clicked.connect(self._settings)
        this.add(self._row(folder, settings))
        self.this = this
        self.add(this)

        made = Card("Made with", "Free software and services Music Tools stands on. Thank you.", icon="sparkle")
        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)
        for r, (name, what, lic, url) in enumerate(CREDITS):
            link = QLabel(f'<a href="{url}">{name}</a>')
            link.setObjectName("choiceAction")
            link.setOpenExternalLinks(True)
            link.setTextInteractionFlags(Qt.TextBrowserInteraction)
            grid.addWidget(link, r, 0)
            grid.addWidget(label(what, "muted"), r, 1)
            grid.addWidget(label(lic, "hint"), r, 2, Qt.AlignRight)
        made.add(grid)
        self.add(made)

        legal = label(f"{APP_NAME} is free software under the GNU General Public License, version 3: you may use, "
                      "change and share it. It comes with no warranty.", "hint", wrap=True)
        lic = button("Read the licence", "link")
        lic.clicked.connect(lambda: _open(f"{SITE}/blob/main/LICENSE"))
        self.add(self._row(legal, lic, stretch_first=True))
        self.body.addStretch(1)

    @staticmethod
    def _row(*widgets, stretch_first=False):
        box = QFrame()
        lay = QHBoxLayout(box)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        for i, w in enumerate(widgets):
            lay.addWidget(w, 1 if stretch_first and i == 0 else 0)
        if not stretch_first:
            lay.addStretch(1)
        return box

    def _settings(self):
        from .settings import SettingsPage
        self.win.go(SettingsPage)

    def check_updates(self):
        self.check_btn.setEnabled(False)
        self.check_btn.setText("Checking…")
        check_now(self.win, lambda: (self.check_btn.setEnabled(True), self.check_btn.setText("Check for updates")))
