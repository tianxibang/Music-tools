from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QMessageBox, QRadioButton, QScrollArea,
                               QVBoxLayout, QWidget)

from ...core.util import SETTINGS
from ..main_window import Page
from ..widgets import Card, button, hbox, label, vbox
from .devices import DevicesPage
from .follower import FollowerPanel
from .sync import SyncPage

ROLES = [
    ("main", "Main library",
     "Your music lives here. Phones and other computers sync with this PC."),
    ("follower", "Follows another PC",
     "Mirrors the main PC's library (FLAC, Opus or both) and sends it new music and tag edits. Most library "
     "tools are then used on the main PC."),
]

MODES = [
    ("app", "Music Tools phone app (recommended)",
     "Install the app on the phone. Syncs both ways in the background, over Wi-Fi or a USB cable: new FLACs "
     "from the phone go into your library, and the Opus versions come back."),
    ("adb", "Without the app (adb)",
     "Copies the Opus library onto the phone using Android's developer tools. One way only, needs USB or "
     "Wireless debugging on the phone, and you start each sync from here."),
]


def _choices(card, options, current):
    group = QButtonGroup(card)
    for i, (key, title, desc) in enumerate(options):
        radio = QRadioButton(title)
        radio.setChecked(current == key)
        group.addButton(radio, i)
        desc_label = label(desc, "hint", wrap=True)
        desc_label.setContentsMargins(26, 0, 0, 6)
        card.add(vbox(radio, desc_label, spacing=2))
    return group


class PhonePage(Page):
    """Devices: a card for each phone and computer that syncs with this PC, Add a device, and (folded away) the
    connection settings: this computer's role, how the phone syncs, the sync server."""
    title = "Devices"
    subtitle = ""
    icon = "phone"

    def __init__(self, win):
        super().__init__(win)
        # the header gets the page's one main button
        header = self.body.itemAt(0).widget()
        self.body.removeWidget(header)
        self.sub = label("", "pageSub", wrap=True)
        header.layout().addWidget(self.sub)
        self.add_btn = button("Add a device", "primary", "plus")
        self.add_btn.clicked.connect(self.add_device)
        top = QHBoxLayout()
        top.addWidget(header, 1)
        top.addWidget(self.add_btn, 0, Qt.AlignBottom)
        self.body.insertLayout(0, top)

        self.app = DevicesPage(win, embedded=True)
        self.app.on_add = self.add_device
        self.add(self.app)
        self.follower_panel = FollowerPanel(win)
        self.add(self.follower_panel)

        # a phone synced over a cable without the app (adb) gets a card next to the others
        self.adb_card = QFrame(self.app.grid_box)
        self.adb_card.setObjectName("card")
        self.adb_card.setAttribute(Qt.WA_StyledBackground)
        al = QVBoxLayout(self.adb_card)
        al.setContentsMargins(22, 20, 22, 20)
        al.setSpacing(14)
        al.addWidget(label("Phone over a USB cable", "deviceName"))
        al.addWidget(label("Without the app: copies the phone copies onto the phone. Needs USB or Wireless "
                           "debugging, and you start each sync here.", "muted", wrap=True))
        sync = self.lock(button("Sync now", "soft", "play"))
        preview = self.lock(button("Preview changes", "ghost", "eye"))
        setup = button("Set up…", "ghost")
        setup.clicked.connect(lambda: self.show_connection(True, self.adb))
        al.addLayout(hbox(sync, preview, setup, None))
        al.addStretch(1)

        # --- Connection: folded away, you only need it when something doesn't connect
        self.conn_btn = button("Connection", "ghost")
        self.conn_btn.setCheckable(True)
        self.conn_btn.toggled.connect(self.show_connection)
        self.conn_hint = label("This computer's role, how the phone syncs, the sync server, USB and the firewall. "
                               "You only need them if something doesn't connect.", "hint", wrap=True)
        self.add(hbox(self.conn_btn, self.conn_hint, spacing=12))
        self.connection = QWidget()
        box = QVBoxLayout(self.connection)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(16)
        role = Card("This computer", icon="disk")
        self.roles = _choices(role, ROLES, SETTINGS["role"])
        self.roles.idToggled.connect(self._role_changed)
        box.addWidget(role)
        self.mode_card = Card("How should your phone sync?", icon="phone")
        self.group = _choices(self.mode_card, MODES, SETTINGS["phone_mode"])
        self.group.idToggled.connect(self._mode_changed)
        box.addWidget(self.mode_card)
        box.addWidget(self.app.server_card)
        self.adb = SyncPage(win, embedded=True)
        box.addWidget(self.adb)
        box.addWidget(self.app.log)
        sync.clicked.connect(lambda: self.adb.run(False))
        preview.clicked.connect(lambda: self.adb.run(True))
        self.connection.hide()
        self.add(self.connection)
        self.body.addStretch(1)
        self._show_mode()
        self._show_role()
        self._icon_chevron()
        self.app.bridge.changed.connect(self._update_dashboard)

    def show_connection(self, on=True, scroll_to=None):
        if self.conn_btn.isChecked() != on:
            self.conn_btn.setChecked(on)        # comes back here through toggled
            return
        self.connection.setVisible(on)
        self._icon_chevron()
        if on:
            target = scroll_to or self.connection
            QTimer.singleShot(0, lambda: self._scroll_to(target))

    def _scroll_to(self, w):
        area = self.findChild(QScrollArea)
        if area:
            area.ensureWidgetVisible(w, 0, 40)

    def _icon_chevron(self):
        from .. import icons
        self.conn_btn.setIcon(icons.themed("chev_down" if self.conn_btn.isChecked() else "chev_right", "MUTED", None, 14))

    def add_device(self):
        from .device_cards import AddDeviceDialog
        dlg = AddDeviceDialog(self, self.app.server, self.app.start)
        dlg.adb_chosen.connect(self._use_adb)
        dlg.exec()
        self.app.on_show()

    def _use_adb(self):
        self.group.button([k for k, _, _ in MODES].index("adb")).setChecked(True)
        self.show_connection(True, self.adb)

    def _update_dashboard(self, *_):
        from .dashboard import DashboardPage
        from .home import HomePage
        for p in self.win.pages:
            if isinstance(p, DashboardPage):
                p.refresh_phone()
            elif isinstance(p, HomePage):
                p.refresh_attention()

    @property
    def panels(self):
        if SETTINGS["role"] == "follower":
            return [self.follower_panel]
        return [self.adb, self.app] if SETTINGS["phone_mode"] == "adb" else [self.app]

    def _role_changed(self, idx, checked):
        if not checked:
            return
        role = ROLES[idx][0]
        if role == SETTINGS["role"]:
            return
        msg = ("This computer will mirror another PC's library. Its own sync server is turned off (pair your phone "
               "with the main PC instead), and library tools like Convert and Import move to the main PC."
               if role == "follower" else
               "This computer becomes a main library again: it stops mirroring the other PC, and your phone and "
               "other computers can sync with it.")
        if QMessageBox.question(self, "This computer", msg + "\n\nContinue?") != QMessageBox.Yes:
            self.roles.blockSignals(True)
            self.roles.button([k for k, _, _ in ROLES].index(SETTINGS["role"])).setChecked(True)
            self.roles.blockSignals(False)
            return
        if role == "follower" and self.app.server.running:
            self.app.enabled.setChecked(False)
        SETTINGS["role"] = role
        SETTINGS.save()
        self._show_role()
        self.win.apply_role()
        self.on_show()

    def _show_role(self):
        follower = SETTINGS["role"] == "follower"
        self.app.setVisible(not follower)
        self.add_btn.setVisible(not follower)
        self.mode_card.setVisible(not follower)
        self.app.server_card.setVisible(not follower)
        self.adb.setVisible(not follower and SETTINGS["phone_mode"] == "adb")
        self.follower_panel.setVisible(follower)
        main = (self.win.follower.main or {}).get("name") if follower else None
        self.sub.setText((f"This PC follows {main}: it works on its own and merges its changes back." if main else
                          "This PC follows another PC. Pair it with the main PC below.") if follower else
                         "This PC holds the main library. Your phone and your other computers sync with it.")

    def _mode_changed(self, idx, checked):
        if not checked:
            return
        SETTINGS["phone_mode"] = MODES[idx][0]
        SETTINGS.save()
        self._show_mode()
        self.on_show()
        self._update_dashboard()

    def set_follower(self, on, main_name):
        self._show_role()

    def _show_mode(self):
        adb = SETTINGS["phone_mode"] == "adb"
        self.adb.setVisible(adb and SETTINGS["role"] != "follower")
        self.app.extra_cards = [self.adb_card] if adb else []
        self.app._place()
        self.adb_card.setVisible(adb)

    def on_show(self):
        for panel in self.panels:
            panel.on_show()

    def shutdown(self):
        self.app.shutdown()
        self.follower_panel.shutdown()
